"""Sandbox runtime helpers: mode detection, God-Mode, Virtual TG Outbox,
SSO Handoff tokens, and signed internal QA Bridge (Prod <-> Sandbox).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from flask import current_app, has_app_context, has_request_context, session
import requests

logger = logging.getLogger(__name__)

_TRUTHY = frozenset({"1", "true", "yes", "on", "enabled"})
_ROOT_DIR = Path(__file__).resolve().parents[2]
_VERSION_CACHE: str | None = None
_GOD_ROLES = frozenset({"tester", "chief_tester", "admin", "chief_admin", "creator"})

# In-memory fallback outbox if DB table is temporarily unavailable in minimal tests
_MEM_TG_OUTBOX: list[dict[str, Any]] = []


def get_app_version() -> str:
    """Read application version from VERSION file (cached per process)."""
    global _VERSION_CACHE
    env_ver = (os.environ.get("APP_VERSION") or "").strip()
    if env_ver:
        return env_ver.lstrip("v")
    if _VERSION_CACHE:
        return _VERSION_CACHE
    try:
        vfile = _ROOT_DIR / "VERSION"
        if vfile.is_file():
            val = vfile.read_text(encoding="utf-8").strip().lstrip("v")
            if val:
                _VERSION_CACHE = val
                return val
    except Exception:
        pass
    return "3.32.0"


def is_sandbox_mode() -> bool:
    """True when running in isolated sandbox mode."""
    if has_app_context():
        cfg = current_app.config.get("SANDBOX_MODE")
        if cfg is not None:
            return bool(cfg)
        env_cfg = str(
            current_app.config.get("APP_ENV_MODE")
            or current_app.config.get("ENVIRONMENT")
            or ""
        ).strip().lower()
        if env_cfg == "sandbox":
            return True
    if str(os.environ.get("SANDBOX_MODE") or "").strip().lower() in _TRUTHY:
        return True
    if str(os.environ.get("IS_SANDBOX") or "").strip().lower() in _TRUTHY:
        return True
    if str(os.environ.get("APP_ENV_MODE") or "").strip().lower() == "sandbox":
        return True
    if str(os.environ.get("ENVIRONMENT") or "").strip().lower() == "sandbox":
        return True
    return False


def get_env_mode() -> str:
    return "sandbox" if is_sandbox_mode() else "prod"


# ---------------------------------------------------------------------------
# Force Mode (STRICTLY SANDBOX_MODE ONLY — physically impossible on prod!)
# ---------------------------------------------------------------------------

_FORCE_BYPASS_TLS = threading.local()


def is_sandbox_force_mode() -> bool:
    """True ONLY when SANDBOX_MODE is active AND Force Mode (or internal bypass) is on.

    On production (boostudy.ru) this unconditionally returns False.
    """
    if not is_sandbox_mode():
        return False
    if getattr(_FORCE_BYPASS_TLS, "depth", 0) > 0:
        return True
    if has_request_context():
        try:
            return bool(session.get("sandbox_force_mode", False))
        except Exception:
            return False
    return False


def set_sandbox_force_mode(enabled: bool) -> bool:
    """Persist Force Mode in session strictly inside SANDBOX_MODE."""
    if not is_sandbox_mode():
        raise RuntimeError("Force Mode is strictly forbidden outside SANDBOX_MODE")
    val = bool(enabled)
    if has_request_context():
        session["sandbox_force_mode"] = val
        session.modified = True
    return val


@contextmanager
def sandbox_bypass_exposure():
    """Temporarily bypass task exposure cooldown during sandbox scenario seeding."""
    if not is_sandbox_mode():
        yield
        return
    prev = getattr(_FORCE_BYPASS_TLS, "depth", 0)
    _FORCE_BYPASS_TLS.depth = prev + 1
    try:
        yield
    finally:
        _FORCE_BYPASS_TLS.depth = prev


def is_sandbox_god_mode(user: Any) -> bool:
    """In SANDBOX_MODE, testers and admins get full God-Mode access."""
    if not is_sandbox_mode():
        return False
    if not user or not getattr(user, "is_authenticated", False):
        return False
    role = str(getattr(user, "role", "") or "").strip().lower()
    if role in _GOD_ROLES:
        return True
    roles_fn = getattr(user, "roles", None)
    if callable(roles_fn):
        try:
            for r in roles_fn():
                rv = str(getattr(r, "role", r) or "").strip().lower()
                if rv in _GOD_ROLES:
                    return True
        except Exception:
            pass
    return False


def _shared_secret(explicit: str | None = None) -> bytes:
    if explicit:
        return explicit.encode("utf-8")
    candidates = [
        os.environ.get("QA_BRIDGE_SECRET"),
        os.environ.get("CROSS_ENV_LOGIN_SECRET"),
    ]
    if has_app_context():
        candidates.append(current_app.config.get("QA_BRIDGE_SECRET"))
        candidates.append(current_app.config.get("CROSS_ENV_LOGIN_SECRET"))
        candidates.append(current_app.config.get("SECRET_KEY"))
    candidates.append(os.environ.get("SECRET_KEY"))
    for c in candidates:
        if c and str(c).strip():
            return str(c).strip().encode("utf-8")
    return b"boostudy-dev-sandbox-secret"


# ---------------------------------------------------------------------------
# SSO Handoff Tokens (1-click Prod <-> Sandbox, TTL 60s, HMAC-SHA256)
# ---------------------------------------------------------------------------

def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(val: str) -> bytes:
    pad = "=" * ((4 - len(val) % 4) % 4)
    return base64.urlsafe_b64decode(val + pad)


def create_handoff_token(
    *,
    user_id: int,
    username: str,
    role: str,
    target_env: str,
    ttl_seconds: int = 60,
    email: str = "",
    full_name: str = "",
    secret: str | None = None,
) -> str:
    """Create a signed short-lived SSO handoff token."""
    now = int(time.time())
    payload = {
        "uid": int(user_id),
        "usr": str(username),
        "role": str(role or "tester").lower(),
        "email": str(email or ""),
        "name": str(full_name or username),
        "src": get_env_mode(),
        "tgt": str(target_env).strip().lower(),
        "iat": now,
        "exp": now + max(1, int(ttl_seconds)),
        "nonce": secrets.token_hex(8),
    }
    body = _b64url_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = hmac.new(_shared_secret(secret), body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64url_encode(sig)}"


def verify_handoff_token(
    token: str,
    *,
    expected_env: str | None = None,
    secret: str | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Verify HMAC signature, expiration, and optional target environment."""
    if not token or "." not in token:
        return None, "missing_or_malformed_token"
    try:
        body, sig_b64 = token.split(".", 1)
        expected_sig = hmac.new(_shared_secret(secret), body.encode("ascii"), hashlib.sha256).digest()
        provided_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, provided_sig):
            return None, "invalid_signature"
        payload = json.loads(_b64url_decode(body).decode("utf-8"))
    except Exception:
        return None, "decode_failed"

    exp = int(payload.get("exp") or 0)
    if int(time.time()) > exp:
        return None, "token_expired"
    if expected_env and str(payload.get("tgt") or "").lower() != expected_env.lower():
        return None, "wrong_target_env"
    return payload, None


# ---------------------------------------------------------------------------
# Signed Internal QA Bridge (Sandbox -> Prod live QA store)
# ---------------------------------------------------------------------------

def get_qa_bridge_url() -> str:
    url = ""
    if has_app_context():
        url = str(current_app.config.get("QA_BRIDGE_URL") or "").strip()
    if not url:
        url = str(os.environ.get("QA_BRIDGE_URL") or "").strip()
    return url.rstrip("/")


def sign_bridge_request(body_bytes: bytes, ts: str | None = None, secret: str | None = None) -> tuple[str, str]:
    ts = ts or str(int(time.time()))
    msg = ts.encode("ascii") + b"." + body_bytes
    sig = hmac.new(_shared_secret(secret), msg, hashlib.sha256).hexdigest()
    return ts, sig


def verify_bridge_signature(body_bytes: bytes, ts: str, sig: str, *, max_skew: int = 120, secret: str | None = None) -> bool:
    if not ts or not sig:
        return False
    try:
        ts_int = int(ts)
    except (TypeError, ValueError):
        return False
    if abs(int(time.time()) - ts_int) > max_skew:
        return False
    _, expected = sign_bridge_request(body_bytes, ts=ts, secret=secret)
    return hmac.compare_digest(expected, sig)


def bridge_call(method: str, path: str, payload: dict[str, Any] | None = None, timeout: int = 6) -> dict[str, Any] | None:
    """Call the signed internal QA bridge on boostudy_web_green (if configured)."""
    base = get_qa_bridge_url()
    if not base or not is_sandbox_mode():
        return None
    url = f"{base}{path}"
    body_bytes = json.dumps(payload or {}, separators=(",", ":"), ensure_ascii=False).encode("utf-8") if method.upper() != "GET" else b""
    ts, sig = sign_bridge_request(body_bytes)
    headers = {
        "Content-Type": "application/json",
        "X-QA-Bridge-Ts": ts,
        "X-QA-Bridge-Sig": sig,
    }
    try:
        if method.upper() == "GET":
            resp = requests.get(url, headers=headers, timeout=timeout)
        else:
            resp = requests.post(url, data=body_bytes, headers=headers, timeout=timeout)
        if resp.ok:
            return resp.json()
        logger.warning("QA bridge %s %s returned %s: %s", method, path, resp.status_code, resp.text[:200])
    except Exception as exc:
        logger.warning("QA bridge %s %s error: %s", method, path, exc)
    return None


# ---------------------------------------------------------------------------
# Virtual Telegram Outbox (Intercepts all TG sends in SANDBOX_MODE)
# ---------------------------------------------------------------------------

def ensure_tg_outbox_table() -> None:
    """Create sandbox_tg_outbox table inside sandbox DB (never touches prod)."""
    if not is_sandbox_mode():
        return
    try:
        from core.db_models import db
        with db.engine.begin() as conn:
            conn.exec_driver_sql(
                """
                CREATE TABLE IF NOT EXISTS sandbox_tg_outbox (
                    id SERIAL PRIMARY KEY,
                    chat_id VARCHAR(64),
                    recipient_name VARCHAR(200),
                    recipient_role VARCHAR(64),
                    bot_type VARCHAR(32) DEFAULT 'main',
                    method VARCHAR(64) DEFAULT 'sendMessage',
                    text TEXT NOT NULL DEFAULT '',
                    parse_mode VARCHAR(32),
                    reply_markup JSONB,
                    raw_payload JSONB,
                    event_kind VARCHAR(64),
                    is_read BOOLEAN NOT NULL DEFAULT FALSE,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
            conn.exec_driver_sql("ALTER TABLE sandbox_tg_outbox ADD COLUMN IF NOT EXISTS raw_payload JSONB")
            conn.exec_driver_sql("ALTER TABLE sandbox_tg_outbox ADD COLUMN IF NOT EXISTS event_kind VARCHAR(64)")
    except Exception:
        # SQLite fallback for unit tests
        try:
            from core.db_models import db
            with db.engine.begin() as conn:
                conn.exec_driver_sql(
                    """
                    CREATE TABLE IF NOT EXISTS sandbox_tg_outbox (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        chat_id VARCHAR(64),
                        recipient_name VARCHAR(200),
                        recipient_role VARCHAR(64),
                        bot_type VARCHAR(32) DEFAULT 'main',
                        method VARCHAR(64) DEFAULT 'sendMessage',
                        text TEXT NOT NULL DEFAULT '',
                        parse_mode VARCHAR(32),
                        reply_markup TEXT,
                        raw_payload TEXT,
                        event_kind VARCHAR(64),
                        is_read BOOLEAN NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                for col_ddl in (
                    "ALTER TABLE sandbox_tg_outbox ADD COLUMN raw_payload TEXT",
                    "ALTER TABLE sandbox_tg_outbox ADD COLUMN event_kind VARCHAR(64)",
                ):
                    try:
                        conn.exec_driver_sql(col_ddl)
                    except Exception:
                        pass
        except Exception as inner:
            logger.debug("sandbox_tg_outbox table init fallback: %s", inner)


def _resolve_recipient_meta(chat_id: Any) -> tuple[str, str]:
    if not chat_id or not has_app_context():
        return ("", "")
    try:
        from core.db_models import User
        cid = str(chat_id).strip()
        user = None
        if cid.lstrip("-").isdigit():
            user = User.query.filter(
                (User.telegram_chat_id == int(cid)) | (User.tg_id == int(cid))
            ).first()
        if user:
            return (getattr(user, "full_name", None) or user.username or "", str(user.role or ""))
    except Exception:
        pass
    return ("", "")


def record_sandbox_tg_message(
    *,
    chat_id: Any,
    text: str,
    reply_markup: Any = None,
    bot_type: str = "main",
    method: str = "sendMessage",
    parse_mode: str | None = None,
    raw_payload: dict[str, Any] | None = None,
    event_kind: str | None = None,
) -> dict[str, Any]:
    """Intercept and store a Telegram Bot API payload 1-to-1 in sandbox_tg_outbox."""
    now_iso = datetime.now(timezone.utc).isoformat()
    recipient_name, recipient_role = _resolve_recipient_meta(chat_id)
    effective_raw = dict(raw_payload) if isinstance(raw_payload, dict) else {
        "chat_id": chat_id,
        "text": str(text or ""),
        **({"parse_mode": parse_mode} if parse_mode else {}),
        **({"reply_markup": reply_markup} if reply_markup else {}),
    }
    effective_text = str(
        effective_raw.get("text")
        if "text" in effective_raw and effective_raw.get("text") is not None
        else (effective_raw.get("caption") if effective_raw.get("caption") is not None else (text or ""))
    )
    effective_pm = effective_raw.get("parse_mode") if "parse_mode" in effective_raw else parse_mode
    effective_markup = effective_raw.get("reply_markup") if "reply_markup" in effective_raw else reply_markup
    entry = {
        "chat_id": str(chat_id or effective_raw.get("chat_id") or ""),
        "recipient_name": recipient_name or f"TG #{chat_id}",
        "recipient_role": recipient_role or "user",
        "bot_type": str(bot_type or "main"),
        "method": str(method or "sendMessage"),
        "text": effective_text,
        "parse_mode": effective_pm or "",
        "reply_markup": effective_markup,
        "raw_payload": effective_raw,
        "event_kind": str(event_kind or ""),
        "is_read": False,
        "created_at": now_iso,
    }

    stored = False
    if has_app_context():
        try:
            ensure_tg_outbox_table()
            from sqlalchemy import text as sql_text
            from core.db_models import db
            dialect = db.engine.dialect.name
            markup_val = json.dumps(effective_markup, ensure_ascii=False) if effective_markup else None
            raw_val = json.dumps(effective_raw, ensure_ascii=False, default=str)
            with db.engine.begin() as conn:
                if dialect == "postgresql":
                    res = conn.execute(
                        sql_text(
                            """
                            INSERT INTO sandbox_tg_outbox
                                (chat_id, recipient_name, recipient_role, bot_type, method, text, parse_mode, reply_markup, raw_payload, event_kind, is_read)
                            VALUES
                                (:chat_id, :recipient_name, :recipient_role, :bot_type, :method, :text, :parse_mode, CAST(:reply_markup AS jsonb), CAST(:raw_payload AS jsonb), :event_kind, FALSE)
                            RETURNING id
                            """
                        ),
                        {
                            "chat_id": entry["chat_id"],
                            "recipient_name": entry["recipient_name"],
                            "recipient_role": entry["recipient_role"],
                            "bot_type": entry["bot_type"],
                            "method": entry["method"],
                            "text": entry["text"],
                            "parse_mode": entry["parse_mode"],
                            "reply_markup": markup_val,
                            "raw_payload": raw_val,
                            "event_kind": entry["event_kind"],
                        },
                    )
                    entry["id"] = res.scalar()
                else:
                    res = conn.execute(
                        sql_text(
                            """
                            INSERT INTO sandbox_tg_outbox
                                (chat_id, recipient_name, recipient_role, bot_type, method, text, parse_mode, reply_markup, raw_payload, event_kind, is_read, created_at)
                            VALUES
                                (:chat_id, :recipient_name, :recipient_role, :bot_type, :method, :text, :parse_mode, :reply_markup, :raw_payload, :event_kind, 0, :created_at)
                            """
                        ),
                        {
                            "chat_id": entry["chat_id"],
                            "recipient_name": entry["recipient_name"],
                            "recipient_role": entry["recipient_role"],
                            "bot_type": entry["bot_type"],
                            "method": entry["method"],
                            "text": entry["text"],
                            "parse_mode": entry["parse_mode"],
                            "reply_markup": markup_val,
                            "raw_payload": raw_val,
                            "event_kind": entry["event_kind"],
                            "created_at": now_iso,
                        },
                    )
                    entry["id"] = res.lastrowid
                stored = True
        except Exception as exc:
            logger.debug("record_sandbox_tg_message DB fallback: %s", exc)

    if not stored:
        entry["id"] = len(_MEM_TG_OUTBOX) + 1
        _MEM_TG_OUTBOX.insert(0, entry)

    logger.info("[SANDBOX TG INTERCEPT] method=%s kind=%s chat_id=%s len=%d", method, entry["event_kind"], chat_id, len(entry["text"]))
    return {"ok": True, "sandbox_intercepted": True, "result": {"message_id": entry.get("id") or 1}}


def list_sandbox_tg_messages(limit: int = 100) -> list[dict[str, Any]]:
    """Return intercepted Telegram messages newest first."""
    if has_app_context():
        try:
            ensure_tg_outbox_table()
            from sqlalchemy import text as sql_text
            from core.db_models import db
            with db.engine.connect() as conn:
                rows = conn.execute(
                    sql_text(
                        "SELECT id, chat_id, recipient_name, recipient_role, bot_type, method, text, parse_mode, reply_markup, raw_payload, event_kind, is_read, created_at "
                        "FROM sandbox_tg_outbox ORDER BY id DESC LIMIT :lim"
                    ),
                    {"lim": int(limit)},
                ).mappings().all()
            out = []
            for r in rows:
                rm = r["reply_markup"]
                if isinstance(rm, str):
                    try:
                        rm = json.loads(rm)
                    except Exception:
                        rm = None
                rp = r["raw_payload"]
                if isinstance(rp, str):
                    try:
                        rp = json.loads(rp)
                    except Exception:
                        rp = None
                if not rp:
                    rp = {
                        "chat_id": r["chat_id"],
                        "text": r["text"],
                        **({"parse_mode": r["parse_mode"]} if r["parse_mode"] else {}),
                        **({"reply_markup": rm} if rm else {}),
                    }
                ca = r["created_at"]
                out.append({
                    "id": r["id"],
                    "chat_id": r["chat_id"],
                    "recipient_name": r["recipient_name"],
                    "recipient_role": r["recipient_role"],
                    "bot_type": r["bot_type"],
                    "method": r["method"],
                    "text": r["text"],
                    "parse_mode": r["parse_mode"] or "",
                    "reply_markup": rm,
                    "raw_payload": rp,
                    "event_kind": r["event_kind"] or "",
                    "is_read": bool(r["is_read"]),
                    "created_at": ca.isoformat() if hasattr(ca, "isoformat") else str(ca),
                })
            return out
        except Exception as exc:
            logger.debug("list_sandbox_tg_messages fallback: %s", exc)
    return list(_MEM_TG_OUTBOX[:limit])


def count_unread_sandbox_tg() -> int:
    if has_app_context():
        try:
            ensure_tg_outbox_table()
            from sqlalchemy import text as sql_text
            from core.db_models import db
            with db.engine.connect() as conn:
                val = conn.execute(
                    sql_text("SELECT COUNT(*) FROM sandbox_tg_outbox WHERE is_read = FALSE")
                    if db.engine.dialect.name == "postgresql"
                    else sql_text("SELECT COUNT(*) FROM sandbox_tg_outbox WHERE is_read = 0")
                ).scalar()
            return int(val or 0)
        except Exception:
            pass
    return sum(1 for m in _MEM_TG_OUTBOX if not m.get("is_read"))


def mark_all_sandbox_tg_read() -> None:
    if has_app_context():
        try:
            ensure_tg_outbox_table()
            from sqlalchemy import text as sql_text
            from core.db_models import db
            with db.engine.begin() as conn:
                conn.execute(
                    sql_text("UPDATE sandbox_tg_outbox SET is_read = TRUE")
                    if db.engine.dialect.name == "postgresql"
                    else sql_text("UPDATE sandbox_tg_outbox SET is_read = 1")
                )
        except Exception:
            pass
    for m in _MEM_TG_OUTBOX:
        m["is_read"] = True


def clear_sandbox_tg_messages() -> int:
    count = 0
    if has_app_context():
        try:
            ensure_tg_outbox_table()
            from sqlalchemy import text as sql_text
            from core.db_models import db
            with db.engine.begin() as conn:
                res = conn.execute(sql_text("DELETE FROM sandbox_tg_outbox"))
                count = int(res.rowcount or 0)
        except Exception:
            pass
    if not count:
        count = len(_MEM_TG_OUTBOX)
    _MEM_TG_OUTBOX.clear()
    return count
