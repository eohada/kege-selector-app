"""Short lived, revocable Mini App sessions. Redis is required; failures deny access."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import time

import redis
from flask import current_app

logger = logging.getLogger(__name__)

SESSION_TTL = 3600
PROOF_MAX_AGE = 300


class SessionUnavailable(RuntimeError):
    pass


def ecosystem_enabled() -> bool:
    return (os.environ.get('TELEGRAM_ECOSYSTEM_V1_ENABLED') or '').lower() in {'1', 'true', 'yes', 'on'}


def _client():
    client = current_app.extensions.get('telegram_session_redis')
    if client is None:
        url = current_app.config.get('REDIS_URL')
        if not url or not url.startswith(('redis://', 'rediss://', 'unix://')):
            raise SessionUnavailable('session_store_unavailable')
        client = redis.Redis.from_url(url, decode_responses=True, socket_connect_timeout=2, socket_timeout=2)
        current_app.extensions['telegram_session_redis'] = client
    return client


def _key(kind: str, suffix: str) -> str:
    namespace = os.environ.get('TELEGRAM_SESSION_NAMESPACE') or os.environ.get('ENVIRONMENT') or 'local'
    prefix = hashlib.sha256(namespace.encode()).hexdigest()[:16]
    return f'tg:v1:{prefix}:{kind}:{suffix}'


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _call(fn):
    try:
        return fn()
    except (redis.RedisError, OSError, ValueError, TypeError, KeyError) as exc:
        logger.exception("Telegram session store operation failed: %s", type(exc).__name__)
        raise SessionUnavailable('session_store_unavailable') from exc


def rate_allowed(category: str, identity: str, *, limit: int, seconds: int) -> bool:
    key = _key('rate', f'{category}:{_digest(identity)}')

    def _increment():
        client = _client()
        with client.pipeline(transaction=True) as pipe:
            pipe.incr(key)
            pipe.ttl(key)
            count, ttl = pipe.execute()
        if int(ttl) < 0:
            client.expire(key, seconds)
        return int(count)

    return int(_call(_increment)) <= limit


def issue_session(user_id: int, chat_id: int, proof_hash: str, auth_date: int, link_version=None) -> str | None:
    now = int(time.time())
    if auth_date > now + 60 or now - auth_date > PROOF_MAX_AGE:
        return None

    def issue():
        client = _client()
        # A signed Telegram proof can establish only one session.
        if not client.set(_key('proof', _digest(proof_hash)), '1', nx=True, ex=PROOF_MAX_AGE + 60):
            return None
        generation = int(client.get(_key('generation', str(user_id))) or 0)
        token = secrets.token_urlsafe(32)
        sid = _digest(token)
        record = json.dumps({'user_id': user_id, 'chat_id': chat_id, 'link_version': link_version, 'created_at': now,
                             'expires_at': now + SESSION_TTL, 'generation': generation}, separators=(',', ':'))
        with client.pipeline(transaction=True) as pipe:
            pipe.setex(_key('session', sid), SESSION_TTL, record)
            pipe.zadd(_key('index', str(user_id)), {sid: now + SESSION_TTL})
            pipe.zremrangebyscore(_key('index', str(user_id)), '-inf', now)
            pipe.expire(_key('index', str(user_id)), SESSION_TTL)
            pipe.execute()
        return token

    return _call(issue)


def read_session(token: str) -> dict | None:
    if not isinstance(token, str) or not 32 <= len(token) <= 128:
        return None

    def read():
        client = _client()
        sid = _digest(token)
        raw = client.get(_key('session', sid))
        if not raw:
            return None
        record = json.loads(raw)
        generation = int(client.get(_key('generation', str(record['user_id']))) or 0)
        if record['expires_at'] <= int(time.time()) or record['generation'] != generation:
            return None
        return {**record, 'session_id': sid}

    return _call(read)


def list_sessions(user_id: int) -> list[dict]:
    def read():
        client = _client()
        index = _key('index', str(user_id))
        now = int(time.time())
        client.zremrangebyscore(index, '-inf', now)
        result = []
        generation = int(client.get(_key('generation', str(user_id))) or 0)
        for sid in client.zrange(index, 0, -1):
            raw = client.get(_key('session', sid))
            if raw:
                record = json.loads(raw)
                if record['generation'] == generation and record['expires_at'] > now:
                    result.append({'session_id': sid, 'created_at': record['created_at'],
                                   'expires_at': record['expires_at']})
        return result
    return _call(read)


def revoke_session(user_id: int, session_id: str | None = None, *, all_sessions=False) -> None:
    def revoke():
        client = _client()
        index = _key('index', str(user_id))
        if all_sessions:
            # Generation invalidates even sessions issued concurrently with revocation.
            with client.pipeline(transaction=True) as pipe:
                pipe.incr(_key('generation', str(user_id)))
                pipe.delete(index)
                pipe.execute()
        elif session_id and len(session_id) == 64 and all(c in '0123456789abcdef' for c in session_id):
            raw = client.get(_key('session', session_id))
            if raw and json.loads(raw).get('user_id') == user_id:
                with client.pipeline(transaction=True) as pipe:
                    pipe.delete(_key('session', session_id))
                    pipe.zrem(index, session_id)
                    pipe.execute()
    _call(revoke)
