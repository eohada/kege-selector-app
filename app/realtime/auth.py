"""Подписанные HMAC-токены для авторизации в Socket.IO namespace /live."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import time
import uuid
from typing import Any

logger = logging.getLogger(__name__)

VALID_ENVS = ("prod", "sandbox", "dev")
DEFAULT_TOKEN_TTL_SECONDS = 900  # 15 минут
PROTOCOL_VERSION = 1


def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64u_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + padding).encode("ascii"))


def get_live_env(app=None) -> str:
    """Нормализованное имя окружения для полной изоляции событий: prod | sandbox | dev."""
    try:
        from app.qa.sandbox_mode import is_sandbox_mode

        if is_sandbox_mode():
            return "sandbox"
    except Exception:
        pass

    env_candidates = [
        os.environ.get("SANDBOX_MODE"),
        os.environ.get("APP_ENV_MODE"),
        os.environ.get("ENVIRONMENT"),
    ]
    if app is not None:
        env_candidates.extend([
            app.config.get("SANDBOX_MODE"),
            app.config.get("APP_ENV_MODE"),
            app.config.get("ENVIRONMENT"),
        ])
    else:
        try:
            from flask import current_app, has_app_context

            if has_app_context():
                env_candidates.extend([
                    current_app.config.get("SANDBOX_MODE"),
                    current_app.config.get("APP_ENV_MODE"),
                    current_app.config.get("ENVIRONMENT"),
                ])
        except Exception:
            pass

    first_sandbox = env_candidates[0]
    if str(first_sandbox or "").strip().lower() in ("1", "true", "yes", "on"):
        return "sandbox"
    if len(env_candidates) > 3 and str(env_candidates[3] or "").strip().lower() in ("1", "true", "yes", "on"):
        return "sandbox"

    for raw in env_candidates:
        val = str(raw or "").strip().lower()
        if val == "sandbox":
            return "sandbox"
        if val in ("production", "prod"):
            return "prod"

    return "dev"


def resolve_env_from_host(host_or_origin: str | None) -> str | None:
    """Строгое сопоставление домена -> окружение. None для localhost/неизвестных dev-хостов."""
    raw = str(host_or_origin or "").strip().lower()
    if not raw:
        return None
    if "://" in raw:
        raw = raw.split("://", 1)[1]
    host = raw.split("/", 1)[0].split(":", 1)[0].strip()
    if host == "sandbox.boostudy.ru":
        return "sandbox"
    if host in ("boostudy.ru", "www.boostudy.ru"):
        return "prod"
    return None


def _get_signing_secret(app=None) -> str:
    """Общий секрет между boostudy_web_green, boostudy_sandbox_web и boostudy_socketio."""
    candidates: list[Any] = [os.environ.get("CROSS_ENV_LOGIN_SECRET")]
    if app is not None:
        candidates.append(app.config.get("CROSS_ENV_LOGIN_SECRET"))
        candidates.append(app.config.get("LIVE_TOKEN_SECRET"))
        candidates.append(app.config.get("SECRET_KEY"))
    else:
        try:
            from flask import current_app, has_app_context

            if has_app_context():
                candidates.append(current_app.config.get("CROSS_ENV_LOGIN_SECRET"))
                candidates.append(current_app.config.get("LIVE_TOKEN_SECRET"))
                candidates.append(current_app.config.get("SECRET_KEY"))
        except Exception:
            pass
    candidates.append(os.environ.get("SECRET_KEY"))

    for c in candidates:
        s = str(c or "").strip()
        if s:
            return s
    return "boostudy-dev-insecure-live-secret"


def _resolve_family_student_ids(user_id: int) -> list[int]:
    """Возвращает Users.id детей для подтверждённых связей FamilyTie."""
    if not user_id:
        return []
    try:
        from core.db_models import FamilyTie

        rows = (
            FamilyTie.query.with_entities(FamilyTie.student_id)
            .filter_by(parent_id=int(user_id), is_confirmed=True)
            .all()
        )
        return sorted({int(r[0]) for r in rows if r and r[0]})
    except Exception as exc:
        logger.debug("Unable to resolve FamilyTie ids for user %s: %s", user_id, exc)
        return []


def mint_live_token(
    user: Any,
    *,
    session_obj: Any | None = None,
    ttl_seconds: int = DEFAULT_TOKEN_TTL_SECONDS,
    env: str | None = None,
    family_ids: list[int] | None = None,
) -> str:
    """Создать подписанный HMAC-SHA256 токен для подключения к /live."""
    uid = int(getattr(user, "id", 0) or 0)
    if uid <= 0:
        raise ValueError("Cannot mint live token for anonymous user")

    if session_obj is None:
        try:
            from flask import has_request_context, session as flask_session

            if has_request_context():
                session_obj = flask_session
        except Exception:
            session_obj = None

    impersonator_id = None
    is_impersonating = False
    if session_obj is not None:
        raw_imp = session_obj.get("impersonator_id")
        if raw_imp:
            try:
                impersonator_id = int(raw_imp)
                is_impersonating = True
            except (TypeError, ValueError):
                impersonator_id = None
        if session_obj.get("is_impersonating") and impersonator_id:
            is_impersonating = True

    live_env = env if env in VALID_ENVS else get_live_env()
    role = str(getattr(user, "role", "") or "").strip().lower()
    if family_ids is None:
        if role == "parent":
            family_ids = _resolve_family_student_ids(uid)
        else:
            family_ids = []

    now = int(time.time())
    payload = {
        "v": PROTOCOL_VERSION,
        "jti": uuid.uuid4().hex[:16],
        "env": live_env,
        "uid": uid,
        "role": role,
        "fids": [int(x) for x in family_ids if int(x) > 0][:50],
        "imp": impersonator_id if is_impersonating else None,
        "iat": now,
        "exp": now + max(30, int(ttl_seconds)),
    }
    raw_payload = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    encoded = _b64u_encode(raw_payload)
    secret = _get_signing_secret().encode("utf-8")
    sig = hmac.new(secret, encoded.encode("ascii"), hashlib.sha256).digest()
    return f"{encoded}.{_b64u_encode(sig)}"


def verify_live_token(
    token: str | None,
    *,
    expected_env: str | None = None,
    now: int | None = None,
) -> dict[str, Any] | None:
    """Проверить HMAC-подпись, TTL и окружение токена /live. Возвращает claims или None."""
    if not token or not isinstance(token, str) or "." not in token:
        return None
    parts = token.split(".", 1)
    if len(parts) != 2:
        return None
    encoded, sig_b64 = parts
    if not encoded or not sig_b64:
        return None

    secret = _get_signing_secret().encode("utf-8")
    expected_sig = _b64u_encode(hmac.new(secret, encoded.encode("ascii"), hashlib.sha256).digest())
    if not hmac.compare_digest(expected_sig, sig_b64):
        return None

    try:
        data = json.loads(_b64u_decode(encoded).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None

    env = str(data.get("env") or "").strip().lower()
    if env not in VALID_ENVS:
        return None
    if expected_env and env != expected_env:
        return None

    try:
        uid = int(data.get("uid") or 0)
        exp = int(data.get("exp") or 0)
    except (TypeError, ValueError):
        return None
    if uid <= 0:
        return None

    current_ts = int(time.time()) if now is None else int(now)
    if exp < current_ts:
        return None

    role = str(data.get("role") or "").strip().lower()
    raw_fids = data.get("fids") or []
    fids: list[int] = []
    if isinstance(raw_fids, list):
        for item in raw_fids[:50]:
            try:
                ival = int(item)
                if ival > 0:
                    fids.append(ival)
            except (TypeError, ValueError):
                continue

    imp_id = data.get("imp")
    try:
        imp_id = int(imp_id) if imp_id else None
    except (TypeError, ValueError):
        imp_id = None

    return {
        "v": int(data.get("v") or 1),
        "jti": str(data.get("jti") or ""),
        "env": env,
        "uid": uid,
        "role": role,
        "fids": sorted(set(fids)),
        "imp": imp_id,
        "iat": int(data.get("iat") or 0),
        "exp": exp,
    }


def compute_allowed_rooms(claims: dict[str, Any]) -> list[str]:
    """Вычислить серверный список комнат строго из проверенных claims токена."""
    env = claims["env"]
    uid = int(claims["uid"])
    role = str(claims.get("role") or "").strip().lower()
    fids = claims.get("fids") or []

    rooms = [f"{env}:user:{uid}"]
    for child_uid in fids:
        rooms.append(f"{env}:family_of:{int(child_uid)}")
    if role in ("creator", "chief_admin", "admin", "chief_tester", "tester"):
        rooms.append(f"{env}:role:{role}")
    return sorted(set(rooms))
