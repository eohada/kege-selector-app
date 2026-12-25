"""Zero-migration registration approval queue and anti-bot helpers.

Stores:
  - Toggle: SystemSettings['registration_approval_required'] ('1' / '0', default True)
  - Pending marker: User.is_active = False + User.custom_status = '__pending_approval__'
No ALTER TABLE or Alembic migrations required.
"""
from __future__ import annotations

import html
import logging
import re
from urllib.parse import urljoin

from flask import current_app, has_app_context

from app.models import AuditLog, SystemSetting, User, db, moscow_now

logger = logging.getLogger(__name__)

APPROVAL_SETTING_KEY = 'registration_approval_required'
PENDING_MARKER = '__pending_approval__'

_DISPOSABLE_DOMAINS = frozenset({
    'mailinator.com', 'tempmail.com', 'temp-mail.org', 'guerrillamail.com',
    'yopmail.com', '10minutemail.com', 'sharklasers.com', 'trashmail.com',
    'throwawaymail.com', 'getnada.com', 'dispostable.com', 'fakeinbox.com',
    'maildrop.cc', 'mohmal.com', 'emailondeck.com',
})

_CONSONANT_CLUSTER_RE = re.compile(r'[bcdfghjklmnpqrstvwxz]{6,}', re.IGNORECASE)
_MANY_DIGITS_MIX_RE = re.compile(r'^(?=[a-z0-9]*[0-9]{2,})(?=[a-z0-9]*[a-z]{6,})[a-z0-9]{14,}$', re.IGNORECASE)


def is_registration_approval_required() -> bool:
    """Default ON (True) when setting is absent."""
    raw = SystemSetting.get_value(APPROVAL_SETTING_KEY, '1')
    if raw is None:
        return True
    return str(raw).strip().lower() not in {'0', 'false', 'no', 'off'}


def set_registration_approval_required(enabled: bool) -> bool:
    val = '1' if enabled else '0'
    row = SystemSetting.query.filter_by(setting_key=APPROVAL_SETTING_KEY).first()
    if not row:
        row = SystemSetting(
            setting_key=APPROVAL_SETTING_KEY,
            setting_value=val,
            description='Требовать одобрение новых регистраций администратором (анти-бот защита)',
            updated_at=moscow_now(),
        )
        db.session.add(row)
    else:
        row.setting_value = val
        row.updated_at = moscow_now()
    db.session.commit()
    return bool(enabled)


def is_user_pending_approval(user) -> bool:
    if not user:
        return False
    return (not bool(getattr(user, 'is_active', True))) and (
        getattr(user, 'custom_status', None) == PENDING_MARKER
    )


def pending_users_query():
    return User.query.filter(
        User.is_active.is_(False),
        User.custom_status == PENDING_MARKER,
    )


def count_pending_registrations() -> int:
    try:
        return pending_users_query().count()
    except Exception:
        return 0


def is_suspicious_registration(username: str | None, email: str | None, full_name: str | None = None) -> tuple[bool, str]:
    uname = (username or '').strip()
    em = (email or '').strip().lower()
    reasons: list[str] = []

    if em and '@' in em:
        domain = em.rsplit('@', 1)[-1].strip()
        if domain in _DISPOSABLE_DOMAINS:
            reasons.append(f'временный домен ({domain})')
        local = em.split('@', 1)[0]
        if len(local) >= 14 and _MANY_DIGITS_MIX_RE.match(local):
            reasons.append('похоже на случайный email')

    if uname:
        if _MANY_DIGITS_MIX_RE.match(uname):
            reasons.append('случайный набор букв и цифр')
        elif _CONSONANT_CLUSTER_RE.search(uname):
            reasons.append('подозрительное сочетание согласных')
        elif len(uname) >= 16 and not any(sep in uname for sep in ('_', '.', '-')) and sum(ch.isdigit() for ch in uname) >= 2:
            reasons.append('длинная случайная строка в логине')

    if reasons:
        return True, ', '.join(reasons)
    return False, ''


def _base_app_url() -> str:
    import os
    base = (os.environ.get('APP_URL') or '').strip()
    if not base and has_app_context():
        base = (current_app.config.get('APP_URL') or current_app.config.get('BASE_URL') or '').strip()
    return base or 'https://boostudy.ru'


def notify_creator_new_pending_registration(user: User, *, role: str, full_name: str, suspicious_reason: str = '') -> int:
    """Queue immediate high-priority Telegram alert to creator(s) about a pending signup."""
    from app.telegram.delivery import enqueue_delivery

    creators = User.query.filter(User.role == 'creator', User.is_active.is_(True)).all()
    if not creators:
        return 0

    role_labels = {
        'student': 'Ученик',
        'tutor': 'Преподаватель',
        'teacher': 'Преподаватель',
        'parent': 'Родитель',
    }
    role_ru = role_labels.get((role or '').lower(), role or 'Пользователь')
    display_name = (full_name or user.username or '').strip()
    review_url = urljoin(_base_app_url().rstrip('/') + '/', 'admin/users?tab=pending')
    created_str = ''
    if getattr(user, 'created_at', None):
        try:
            created_str = user.created_at.strftime('%d.%m.%Y %H:%M UTC')
        except Exception:
            created_str = str(user.created_at)

    lines = [
        '🛡️ <b>Новая заявка на регистрацию</b>',
        f'Имя: {html.escape(display_name)}',
        f'Логин: @{html.escape(user.username or "")}',
        f'Email: {html.escape(user.email or "не указан")}',
        f'Роль: {html.escape(role_ru)}',
    ]
    if created_str:
        lines.append(f'Дата: {html.escape(created_str)}')
    if suspicious_reason:
        lines.append(f'⚠️ Пометка: <i>подозрительный ({html.escape(suspicious_reason)})</i>')
    lines.append('')
    lines.append('<i>Аккаунт не активирован до вашего подтверждения.</i>')
    text = '\n'.join(lines)
    markup = {'inline_keyboard': [[{'text': 'Открыть очередь заявок', 'url': review_url}]]}

    queued = 0
    for creator in creators:
        try:
            enqueue_delivery(
                int(creator.id),
                text,
                kind='registration_pending',
                priority='high',
                dedupe_key=f'registration_pending:{user.id}:{creator.id}',
                reply_markup=markup,
                meta={'pending_user_id': int(user.id), 'recipient_role': 'creator'},
            )
            queued += 1
        except Exception as exc:
            logger.warning('Failed to notify creator %s about pending user %s: %s', creator.id, user.id, exc)
    if queued:
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
    return queued
