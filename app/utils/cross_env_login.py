# -*- coding: utf-8 -*-
"""
Одноразовый подписанный токен для кросс-входа Прод ↔ Песочница.
Оба окружения должны иметь один и тот же CROSS_ENV_LOGIN_SECRET.
"""
import base64
import hmac
import hashlib
import json
from app.utils.timezone import utc_now

# TTL токена в секундах (1 минута)
CROSS_ENV_TOKEN_TTL = 60


def _sign(payload_bytes: bytes, secret: str) -> str:
    return hmac.new(secret.encode('utf-8'), payload_bytes, hashlib.sha256).hexdigest()


def build_cross_env_token(user_id: int, username: str, secret: str, audience: str) -> str:
    """Собрать токен для одного целевого окружения: base64(payload).signature."""
    if not secret or not audience or not username or not isinstance(user_id, int):
        raise ValueError('user identity, secret, and audience are required')
    exp = int(utc_now().timestamp()) + CROSS_ENV_TOKEN_TTL
    payload = {'user_id': user_id, 'username': username, 'exp': exp, 'aud': audience.strip().lower()}
    payload_b64 = base64.urlsafe_b64encode(json.dumps(payload).encode('utf-8')).decode('ascii').rstrip('=')
    sig = _sign(payload_b64.encode('utf-8'), secret)
    return f"{payload_b64}.{sig}"


def verify_cross_env_token(token: str, secret: str, audience: str):
    """
    Проверить токен. Возвращает dict с user_id, username или None при ошибке.
    """
    if not token or not secret or not audience:
        return None
    try:
        parts = token.split('.')
        if len(parts) != 2:
            return None
        payload_b64, sig = parts[0], parts[1]
        if not hmac.compare_digest(_sign(payload_b64.encode('utf-8'), secret), sig):
            return None
        pad = 4 - len(payload_b64) % 4
        if pad != 4:
            payload_b64 += '=' * pad
        raw = base64.urlsafe_b64decode(payload_b64)
        payload = json.loads(raw.decode('utf-8'))
        expires_at = payload.get('exp')
        if not isinstance(expires_at, int) or isinstance(expires_at, bool) or expires_at <= int(utc_now().timestamp()):
            return None
        if not isinstance(payload.get('user_id'), int) or not isinstance(payload.get('username'), str):
            return None
        if not hmac.compare_digest(str(payload.get('aud', '')).lower(), audience.strip().lower()):
            return None
        return {'user_id': payload['user_id'], 'username': payload['username'], 'exp': expires_at}
    except Exception:
        return None
