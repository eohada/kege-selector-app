"""Release Notes Inbox ("Предложка обновлений") domain model & dispatch service."""
from __future__ import annotations

import html
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from app.models import User, UserProfile, db
from app.utils.timezone import utc_now

logger = logging.getLogger(__name__)

VERSION_FILE = Path(__file__).resolve().parents[2] / 'VERSION'
TOMSK_TZ = ZoneInfo('Asia/Tomsk')
RECIPIENTS_PAGE_SIZE = 8


class ReleaseUpdateProposal(db.Model):
    __tablename__ = 'release_update_proposals'

    id = db.Column(db.Integer, primary_key=True)
    version = db.Column(db.String(32), nullable=False, index=True)
    git_sha = db.Column(db.String(64), nullable=False, default='')
    title = db.Column(db.String(200), nullable=False, default='')
    text_students = db.Column(db.Text, nullable=False, default='')
    text_teachers = db.Column(db.Text, nullable=False, default='')
    status = db.Column(db.String(24), nullable=False, default='draft', index=True)
    send_mode = db.Column(db.String(16), nullable=False, default='all')
    silent = db.Column(db.Boolean, nullable=False, default=False)
    target_user_ids = db.Column(db.JSON, nullable=True)
    scheduled_for = db.Column(db.DateTime(timezone=True), nullable=True, index=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    sent_at = db.Column(db.DateTime(timezone=True), nullable=True)
    sent_count = db.Column(db.Integer, nullable=False, default=0)
    creator_message_id = db.Column(db.BigInteger, nullable=True)


def read_version(path: Path | None = None) -> str:
    p = path or VERSION_FILE
    if not p.exists():
        return '3.0.2'
    return p.read_text(encoding='utf-8').strip() or '3.0.2'


def bump_version(kind: str, path: Path | None = None) -> str:
    current = read_version(path)
    parts = current.split('.')
    if len(parts) != 3 or not all(x.isdigit() for x in parts):
        raise ValueError(f'Invalid semantic version: {current!r}')
    major, minor, patch = (int(parts[0]), int(parts[1]), int(parts[2]))
    if kind == 'patch':
        patch += 1
    elif kind == 'minor':
        minor += 1
        patch = 0
    else:
        raise ValueError(f'Unsupported bump kind: {kind!r}')
    new_ver = f'{major}.{minor}.{patch}'
    target = path or VERSION_FILE
    target.write_text(new_ver + '\n', encoding='utf-8')
    return new_ver


def is_creator_user(user: User | None) -> bool:
    if not user:
        return False
    return str(getattr(user, 'role', '')).lower() == 'creator'


def get_creator_user() -> User | None:
    user = User.query.filter_by(role='creator', is_active=True).order_by(User.id.asc()).first()
    if user:
        return user
    return db.session.get(User, 3)


def format_tomsk(dt: datetime | None) -> str:
    if not dt:
        return '—'
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(TOMSK_TZ).strftime('%d.%m %H:%M')


def parse_tomsk_schedule_input(raw_text: str, now_utc: datetime | None = None) -> datetime:
    """Parse 'ДД.ММ ЧЧ:ММ' or 'ЧЧ:ММ' in Asia/Tomsk and return timezone-aware UTC datetime."""
    text = (raw_text or '').strip()
    now_local = (now_utc or utc_now()).astimezone(TOMSK_TZ)

    m_full = re.fullmatch(r'(\d{1,2})\.(\d{1,2})\s+(\d{1,2}):(\d{2})', text)
    if m_full:
        day, month, hour, minute = map(int, m_full.groups())
        dt_local = datetime(now_local.year, month, day, hour, minute, tzinfo=TOMSK_TZ)
        if dt_local <= now_local:
            dt_local = datetime(now_local.year + 1, month, day, hour, minute, tzinfo=TOMSK_TZ)
        return dt_local.astimezone(timezone.utc)

    m_time = re.fullmatch(r'(\d{1,2}):(\d{2})', text)
    if m_time:
        hour, minute = map(int, m_time.groups())
        dt_local = now_local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if dt_local <= now_local:
            dt_local += timedelta(days=1)
        return dt_local.astimezone(timezone.utc)

    raise ValueError('Используйте формат ДД.ММ ЧЧ:ММ или ЧЧ:ММ (время по Томску).')


def quick_schedule_time(slot: str, now_utc: datetime | None = None) -> datetime:
    now = now_utc or utc_now()
    now_local = now.astimezone(TOMSK_TZ)
    if slot == '1h':
        return (now + timedelta(hours=1)).replace(second=0, microsecond=0)
    if slot == 'today_18':
        dt = now_local.replace(hour=18, minute=0, second=0, microsecond=0)
        return (dt if dt > now_local else dt + timedelta(days=1)).astimezone(timezone.utc)
    if slot == 'today_20':
        dt = now_local.replace(hour=20, minute=0, second=0, microsecond=0)
        return (dt if dt > now_local else dt + timedelta(days=1)).astimezone(timezone.utc)
    if slot == 'tomorrow_12':
        dt = (now_local + timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
        return dt.astimezone(timezone.utc)
    raise ValueError(f'Unknown schedule slot: {slot}')


def build_message_for_user(proposal: ReleaseUpdateProposal, user: User) -> str:
    role = str(getattr(user, 'role', 'student')).lower()
    is_student = role == 'student'
    body = proposal.text_students if is_student else proposal.text_teachers
    header = f'<b>Обновление BooStudy v{html.escape(proposal.version)}</b>'
    if proposal.title:
        header += f'\n<b>{html.escape(proposal.title)}</b>'
    return f'{header}\n\n{html.escape((body or "").strip())}'


def get_linked_recipients() -> list[tuple[User, UserProfile]]:
    rows = (
        db.session.query(User, UserProfile)
        .join(UserProfile, UserProfile.user_id == User.id)
        .filter(
            User.is_active.is_(True),
            UserProfile.telegram_chat_id.isnot(None),
        )
        .order_by(User.role.asc(), User.id.asc())
        .all()
    )
    return list(rows)


def resolve_recipients(
    proposal: ReleaseUpdateProposal,
    *,
    send_mode: str | None = None,
    target_user_ids: list[int] | None = None,
) -> list[User]:
    mode = send_mode or proposal.send_mode or 'all'
    linked = get_linked_recipients()
    by_id = {u.id: u for u, _p in linked}

    if mode == 'selected':
        raw_ids = target_user_ids if target_user_ids is not None else (proposal.target_user_ids or [])
        picked = {int(uid) for uid in raw_ids if str(uid).isdigit()}
        result = [by_id[uid] for uid in sorted(picked) if uid in by_id]
    else:
        result = [u for u, _p in linked]

    # Always guarantee creator receives a copy of the sent update!
    creator = get_creator_user()
    if creator:
        c_prof = UserProfile.query.filter_by(user_id=creator.id).first()
        if c_prof and c_prof.telegram_chat_id and all(u.id != creator.id for u in result):
            result.append(creator)
    return result


def render_proposal_card(proposal: ReleaseUpdateProposal) -> tuple[str, dict]:
    short_sha = (proposal.git_sha or '')[:8]
    sha_part = f' · <code>{html.escape(short_sha)}</code>' if short_sha else ''
    title_line = f'\n<b>{html.escape(proposal.title)}</b>' if proposal.title else ''

    status = proposal.status
    if status == 'sent':
        mode_label = 'тихая' if proposal.silent else 'обычная'
        text = (
            f'<b>Отправлено (v{html.escape(proposal.version)})</b>{sha_part}{title_line}\n'
            f'Получателей: <b>{proposal.sent_count}</b> · Режим: <b>{mode_label}</b>\n'
            f'Время: {format_tomsk(proposal.sent_at)} (Томск)'
        )
        return text, {'inline_keyboard': [[{'text': 'Все обновления', 'callback_data': 'v3:ru:list'}]]}

    if status == 'cancelled':
        text = (
            f'<b>Отклонено (v{html.escape(proposal.version)})</b>{sha_part}{title_line}\n'
            'Черновик отменён и не был отправлен.'
        )
        return text, {'inline_keyboard': [[{'text': 'Все обновления', 'callback_data': 'v3:ru:list'}]]}

    if status == 'scheduled':
        mode_label = 'тихая' if proposal.silent else 'обычная'
        text = (
            f'<b>Запланировано обновление v{html.escape(proposal.version)}</b>{sha_part}{title_line}\n'
            f'Отправка: <b>{format_tomsk(proposal.scheduled_for)} (Томск)</b> · Режим: <b>{mode_label}</b>\n\n'
            f'<b>Для учеников:</b>\n{html.escape(proposal.text_students)}\n\n'
            f'<b>Для преподавателей:</b>\n{html.escape(proposal.text_teachers)}'
        )
        markup = {
            'inline_keyboard': [
                [{'text': 'Отменить расписание', 'callback_data': f'v3:ru:unsched:{proposal.id}'}],
                [{'text': 'Отправить сейчас', 'callback_data': f'v3:ru:all:{proposal.id}:0'}],
                [{'text': 'Все обновления', 'callback_data': 'v3:ru:list'}],
            ]
        }
        return text, markup

    text = (
        f'<b>Предложка обновления v{html.escape(proposal.version)}</b>{sha_part}{title_line}\n\n'
        f'<b>Для учеников:</b>\n{html.escape(proposal.text_students)}\n\n'
        f'<b>Для преподавателей:</b>\n{html.escape(proposal.text_teachers)}'
    )
    markup = {
        'inline_keyboard': [
            [
                {'text': 'Отправить всем', 'callback_data': f'v3:ru:all:{proposal.id}:0'},
                {'text': 'Тихая рассылка', 'callback_data': f'v3:ru:all:{proposal.id}:1'},
            ],
            [
                {'text': 'Выбрать получателей', 'callback_data': f'v3:ru:pick:{proposal.id}:0'},
                {'text': 'Запланировать время', 'callback_data': f'v3:ru:sched:{proposal.id}'},
            ],
            [
                {'text': 'Отклонить', 'callback_data': f'v3:ru:cancel:{proposal.id}'},
                {'text': 'Список', 'callback_data': 'v3:ru:list'},
            ],
        ]
    }
    return text, markup


def create_proposal(
    *,
    version: str,
    title: str,
    text_students: str,
    text_teachers: str,
    git_sha: str = '',
    send_card: bool = True,
) -> ReleaseUpdateProposal:
    proposal = ReleaseUpdateProposal(
        version=version.strip(),
        git_sha=(git_sha or '').strip()[:64],
        title=(title or '').strip()[:200],
        text_students=(text_students or '').strip(),
        text_teachers=(text_teachers or '').strip(),
        status='draft',
        send_mode='all',
        silent=False,
    )
    db.session.add(proposal)
    db.session.commit()

    if send_card:
        creator = get_creator_user()
        if creator:
            prof = UserProfile.query.filter_by(user_id=creator.id).first()
            if prof and prof.telegram_chat_id:
                from app.telegram.notifications import send_telegram_message
                card_text, card_markup = render_proposal_card(proposal)
                resp = send_telegram_message(
                    int(prof.telegram_chat_id),
                    card_text,
                    reply_markup=card_markup,
                )
                msg_id = ((resp or {}).get('result') or {}).get('message_id')
                if msg_id:
                    proposal.creator_message_id = int(msg_id)
                    db.session.commit()
    return proposal


def dispatch_proposal(
    proposal_id: int,
    *,
    send_mode: str | None = None,
    silent: bool | None = None,
    target_user_ids: list[int] | None = None,
) -> dict:
    from app.telegram.delivery import enqueue_delivery

    proposal = db.session.get(ReleaseUpdateProposal, int(proposal_id))
    if not proposal:
        return {'ok': False, 'error': 'not_found', 'sent_count': 0}
    if proposal.status in {'sent', 'cancelled', 'sending'}:
        return {'ok': False, 'error': f'already_{proposal.status}', 'sent_count': proposal.sent_count}

    effective_mode = send_mode or proposal.send_mode or 'all'
    effective_silent = bool(proposal.silent if silent is None else silent)
    if target_user_ids is not None:
        proposal.target_user_ids = [int(x) for x in target_user_ids]
    proposal.send_mode = effective_mode
    proposal.silent = effective_silent
    proposal.status = 'sending'
    db.session.commit()

    recipients = resolve_recipients(
        proposal,
        send_mode=effective_mode,
        target_user_ids=proposal.target_user_ids,
    )
    enqueued = 0
    for user in recipients:
        msg_text = build_message_for_user(proposal, user)
        dedupe_key = f'release_update:{proposal.id}:{user.id}'
        enqueue_delivery(
            user.id,
            msg_text,
            kind='release_update',
            priority='normal',
            dedupe_key=dedupe_key,
            disable_notification=effective_silent,
            meta={
                'release_update_id': proposal.id,
                'release_version': proposal.version,
                'recipient_role': str(getattr(user, 'role', 'student')).lower(),
            },
        )
        enqueued += 1

    proposal.status = 'sent'
    proposal.sent_at = utc_now()
    proposal.sent_count = enqueued
    db.session.commit()

    # Best-effort update of creator's original card
    if proposal.creator_message_id:
        try:
            creator = get_creator_user()
            prof = UserProfile.query.filter_by(user_id=creator.id).first() if creator else None
            if prof and prof.telegram_chat_id:
                from app.telegram.notifications import _tg_post
                card_text, card_markup = render_proposal_card(proposal)
                _tg_post('editMessageText', {
                    'chat_id': int(prof.telegram_chat_id),
                    'message_id': int(proposal.creator_message_id),
                    'text': card_text,
                    'parse_mode': 'HTML',
                    'reply_markup': card_markup,
                    'disable_web_page_preview': True,
                })
        except Exception:
            logger.warning('Could not edit creator card for release proposal %s', proposal.id, exc_info=True)

    return {'ok': True, 'sent_count': enqueued, 'silent': effective_silent, 'send_mode': effective_mode}


def process_scheduled_release_updates(now: datetime | None = None) -> int:
    """Pick due scheduled proposals safely using SKIP LOCKED and dispatch them."""
    cutoff = now or utc_now()
    is_sqlite = db.engine.dialect.name == 'sqlite'
    try:
        q = (
            ReleaseUpdateProposal.query
            .filter(
                ReleaseUpdateProposal.status == 'scheduled',
                ReleaseUpdateProposal.scheduled_for.isnot(None),
                ReleaseUpdateProposal.scheduled_for <= cutoff,
            )
            .order_by(ReleaseUpdateProposal.scheduled_for.asc())
        )
        if not is_sqlite:
            q = q.with_for_update(skip_locked=True)
        due_ids = [row.id for row in q.all()]
        db.session.rollback()
        count = 0
        for pid in due_ids:
            try:
                res = dispatch_proposal(pid)
                if res.get('ok'):
                    count += 1
            except Exception:
                db.session.rollback()
                logger.exception('Failed to dispatch scheduled release update %s', pid)
        return count
    finally:
        try:
            if db.session.is_active:
                db.session.rollback()
            db.session.remove()
        except Exception:
            pass
