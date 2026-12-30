"""Telegram username fetching & synchronization helpers (no leading '@', never '@@')."""
from __future__ import annotations

import logging
from typing import Any

from core.db_models import UserProfile, db

logger = logging.getLogger(__name__)


def normalize_tg_username(raw: Any) -> str:
    """Return clean Telegram username without leading '@' or whitespace."""
    s = str(raw or "").strip()
    if not s:
        return ""
    s = s.lstrip("@").strip()
    # Ignore accidental pure numeric chat IDs stored in legacy telegram_id column
    if s.isdigit():
        return ""
    return s[:100]


def fetch_telegram_username(chat_id: int, *, timeout: float = 2.5) -> tuple[bool, str | None]:
    """Query Telegram Bot API getChat(chat_id) safely.

    Returns (ok, clean_username_or_None). Strictly skipped in SANDBOX_MODE=1 or when token is absent.
    """
    try:
        from app.qa.sandbox_mode import is_sandbox_mode
        if is_sandbox_mode():
            return False, None
    except Exception:
        pass
    try:
        cid = int(chat_id)
    except (TypeError, ValueError):
        return False, None
    if cid <= 0:
        return False, None
    try:
        import httpx
        from app.telegram.config import MAIN_BOT_TOKEN, ptb_api_urls
        if not MAIN_BOT_TOKEN:
            return False, None
        base_url, _ = ptb_api_urls()
        url = base_url + MAIN_BOT_TOKEN + "/getChat"
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(url, params={"chat_id": cid})
        if resp.status_code != 200:
            logger.debug("getChat(%s) HTTP %s", cid, resp.status_code)
            return False, None
        data = resp.json()
        if not data or not data.get("ok"):
            return False, None
        res = data.get("result") or {}
        uname = normalize_tg_username(res.get("username"))
        return True, (uname or None)
    except Exception as exc:
        logger.debug("getChat(%s) failed: %s", cid, type(exc).__name__)
        return False, None


def sync_profile_tg_username_from_update(chat_id: int, tg_username: str | None) -> bool:
    """Update UserProfile.telegram_id on incoming bot message/callback when username changed or empty."""
    clean = normalize_tg_username(tg_username)
    if not clean:
        return False
    try:
        profile = UserProfile.query.filter_by(telegram_chat_id=int(chat_id)).first()
        if not profile:
            return False
        current = normalize_tg_username(getattr(profile, "telegram_id", None))
        if current == clean:
            return False
        profile.telegram_id = clean
        db.session.commit()
        logger.info("tg_username_synced chat_id=%s user_id=%s username=%s", chat_id, profile.user_id, clean)
        return True
    except Exception as exc:
        try:
            db.session.rollback()
        except Exception:
            pass
        logger.debug("sync_profile_tg_username_from_update failed chat_id=%s: %s", chat_id, exc)
        return False


def refresh_all_linked_tg_usernames(*, timeout: float = 2.5) -> dict[str, Any]:
    """Backfill/refresh Telegram @usernames for all linked UserProfiles via getChat."""
    profiles = (
        UserProfile.query.filter(UserProfile.telegram_chat_id.isnot(None))
        .order_by(UserProfile.user_id.asc())
        .all()
    )
    checked = 0
    updated = 0
    no_username = 0
    errors = 0
    details: list[dict[str, Any]] = []
    for prof in profiles:
        cid = prof.telegram_chat_id
        if not cid:
            continue
        checked += 1
        ok, uname = fetch_telegram_username(int(cid), timeout=timeout)
        if not ok:
            errors += 1
            continue
        current = normalize_tg_username(getattr(prof, "telegram_id", None))
        if uname:
            if current != uname:
                prof.telegram_id = uname
                updated += 1
                details.append({"user_id": prof.user_id, "chat_id": int(cid), "username": uname, "status": "updated"})
            else:
                details.append({"user_id": prof.user_id, "chat_id": int(cid), "username": uname, "status": "unchanged"})
        else:
            no_username += 1
            if current:
                prof.telegram_id = None
                updated += 1
            details.append({"user_id": prof.user_id, "chat_id": int(cid), "username": None, "status": "no_username"})
    if updated > 0:
        db.session.commit()
    return {
        "ok": True,
        "checked": checked,
        "updated": updated,
        "no_username": no_username,
        "errors": errors,
        "details": details,
    }
