"""Canonical Telegram identity linking shared by web and bot surfaces."""
from __future__ import annotations

import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_

from core.db_models import User, UserProfile

_ADMIN_PENDING = 'ADMIN_PENDING'


class TelegramLinkConflict(ValueError):
    """The Telegram identity is already attached to another active account."""


class TelegramLinkInvalid(ValueError):
    """A missing, ambiguous or expired one-time linking credential."""

    def __init__(self, reason='invalid_code'):
        super().__init__(reason)
        self.reason = reason


def lock_link_profile(session, *, code=None, token=None, admin_request=False):
    """Lock a valid one-time credential until the caller commits or rolls back."""
    if bool(code) == bool(token):
        raise TelegramLinkInvalid()
    if token:
        if not isinstance(token, str) or not 1 <= len(token) <= 64:
            raise TelegramLinkInvalid()
        query = session.query(UserProfile).filter(UserProfile.telegram_link_token == token)
        expiry = 'telegram_link_token_expires'
    else:
        if not isinstance(code, str) or not 1 <= len(code) <= 32:
            raise TelegramLinkInvalid()
        raw = code.strip().upper()
        normalized = raw if raw.startswith('BS-') else 'BS-' + raw
        query = session.query(UserProfile).filter(func.upper(UserProfile.telegram_link_code).in_({raw, normalized}))
        expiry = 'telegram_link_code_expires'
    profiles = query.with_for_update().limit(2).all()
    if len(profiles) != 1 or (profiles[0].telegram_link_code == _ADMIN_PENDING) != admin_request:
        raise TelegramLinkInvalid()
    user = (session.query(User).filter_by(id=profiles[0].user_id)
            .populate_existing().with_for_update().first())
    if not user or not user.is_active:
        raise TelegramLinkInvalid()
    expires_at = getattr(profiles[0], expiry)
    if not expires_at:
        raise TelegramLinkInvalid()
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= datetime.now(timezone.utc):
        raise TelegramLinkInvalid('expired_code')
    return profiles[0]


def _admin_request_digest(nonce, chat_id, admin_id):
    if (not isinstance(nonce, str) or not re.fullmatch(r'[0-9a-f]{32}', nonce)
            or type(chat_id) is not int or not 0 < chat_id < 2**63
            or type(admin_id) is not int or not 0 < admin_id < 2**63):
        raise TelegramLinkInvalid()
    return hashlib.sha256(f'admin-link:{chat_id}:{admin_id}:{nonce}'.encode()).hexdigest()


def create_admin_link_request(session, profile, *, chat_id, admin_id):
    """Issue a short-lived request bound to the intended Telegram recipient."""
    nonce = secrets.token_hex(16)
    digest = _admin_request_digest(nonce, chat_id, admin_id)
    admin = session.get(User, admin_id, populate_existing=True)
    if not admin or not admin.is_active or not (admin.is_admin() or admin.is_creator()):
        raise TelegramLinkInvalid()
    profile = (session.query(UserProfile).filter_by(profile_id=profile.profile_id)
               .populate_existing().with_for_update().one())
    if not profile.user or not profile.user.is_active:
        raise TelegramLinkInvalid()
    profile.telegram_link_code = _ADMIN_PENDING
    profile.telegram_link_code_expires = None
    profile.telegram_link_token = digest
    profile.telegram_link_token_expires = (datetime.now(timezone.utc) + timedelta(minutes=15)).replace(tzinfo=None)
    return f'alc:{nonce}:{admin_id}', digest


def lock_admin_link_request(session, *, nonce, chat_id, admin_id):
    """Resolve a pending request only for its intended sender and current admin."""
    digest = _admin_request_digest(nonce, chat_id, admin_id)
    profile = lock_link_profile(session, token=digest, admin_request=True)
    admin = session.get(User, admin_id, populate_existing=True)
    if not admin or not admin.is_active or not (admin.is_admin() or admin.is_creator()):
        raise TelegramLinkInvalid()
    return profile, admin


def _identity_conflict(session, user_id: int, chat_id: int):
    profile = (
        session.query(UserProfile)
        .filter(
            UserProfile.telegram_chat_id == int(chat_id),
            UserProfile.user_id != int(user_id),
        )
        .first()
    )
    if profile:
        return profile.user_id

    user = (
        session.query(User)
        .filter(
            User.id != int(user_id),
            or_(
                User.telegram_id == int(chat_id),
                User.telegram_chat_id == int(chat_id),
                User.tg_id == int(chat_id),
            ),
        )
        .first()
    )
    return user.id if user else None


def link_telegram_identity(
    session,
    *,
    user: User,
    profile: UserProfile,
    chat_id: int,
    telegram_username: str | None = None,
    telegram_user_id: int | None = None,
) -> None:
    """Write one consistent identity to the canonical and legacy columns.

    The caller owns the transaction. Ambiguous identities are rejected rather
    than silently moving a Telegram account between BooStudy users.
    """
    chat_id = int(chat_id)
    previous_chat_id = profile.telegram_chat_id
    conflict_user_id = _identity_conflict(session, int(user.id), chat_id)
    if conflict_user_id is not None:
        raise TelegramLinkConflict('telegram_identity_already_linked')

    linked_at = datetime.now(timezone.utc)
    user.tg_id = chat_id
    user.telegram_id = chat_id
    user.telegram_chat_id = chat_id
    user.telegram_linked_at = linked_at

    profile.telegram_chat_id = chat_id
    username = (telegram_username or '').strip().lstrip('@')
    profile.telegram_id = f'@{username}' if username else str(telegram_user_id or chat_id)
    profile.telegram_link_code = None
    profile.telegram_link_code_expires = None
    profile.telegram_link_token = None
    profile.telegram_link_token_expires = None
    from app.telegram.sessions import ecosystem_enabled
    if ecosystem_enabled() and previous_chat_id != chat_id:
        from app.notifications.service import notify_user
        notify_user(user.id, kind='telegram_account_linked', title='Telegram подключён',
                    body='К вашему аккаунту подключён Telegram. Если это сделали не вы, отключите его в профиле.')


def unlink_telegram_identity(session, *, user: User, profile: UserProfile | None = None) -> None:
    """Revoke the Telegram identity in every supported storage column."""
    user_id = user.id
    if profile and profile.user_id != user_id:
        raise ValueError('profile_user_mismatch')
    # Linking locks the profile first. Refresh both rows under the same lock order
    # so a concurrent link cannot leave legacy identity columns behind.
    profile = (session.query(UserProfile).filter_by(user_id=user_id)
               .populate_existing().with_for_update().first())
    user = session.query(User).filter_by(id=user_id).populate_existing().with_for_update().one()
    user.tg_id = None
    user.telegram_id = None
    user.telegram_chat_id = None
    user.telegram_linked_at = None

    if not profile:
        return
    profile.telegram_id = None
    profile.telegram_chat_id = None
    profile.telegram_link_code = None
    profile.telegram_link_code_expires = None
    profile.telegram_link_token = None
    profile.telegram_link_token_expires = None


def telegram_identity_is_linked(user: User | None, profile: UserProfile | None) -> bool:
    return bool(
        profile and profile.telegram_chat_id
    ) or bool(
        user and (user.telegram_chat_id or user.telegram_id or user.tg_id)
    )


def telegram_identity_can_revoke(user: User | None, profile: UserProfile | None) -> bool:
    return telegram_identity_is_linked(user, profile) or bool(
        profile and (profile.telegram_id or profile.telegram_link_code or profile.telegram_link_token)
    )
