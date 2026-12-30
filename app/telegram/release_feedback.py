"""Persistent reactions, 1-5 ratings, follow-up comments & analytics for Telegram release updates.

Zero-migration storage:
  Per-proposal JSON stored in SystemSettings under key `release_feedback_v1:<proposal_id>`
  with atomic `with_for_update()` updates so full history survives Redis flushes and restarts.

Callback protocol (<= 64 bytes):
  - `relfb:e:<proposal_id>:<like|dislike|fire|cry>`
  - `relfb:r:<proposal_id>:<1..5>`
  - `relfb:skip:<proposal_id>`
  - `relstats:list:<page>`
  - `relstats:view:<proposal_id>:<comments_page>`
"""
from __future__ import annotations

import html
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any

from app.models import SystemSetting, TelegramDelivery, User, UserProfile, db, moscow_now

logger = logging.getLogger(__name__)

REACTION_SPECS: tuple[tuple[str, str, str], ...] = (
    ('like', '👍', 'Лайк'),
    ('dislike', '👎', 'Дизлайк'),
    ('fire', '🔥', 'Огонёк'),
    ('cry', '😢', 'Грусть'),
)
REACTION_KEYS = frozenset(k for k, _, _ in REACTION_SPECS)
REACTION_EMOJI_MAP = {k: e for k, e, _ in REACTION_SPECS}
REACTION_LABEL_MAP = {k: lbl for k, _, lbl in REACTION_SPECS}

RATING_VALUES = (1, 2, 3, 4, 5)
AWAITING_TTL_SECONDS = 1800
MAX_COMMENT_LEN = 2000
FEEDBACK_PROMPT_TEXT = 'Что именно понравилось/не понравилось, как стоит сделать лучше?'

_KEY_PREFIX = 'release_feedback_v1:'
_AWAIT_KEY_PREFIX = 'release_feedback_await:'
_MEM_AWAITING: dict[int, dict[str, Any]] = {}


def _utc_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def _setting_key(proposal_id: int) -> str:
    return f'{_KEY_PREFIX}{int(proposal_id)}'


def _load_bucket(proposal_id: int, *, for_update: bool = False) -> tuple[SystemSetting | None, dict[str, Any]]:
    key = _setting_key(proposal_id)
    q = SystemSetting.query.filter_by(setting_key=key)
    if for_update and db.engine.dialect.name != 'sqlite':
        q = q.with_for_update()
    row = q.first()
    if row and row.setting_value:
        try:
            data = json.loads(row.setting_value)
            if isinstance(data, dict):
                data.setdefault('proposal_id', int(proposal_id))
                data.setdefault('version', '')
                data.setdefault('responses', {})
                if not isinstance(data['responses'], dict):
                    data['responses'] = {}
                return row, data
        except Exception:
            logger.warning('Corrupt JSON in %s; resetting structure', key)
    return row, {'proposal_id': int(proposal_id), 'version': '', 'responses': {}}


def _save_bucket(proposal_id: int, row: SystemSetting | None, data: dict[str, Any]) -> None:
    key = _setting_key(proposal_id)
    raw = json.dumps(data, ensure_ascii=False, separators=(',', ':'))
    if row is None:
        row = SystemSetting(
            setting_key=key,
            setting_value=raw,
            description=f'Отзывы и оценки к релизу #{int(proposal_id)}',
            updated_at=moscow_now(),
        )
        db.session.add(row)
    else:
        row.setting_value = raw
        row.updated_at = moscow_now()
    db.session.commit()


def build_release_feedback_keyboard(
    proposal_id: int,
    selected_emoji: str | None = None,
    selected_rating: int | None = None,
) -> dict[str, Any]:
    """Return Telegram Bot API dict markup with 2 persistent rows: 4 emojis + 1..5."""
    pid = int(proposal_id)
    row_emojis = []
    for key, glyph, _label in REACTION_SPECS:
        text = f'✓ {glyph}' if selected_emoji == key else glyph
        row_emojis.append({'text': text, 'callback_data': f'relfb:e:{pid}:{key}'})

    row_ratings = []
    for val in RATING_VALUES:
        text = f'✓ {val}' if selected_rating == val else str(val)
        row_ratings.append({'text': text, 'callback_data': f'relfb:r:{pid}:{val}'})

    return {'inline_keyboard': [row_emojis, row_ratings]}


def _respondent_identity(chat_id: int, user: User | None = None, tg_user: Any = None) -> dict[str, Any]:
    if user is None and chat_id:
        prof = UserProfile.query.filter_by(telegram_chat_id=int(chat_id)).first()
        if prof:
            user = db.session.get(User, prof.user_id)
    else:
        prof = UserProfile.query.filter_by(user_id=user.id).first() if user else None

    if user:
        full_name = ''
        if prof:
            full_name = ' '.join(
                p for p in [getattr(prof, 'first_name', None), getattr(prof, 'last_name', None)] if p
            ).strip()
        full_name = full_name or getattr(user, 'full_name', None) or user.username or f'User #{user.id}'
        username = (
            getattr(prof, 'telegram_username', None)
            or getattr(user, 'username', None)
            or ''
        )
        return {
            'key': str(user.id),
            'user_id': int(user.id),
            'chat_id': int(chat_id) if chat_id else (int(prof.telegram_chat_id) if prof and prof.telegram_chat_id else None),
            'username': str(username).lstrip('@'),
            'full_name': full_name,
            'role': str(getattr(user, 'role', 'student') or 'student').lower(),
        }

    tg_username = getattr(tg_user, 'username', None) or ''
    tg_name = ' '.join(
        p for p in [getattr(tg_user, 'first_name', None), getattr(tg_user, 'last_name', None)] if p
    ).strip() or tg_username or f'chat_{chat_id}'
    return {
        'key': f'chat:{int(chat_id)}',
        'user_id': None,
        'chat_id': int(chat_id),
        'username': str(tg_username).lstrip('@'),
        'full_name': tg_name,
        'role': 'student',
    }


def _resolve_proposal_version(proposal_id: int) -> str:
    try:
        from app.telegram.release_updates import ReleaseUpdateProposal
        p = db.session.get(ReleaseUpdateProposal, int(proposal_id))
        return str(p.version) if p and p.version else ''
    except Exception:
        return ''


def record_release_reaction(
    proposal_id: int,
    *,
    chat_id: int,
    emoji: str | None = None,
    rating: int | None = None,
    user: User | None = None,
    tg_user: Any = None,
) -> dict[str, Any]:
    """Save/update one emoji AND/OR one 1-5 rating without overwriting the other.

    Returns dict: {entry, should_prompt, version}.
    """
    if emoji is not None and emoji not in REACTION_KEYS:
        raise ValueError(f'invalid_emoji:{emoji}')
    if rating is not None and (isinstance(rating, bool) or int(rating) not in RATING_VALUES):
        raise ValueError(f'invalid_rating:{rating}')

    ident = _respondent_identity(chat_id, user=user, tg_user=tg_user)
    resp_key = ident['key']
    version = _resolve_proposal_version(proposal_id)

    try:
        row, data = _load_bucket(proposal_id, for_update=True)
        if version and not data.get('version'):
            data['version'] = version
        existing = data['responses'].get(resp_key)
        if not isinstance(existing, dict):
            existing = {}

        entry = {
            'user_id': ident['user_id'],
            'chat_id': ident['chat_id'],
            'username': ident['username'] or existing.get('username') or '',
            'full_name': ident['full_name'] or existing.get('full_name') or '',
            'role': ident['role'] or existing.get('role') or 'student',
            'emoji': emoji if emoji is not None else existing.get('emoji'),
            'rating': int(rating) if rating is not None else existing.get('rating'),
            'comment': existing.get('comment'),
            'comment_at': existing.get('comment_at'),
            'updated_at': _utc_iso(),
            'prompt_sent': bool(existing.get('prompt_sent')),
        }

        has_active_wait = False
        awaiting = get_awaiting_feedback(chat_id)
        if awaiting and int(awaiting.get('proposal_id') or 0) == int(proposal_id):
            has_active_wait = True

        should_prompt = (not entry.get('comment')) and (not entry['prompt_sent']) and (not has_active_wait)
        if should_prompt:
            entry['prompt_sent'] = True

        data['responses'][resp_key] = entry
        _save_bucket(proposal_id, row, data)
        return {
            'entry': entry,
            'should_prompt': should_prompt,
            'version': data.get('version') or version,
            'proposal_id': int(proposal_id),
        }
    except Exception:
        db.session.rollback()
        raise


def record_release_comment(
    proposal_id: int,
    *,
    chat_id: int,
    comment_text: str,
    user: User | None = None,
    tg_user: Any = None,
) -> dict[str, Any]:
    """Persist user's text feedback for a release proposal."""
    cleaned = (comment_text or '').strip()[:MAX_COMMENT_LEN]
    if not cleaned:
        raise ValueError('empty_comment')

    ident = _respondent_identity(chat_id, user=user, tg_user=tg_user)
    resp_key = ident['key']
    version = _resolve_proposal_version(proposal_id)

    try:
        row, data = _load_bucket(proposal_id, for_update=True)
        if version and not data.get('version'):
            data['version'] = version
        existing = data['responses'].get(resp_key)
        if not isinstance(existing, dict):
            existing = {}

        now_iso = _utc_iso()
        entry = {
            'user_id': ident['user_id'],
            'chat_id': ident['chat_id'],
            'username': ident['username'] or existing.get('username') or '',
            'full_name': ident['full_name'] or existing.get('full_name') or '',
            'role': ident['role'] or existing.get('role') or 'student',
            'emoji': existing.get('emoji'),
            'rating': existing.get('rating'),
            'comment': cleaned,
            'comment_at': now_iso,
            'updated_at': now_iso,
            'prompt_sent': True,
        }
        data['responses'][resp_key] = entry
        _save_bucket(proposal_id, row, data)
        clear_awaiting_feedback(chat_id)
        return {
            'entry': entry,
            'version': data.get('version') or version,
            'proposal_id': int(proposal_id),
        }
    except Exception:
        db.session.rollback()
        raise


# ---------------------------------------------------------------------------
# Awaiting-feedback dialog state (Redis TTL 30m + SystemSettings/memory fallback)
# ---------------------------------------------------------------------------

def set_awaiting_feedback(chat_id: int, proposal_id: int, version: str) -> None:
    cid = int(chat_id)
    payload = {
        'proposal_id': int(proposal_id),
        'version': str(version or ''),
        'asked_at': _utc_iso(),
        'expires_at': int(time.time()) + AWAITING_TTL_SECONDS,
    }
    _MEM_AWAITING[cid] = payload
    try:
        from app.runtime_state import set_json
        set_json(f'{_AWAIT_KEY_PREFIX}{cid}', payload, ttl_seconds=AWAITING_TTL_SECONDS)
    except Exception:
        pass


def get_awaiting_feedback(chat_id: int) -> dict[str, Any] | None:
    cid = int(chat_id)
    now_ts = int(time.time())
    try:
        from app.runtime_state import get_json
        data = get_json(f'{_AWAIT_KEY_PREFIX}{cid}')
        if isinstance(data, dict) and data.get('proposal_id'):
            if int(data.get('expires_at') or 0) > now_ts:
                return data
            clear_awaiting_feedback(cid)
            return None
    except Exception:
        pass
    mem = _MEM_AWAITING.get(cid)
    if mem:
        if int(mem.get('expires_at') or 0) > now_ts:
            return mem
        _MEM_AWAITING.pop(cid, None)
    return None


def clear_awaiting_feedback(chat_id: int) -> None:
    cid = int(chat_id)
    _MEM_AWAITING.pop(cid, None)
    try:
        from app.runtime_state import set_json
        set_json(f'{_AWAIT_KEY_PREFIX}{cid}', {}, ttl_seconds=1)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Analytics & aggregation (single source of truth for Admin & Command Center)
# ---------------------------------------------------------------------------

def _delivery_counts_by_proposal() -> dict[int, dict[str, int]]:
    out: dict[int, dict[str, int]] = {}
    try:
        rows = (
            TelegramDelivery.query
            .filter(TelegramDelivery.dedupe_key.like('release_update:%'))
            .with_entities(TelegramDelivery.dedupe_key, TelegramDelivery.status)
            .all()
        )
        for dk, st in rows:
            parts = str(dk or '').split(':')
            if len(parts) < 3 or not parts[1].isdigit():
                continue
            pid = int(parts[1])
            bucket = out.setdefault(pid, {'total': 0, 'sent': 0, 'pending': 0, 'failed': 0})
            bucket['total'] += 1
            st_low = str(st or '').lower()
            if st_low == 'sent':
                bucket['sent'] += 1
            elif st_low in ('pending', 'processing', 'retry'):
                bucket['pending'] += 1
            else:
                bucket['failed'] += 1
    except Exception:
        pass
    return out


def _compute_stats_from_bucket(data: dict[str, Any]) -> dict[str, Any]:
    responses_map = data.get('responses') if isinstance(data.get('responses'), dict) else {}
    emoji_counts = {k: 0 for k, _, _ in REACTION_SPECS}
    rating_dist = {str(v): 0 for v in RATING_VALUES}
    rating_sum = 0
    rating_count = 0
    comment_count = 0
    items: list[dict[str, Any]] = []

    for r in responses_map.values():
        if not isinstance(r, dict):
            continue
        em = r.get('emoji')
        if em in emoji_counts:
            emoji_counts[em] += 1
        rt = r.get('rating')
        if isinstance(rt, int) and not isinstance(rt, bool) and rt in RATING_VALUES:
            rating_dist[str(rt)] += 1
            rating_sum += rt
            rating_count += 1
        cm = (r.get('comment') or '').strip()
        if cm:
            comment_count += 1
        items.append({
            'user_id': r.get('user_id'),
            'chat_id': r.get('chat_id'),
            'username': r.get('username') or '',
            'full_name': r.get('full_name') or r.get('username') or 'Пользователь',
            'role': str(r.get('role') or 'student').lower(),
            'emoji': em,
            'emoji_glyph': REACTION_EMOJI_MAP.get(em, ''),
            'emoji_label': REACTION_LABEL_MAP.get(em, ''),
            'rating': rt if isinstance(rt, int) and rt in RATING_VALUES else None,
            'comment': cm,
            'comment_at': r.get('comment_at') or '',
            'updated_at': r.get('updated_at') or '',
        })

    items.sort(key=lambda x: (x.get('comment_at') or x.get('updated_at') or ''), reverse=True)
    avg_rating = round(rating_sum / rating_count, 2) if rating_count else None
    total_reactions = sum(emoji_counts.values())
    return {
        'total_respondents': len(items),
        'total_reactions': total_reactions,
        'emoji_counts': emoji_counts,
        'rating_count': rating_count,
        'rating_sum': rating_sum,
        'rating_avg': avg_rating,
        'rating_dist': rating_dist,
        'comment_count': comment_count,
        'responses': items,
    }


def get_release_feedback_stats(proposal_id: int) -> dict[str, Any]:
    from app.telegram.release_updates import (
        AUDIENCE_META,
        ROLE_AUDIENCES,
        ReleaseUpdateProposal,
        _delivery_rows_for_proposal,
        format_tomsk,
        get_audience_counts,
        get_effective_sent_audiences,
        normalize_audience_key,
    )

    proposal = db.session.get(ReleaseUpdateProposal, int(proposal_id))
    _, bucket = _load_bucket(proposal_id, for_update=False)
    stats = _compute_stats_from_bucket(bucket)
    delivery_map = _delivery_counts_by_proposal()
    deliv = delivery_map.get(int(proposal_id), {'total': 0, 'sent': 0, 'pending': 0, 'failed': 0})

    sent_audiences: list[str] = []
    delivered_by_audience: dict[str, int] = {}
    if proposal:
        p_rows = _delivery_rows_for_proposal(proposal.id)
        sent_audiences = get_effective_sent_audiences(proposal, p_rows)
        for r in p_rows:
            dk = str(r.dedupe_key or '')
            if ':copy_' in dk or dk.startswith('release_update_test:'):
                continue
            meta = (r.payload or {}).get('meta') or {}
            ak = normalize_audience_key(meta.get('release_audience') or meta.get('release_variant'))
            if ak:
                delivered_by_audience[ak] = delivered_by_audience.get(ak, 0) + 1

    return {
        'proposal': {
            'id': proposal.id if proposal else int(proposal_id),
            'version': proposal.version if proposal else (bucket.get('version') or ''),
            'git_sha': ((proposal.git_sha or '')[:8]) if proposal else '',
            'title': (proposal.title or f'Обновление {proposal.version}') if proposal else f'Релиз #{proposal_id}',
            'status': str(proposal.status or 'draft').lower() if proposal else 'unknown',
            'audience': str(proposal.audience or 'both').lower() if proposal else 'both',
            'sent_audiences': sent_audiences,
            'delivered_by_audience': delivered_by_audience,
            'silent': bool(proposal.silent) if proposal else False,
            'sent_count': int(proposal.sent_count or 0) if proposal else 0,
            'sent_label': format_tomsk(proposal.sent_at) if proposal and proposal.sent_at else '',
            'created_label': format_tomsk(proposal.created_at) if proposal and proposal.created_at else '',
            'text_students': (proposal.text_students or '') if proposal else '',
            'text_teachers': (proposal.text_teachers or '') if proposal else '',
            'text_parents': (getattr(proposal, 'text_parents', '') or '') if proposal else '',
            'text_admins': (getattr(proposal, 'text_admins', '') or '') if proposal else '',
        },
        'audience_counts': get_audience_counts(),
        'audience_meta': [
            {'key': k, 'label': AUDIENCE_META[k]['label'], 'field': AUDIENCE_META[k]['field']}
            for k in ROLE_AUDIENCES
        ],
        'deliveries': deliv,
        **stats,
    }


def get_all_releases_feedback_summary() -> dict[str, Any]:
    from app.telegram.release_updates import (
        AUDIENCE_META,
        ReleaseUpdateProposal,
        format_tomsk,
        get_effective_sent_audiences,
    )

    proposals = ReleaseUpdateProposal.query.order_by(ReleaseUpdateProposal.id.desc()).all()
    if not proposals:
        return {
            'totals': {
                'releases': 0,
                'sent_releases': 0,
                'total_reactions': 0,
                'total_ratings': 0,
                'total_comments': 0,
                'avg_rating': None,
            },
            'items': [],
        }

    keys = [_setting_key(p.id) for p in proposals]
    buckets: dict[int, dict[str, Any]] = {}
    for srow in SystemSetting.query.filter(SystemSetting.setting_key.in_(keys)).all():
        try:
            pid = int(srow.setting_key.removeprefix(_KEY_PREFIX))
            parsed = json.loads(srow.setting_value or '{}')
            if isinstance(parsed, dict):
                buckets[pid] = parsed
        except Exception:
            continue

    delivery_map = _delivery_counts_by_proposal()
    items = []
    sum_all_ratings = 0
    cnt_all_ratings = 0
    cnt_all_reactions = 0
    cnt_all_comments = 0
    sent_releases = 0

    for p in proposals:
        st = _compute_stats_from_bucket(buckets.get(p.id, {'responses': {}}))
        deliv = delivery_map.get(p.id, {'total': 0, 'sent': 0, 'pending': 0, 'failed': 0})
        if p.status == 'sent':
            sent_releases += 1
        sum_all_ratings += st['rating_sum']
        cnt_all_ratings += st['rating_count']
        cnt_all_reactions += st['total_reactions']
        cnt_all_comments += st['comment_count']

        sent_auds = get_effective_sent_audiences(p)
        sent_aud_labels = [AUDIENCE_META[k]['label'] for k in sent_auds if k in AUDIENCE_META]
        items.append({
            'id': p.id,
            'version': p.version,
            'git_sha': (p.git_sha or '')[:8],
            'title': p.title or f'Обновление {p.version}',
            'status': str(p.status or 'draft').lower(),
            'audience': str(p.audience or 'both').lower(),
            'sent_audiences': sent_auds,
            'sent_audience_labels': sent_aud_labels,
            'silent': bool(p.silent),
            'sent_count': int(p.sent_count or 0),
            'delivered_sent': deliv['sent'],
            'delivered_total': deliv['total'],
            'sent_label': format_tomsk(p.sent_at) if p.sent_at else '',
            'created_label': format_tomsk(p.created_at) if p.created_at else '',
            'text_students': p.text_students or '',
            'text_teachers': p.text_teachers or '',
            'text_parents': getattr(p, 'text_parents', '') or '',
            'text_admins': getattr(p, 'text_admins', '') or '',
            'emoji_counts': st['emoji_counts'],
            'total_reactions': st['total_reactions'],
            'rating_count': st['rating_count'],
            'rating_avg': st['rating_avg'],
            'rating_dist': st['rating_dist'],
            'comment_count': st['comment_count'],
            'total_respondents': st['total_respondents'],
        })

    return {
        'totals': {
            'releases': len(proposals),
            'sent_releases': sent_releases,
            'total_reactions': cnt_all_reactions,
            'total_ratings': cnt_all_ratings,
            'total_comments': cnt_all_comments,
            'avg_rating': round(sum_all_ratings / cnt_all_ratings, 2) if cnt_all_ratings else None,
        },
        'items': items,
    }


def notify_creator_new_feedback_comment(proposal_id: int, version: str, entry: dict[str, Any]) -> None:
    """Send a short non-intrusive ping to creator when a student/teacher leaves a text review."""
    try:
        from app.telegram.release_updates import get_creator_user
        creator = get_creator_user()
        if not creator:
            return
        if entry.get('user_id') and int(entry['user_id']) == int(creator.id):
            return
        prof = UserProfile.query.filter_by(user_id=creator.id).first()
        if not prof or not prof.telegram_chat_id:
            return

        role_ru = {'student': 'Ученик', 'teacher': 'Преподаватель', 'tutor': 'Преподаватель', 'parent': 'Родитель'}.get(
            str(entry.get('role') or '').lower(), 'Пользователь'
        )
        em = REACTION_EMOJI_MAP.get(entry.get('emoji'), '')
        rt = f"{entry['rating']}/5" if entry.get('rating') else ''
        marks = ' '.join(x for x in (em, rt) if x)
        uname = f" (@{html.escape(entry['username'])})" if entry.get('username') else ''
        text = (
            f'💬 <b>Новый отзыв на обновление v{html.escape(str(version or ""))}</b>\n'
            f'{html.escape(role_ru)}: <b>{html.escape(str(entry.get("full_name") or ""))}</b>{uname}'
            + (f' · {marks}' if marks else '')
            + f'\n\n<i>«{html.escape(str(entry.get("comment") or ""))}»</i>'
        )
        from app.telegram.notifications import send_telegram_message
        send_telegram_message(
            int(prof.telegram_chat_id),
            text,
            reply_markup={'inline_keyboard': [[{'text': '📊 Открыть статистику', 'callback_data': f'relstats:view:{int(proposal_id)}:0'}]]},
            disable_notification=True,
        )
    except Exception:
        logger.debug('Could not ping creator about release feedback comment', exc_info=True)
