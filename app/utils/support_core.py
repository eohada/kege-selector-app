"""Shared validation and state rules for platform support requests."""
from __future__ import annotations

import re
from urllib.parse import urlsplit


SUPPORT_STATUSES = frozenset({'new', 'in_progress', 'resolved'})
SUPPORT_PRIORITIES = frozenset({'low', 'normal', 'high', 'critical'})
SUPPORT_STATUS_TRANSITIONS = {
    'new': frozenset({'in_progress', 'resolved'}),
    'in_progress': frozenset({'new', 'resolved'}),
    'resolved': frozenset({'in_progress'}),
}
_CATEGORY_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,39}$')
_SECRET_REASON_RE = re.compile(r'(?i)(password|парол|token|токен|secret|секрет|api[_ -]?key)\s*[:=]')


def normalize_support_category(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    category = value.strip().lower()
    return category if _CATEGORY_RE.fullmatch(category) else None


def normalize_support_reason(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    reason = value.strip()
    if not reason or len(reason) > 300 or _SECRET_REASON_RE.search(reason):
        return None
    return reason


def sanitize_support_url_context(value: object) -> str | None:
    """Keep only a same-site style path; discard hosts, credentials, query and fragment."""
    if not isinstance(value, str):
        return None
    raw = value.strip()[:2000]
    if not raw:
        return None
    parsed = urlsplit(raw)
    if parsed.scheme and parsed.scheme.lower() not in {'http', 'https'}:
        return None
    if parsed.netloc and not parsed.scheme:
        return None
    path = parsed.path
    if not path.startswith('/') or path.startswith('//'):
        return None
    return path[:500]
