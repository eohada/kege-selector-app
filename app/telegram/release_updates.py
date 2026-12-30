"""Release Notes Inbox ("Предложка обновлений") domain model & dispatch service."""
from __future__ import annotations

import html
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from app.models import TelegramDelivery, User, UserProfile, db
from app.utils.timezone import utc_now

logger = logging.getLogger(__name__)

VERSION_FILE = Path(__file__).resolve().parents[2] / 'VERSION'
TOMSK_TZ = ZoneInfo('Asia/Tomsk')
RECIPIENTS_PAGE_SIZE = 8
AUDIENCES = ('students', 'teachers', 'both', 'selected')
ROLE_AUDIENCES = ('students', 'tutors', 'parents', 'admins')
AUDIENCE_META = {
    'students': {
        'label': 'Ученики',
        'short_label': 'Ученики',
        'field': 'text_students',
        'roles': ('student',),
    },
    'tutors': {
        'label': 'Преподаватели',
        'short_label': 'Преподаватели',
        'field': 'text_teachers',
        'roles': ('tutor', 'teacher'),
    },
    'parents': {
        'label': 'Родители',
        'short_label': 'Родители',
        'field': 'text_parents',
        'roles': ('parent',),
    },
    'admins': {
        'label': 'Администраторы',
        'short_label': 'Администраторы',
        'field': 'text_admins',
        'roles': ('chief_admin', 'admin'),
    },
}
_AUDIENCE_ALIASES = {
    'student': 'students',
    'students': 'students',
    'tutor': 'tutors',
    'tutors': 'tutors',
    'teacher': 'tutors',
    'teachers': 'tutors',
    'parent': 'parents',
    'parents': 'parents',
    'admin': 'admins',
    'admins': 'admins',
    'chief_admin': 'admins',
}
VARIANTS = ('auto', 'students', 'teachers', 'parents', 'admins')
_ALLOWED_TG_TAGS = frozenset({'b', 'strong', 'i', 'em', 'u', 's', 'code', 'pre', 'a', 'blockquote'})
_TG_TAG_RE = re.compile(r'<(/?)([a-zA-Z][a-zA-Z0-9]*)(\s[^<>]*)?>')
_HREF_ATTR_RE = re.compile(r'href\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s>]+))', re.IGNORECASE)
RELEASE_FEEDBACK_CTA = (
    'Оцените, насколько удобно и важно это обновление, '
    'где 1 - бесполезно, стало только хуже, 5 - удобно, теперь учиться приятнее'
)


class ReleaseUpdateProposal(db.Model):
    __tablename__ = 'release_update_proposals'

    id = db.Column(db.Integer, primary_key=True)
    version = db.Column(db.String(32), nullable=False, index=True)
    git_sha = db.Column(db.String(64), nullable=False, default='')
    title = db.Column(db.String(200), nullable=False, default='')
    text_students = db.Column(db.Text, nullable=False, default='')
    text_teachers = db.Column(db.Text, nullable=False, default='')
    text_parents = db.Column(db.Text, nullable=False, default='')
    text_admins = db.Column(db.Text, nullable=False, default='')
    sent_audiences = db.Column(db.JSON, nullable=True)
    status = db.Column(db.String(24), nullable=False, default='draft', index=True)
    send_mode = db.Column(db.String(16), nullable=False, default='all')
    audience = db.Column(db.String(16), nullable=False, default='both')
    variant = db.Column(db.String(16), nullable=False, default='auto')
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
    """Parse 'YYYY-MM-DD HH:MM', 'YYYY-MM-DDTHH:MM', 'ДД.ММ ЧЧ:ММ' or 'ЧЧ:ММ' in Asia/Tomsk -> UTC."""
    text = (raw_text or '').strip()
    now_local = (now_utc or utc_now()).astimezone(TOMSK_TZ)

    m_iso = re.fullmatch(r'(\d{4})-(\d{2})-(\d{2})[T\s](\d{1,2}):(\d{2})', text)
    if m_iso:
        year, month, day, hour, minute = map(int, m_iso.groups())
        dt_local = datetime(year, month, day, hour, minute, tzinfo=TOMSK_TZ)
        return dt_local.astimezone(timezone.utc)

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

    raise ValueError('Используйте формат ДД.ММ ЧЧ:ММ, YYYY-MM-DD HH:MM или ЧЧ:ММ (время по Томску).')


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


def sanitize_telegram_html(raw: str) -> str:
    """Escape untrusted HTML while preserving safe Telegram Bot API formatting tags."""
    src = str(raw or '')
    if not src:
        return ''
    out: list[str] = []
    pos = 0
    open_stack: list[str] = []
    for m in _TG_TAG_RE.finditer(src):
        if m.start() > pos:
            out.append(html.escape(src[pos:m.start()], quote=False))
        is_close = bool(m.group(1))
        tag = m.group(2).lower()
        attrs = m.group(3) or ''
        if tag in _ALLOWED_TG_TAGS:
            if is_close:
                if tag in open_stack:
                    while open_stack:
                        top = open_stack.pop()
                        out.append(f'</{top}>')
                        if top == tag:
                            break
                else:
                    out.append(html.escape(m.group(0), quote=False))
            elif tag == 'a':
                hm = _HREF_ATTR_RE.search(attrs)
                href = (hm.group(1) or hm.group(2) or hm.group(3) or '').strip() if hm else ''
                if re.match(r'^https?://', href, re.IGNORECASE):
                    safe_href = html.escape(href, quote=True)
                    out.append(f'<a href="{safe_href}">')
                    open_stack.append('a')
                else:
                    out.append(html.escape(m.group(0), quote=False))
            else:
                out.append(f'<{tag}>')
                open_stack.append(tag)
        else:
            out.append(html.escape(m.group(0), quote=False))
        pos = m.end()
    if pos < len(src):
        out.append(html.escape(src[pos:], quote=False))
    while open_stack:
        out.append(f'</{open_stack.pop()}>')
    return ''.join(out)


def normalize_audience_key(raw: str | None) -> str | None:
    if not raw:
        return None
    return _AUDIENCE_ALIASES.get(str(raw).strip().lower())


def get_audience_text(proposal: ReleaseUpdateProposal, audience_key: str) -> str:
    norm = normalize_audience_key(audience_key) or audience_key
    meta = AUDIENCE_META.get(norm)
    if not meta:
        return ''
    return str(getattr(proposal, meta['field'], '') or '').strip()


def set_audience_text(proposal: ReleaseUpdateProposal, audience_key: str, value: str) -> None:
    norm = normalize_audience_key(audience_key)
    meta = AUDIENCE_META.get(norm or '')
    if meta:
        setattr(proposal, meta['field'], str(value or '').strip())


def build_message_for_audience(
    proposal: ReleaseUpdateProposal,
    audience_key: str,
    *,
    copy_label: str | None = None,
) -> str:
    norm = normalize_audience_key(audience_key) or 'students'
    body = get_audience_text(proposal, norm)
    parts = []
    if copy_label:
        parts.append(f'<i>{html.escape(copy_label)}</i>')
    header = f'<b>Обновление BooStudy v{html.escape(proposal.version)}</b>'
    if proposal.title:
        header += f'\n<b>{html.escape(proposal.title)}</b>'
    parts.append(header)
    return '\n'.join(parts) + f'\n\n{sanitize_telegram_html(body)}'


def build_message_for_user(
    proposal: ReleaseUpdateProposal,
    user: User,
    *,
    variant: str = 'auto',
    copy_label: str | None = None,
) -> tuple[str, str]:
    """Return (html_text, effective_variant)."""
    role = str(getattr(user, 'role', 'student')).lower()
    if variant in {'students', 'teachers', 'tutors', 'parents', 'admins'}:
        eff = variant
    else:
        if role == 'student':
            eff = 'students'
        elif role == 'parent' and get_audience_text(proposal, 'parents'):
            eff = 'parents'
        elif role in {'chief_admin', 'admin'} and get_audience_text(proposal, 'admins'):
            eff = 'admins'
        else:
            eff = 'teachers'
    if eff == 'teachers':
        body = (proposal.text_teachers or '').strip()
    else:
        body = get_audience_text(proposal, eff)
    parts = []
    if copy_label:
        parts.append(f'<i>{html.escape(copy_label)}</i>')
    header = f'<b>Обновление BooStudy v{html.escape(proposal.version)}</b>'
    if proposal.title:
        header += f'\n<b>{html.escape(proposal.title)}</b>'
    parts.append(header)
    return '\n'.join(parts) + f'\n\n{sanitize_telegram_html(body)}', eff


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


def get_audience_recipients(audience_key: str) -> list[tuple[User, UserProfile]]:
    """Return eligible active Telegram-linked recipients strictly for one role audience."""
    norm = normalize_audience_key(audience_key)
    meta = AUDIENCE_META.get(norm or '')
    if not meta:
        return []
    allowed_roles = set(meta['roles'])
    rows = (
        db.session.query(User, UserProfile)
        .join(UserProfile, UserProfile.user_id == User.id)
        .filter(
            User.is_active.is_(True),
            User.role.in_(tuple(allowed_roles)),
            UserProfile.telegram_chat_id.isnot(None),
            UserProfile.telegram_blocked_at.is_(None),
            db.or_(
                UserProfile.telegram_notifications_enabled.is_(True),
                UserProfile.telegram_notifications_enabled.is_(None),
            ),
        )
        .order_by(User.id.asc())
        .all()
    )
    return list(rows)


def get_audience_counts() -> dict[str, int]:
    return {aud: len(get_audience_recipients(aud)) for aud in ROLE_AUDIENCES}


def get_effective_sent_audiences(
    proposal: ReleaseUpdateProposal,
    rows: list[TelegramDelivery] | None = None,
) -> list[str]:
    """Return canonical list of audiences already sent for this proposal (backward compatible)."""
    stored = getattr(proposal, 'sent_audiences', None)
    found: set[str] = set()
    if isinstance(stored, list):
        for item in stored:
            norm = normalize_audience_key(item)
            if norm:
                found.add(norm)
    if rows is None and proposal.status == 'sent' and not found:
        rows = _delivery_rows_for_proposal(proposal.id)
    if rows:
        for r in rows:
            dk = str(r.dedupe_key or '')
            if ':copy_' in dk or dk.startswith('release_update_test:'):
                continue
            meta = (r.payload or {}).get('meta') or {}
            aud = normalize_audience_key(meta.get('release_audience') or meta.get('release_variant'))
            if aud:
                found.add(aud)
    if proposal.status == 'sent' and not found:
        legacy_aud = str(getattr(proposal, 'audience', '') or '').lower()
        if legacy_aud == 'students':
            found.add('students')
        elif legacy_aud in {'teachers', 'tutors'}:
            found.add('tutors')
        elif legacy_aud == 'both':
            found.update({'students', 'tutors'})
        else:
            for part in legacy_aud.split(','):
                norm = normalize_audience_key(part)
                if norm:
                    found.add(norm)
    return [a for a in ROLE_AUDIENCES if a in found]


def build_delivery_plan(
    proposal: ReleaseUpdateProposal,
    *,
    audience: str | None = None,
    target_user_ids: list[int] | None = None,
    variant: str | None = None,
) -> list[dict]:
    """Build exact delivery items: [{user, variant, copy_label, dedupe_suffix}]."""
    eff_audience = audience or getattr(proposal, 'audience', None) or (
        'selected' if proposal.send_mode == 'selected' else 'both'
    )
    eff_variant = variant or getattr(proposal, 'variant', None) or 'auto'
    linked = get_linked_recipients()
    by_id = {u.id: u for u, _p in linked}

    plan: list[dict] = []
    seen_ids: set[tuple[int, str]] = set()

    def _add(u: User, var: str, copy_label: str | None = None, suffix: str = ''):
        key = (u.id, var)
        if key in seen_ids:
            return
        seen_ids.add(key)
        plan.append({'user': u, 'variant': var, 'copy_label': copy_label, 'suffix': suffix})

    if eff_audience == 'students':
        for u, _p in linked:
            if str(u.role).lower() == 'student':
                _add(u, 'students')
    elif eff_audience == 'teachers':
        for u, _p in linked:
            if str(u.role).lower() != 'student':
                _add(u, 'teachers')
    elif eff_audience == 'selected':
        raw_ids = target_user_ids if target_user_ids is not None else (proposal.target_user_ids or [])
        picked = {int(uid) for uid in raw_ids if str(uid).isdigit()}
        for uid in sorted(picked):
            u = by_id.get(uid)
            if not u:
                continue
            var = eff_variant if eff_variant in {'students', 'teachers'} else (
                'students' if str(u.role).lower() == 'student' else 'teachers'
            )
            _add(u, var)
    else:  # 'both'
        for u, _p in linked:
            var = 'students' if str(u.role).lower() == 'student' else 'teachers'
            _add(u, var)

    # Always guarantee creator receives a copy matching what was sent
    creator = get_creator_user()
    if creator:
        c_prof = UserProfile.query.filter_by(user_id=creator.id).first()
        if c_prof and c_prof.telegram_chat_id:
            if eff_audience == 'students':
                _add(creator, 'students', copy_label='Копия рассылки · ученикам', suffix=':copy_students')
            elif eff_audience == 'teachers':
                _add(creator, 'teachers')
            elif eff_audience == 'selected':
                if not any(item['user'].id == creator.id for item in plan):
                    c_var = eff_variant if eff_variant in {'students', 'teachers'} else 'teachers'
                    label = 'Копия рассылки · ученикам' if c_var == 'students' else 'Копия рассылки · выборочно'
                    _add(creator, c_var, copy_label=label, suffix=f':copy_{c_var}')
            else:  # 'both': ensure creator sees teachers version + copy of students version
                _add(creator, 'teachers')
                _add(creator, 'students', copy_label='Копия рассылки · ученикам', suffix=':copy_students')

    return plan


def resolve_recipients(
    proposal: ReleaseUpdateProposal,
    *,
    send_mode: str | None = None,
    audience: str | None = None,
    target_user_ids: list[int] | None = None,
) -> list[User]:
    eff_audience = audience or ('selected' if send_mode == 'selected' else None)
    plan = build_delivery_plan(proposal, audience=eff_audience, target_user_ids=target_user_ids)
    seen = set()
    out = []
    for item in plan:
        u = item['user']
        if u.id not in seen:
            seen.add(u.id)
            out.append(u)
    return out


def command_center_releases_url() -> str:
    import os
    base = (os.getenv('COMMAND_CENTER_URL') or 'https://72-56-239-25.sslip.io').strip().rstrip('/')
    return f'{base}/?tab=releases'


def render_preview_messages(proposal: ReleaseUpdateProposal) -> tuple[str, str, dict]:
    """Return (students_preview_text, teachers_preview_text, compact_2btn_markup_dict)."""
    short_sha = (proposal.git_sha or '')[:8]
    sha_part = f' · <code>{html.escape(short_sha)}</code>' if short_sha else ''
    title_line = f'\n<b>{html.escape(proposal.title)}</b>' if proposal.title else ''

    students_msg = (
        f'<b>[Превью v{html.escape(proposal.version)} · Ученикам]</b>{sha_part}{title_line}\n\n'
        f'{html.escape((proposal.text_students or "").strip())}'
    )
    teachers_msg = (
        f'<b>[Превью v{html.escape(proposal.version)} · Преподавателям]</b>{sha_part}{title_line}\n\n'
        f'{html.escape((proposal.text_teachers or "").strip())}'
    )
    markup = {
        'inline_keyboard': [
            [
                {'text': 'Открыть в Command Center', 'url': command_center_releases_url()},
                {'text': 'Отклонить', 'callback_data': f'v3:ru:cancel:{proposal.id}'},
            ]
        ]
    }
    return students_msg, teachers_msg, markup


def render_proposal_card(proposal: ReleaseUpdateProposal) -> tuple[str, dict]:
    short_sha = (proposal.git_sha or '')[:8]
    sha_part = f' · <code>{html.escape(short_sha)}</code>' if short_sha else ''
    title_line = f'\n<b>{html.escape(proposal.title)}</b>' if proposal.title else ''
    aud_labels = {
        'students': 'ученикам',
        'teachers': 'преподавателям',
        'both': 'обеим группам',
        'selected': 'выборочно',
    }
    aud_label = aud_labels.get(getattr(proposal, 'audience', 'both') or 'both', 'всем')

    status = proposal.status
    if status == 'sent':
        mode_label = 'тихая' if proposal.silent else 'обычная'
        text = (
            f'<b>Отправлено (v{html.escape(proposal.version)})</b>{sha_part}{title_line}\n'
            f'Аудитория: <b>{aud_label}</b> · Сообщений: <b>{proposal.sent_count}</b> · Режим: <b>{mode_label}</b>\n'
            f'Время: {format_tomsk(proposal.sent_at)} (Томск)'
        )
        return text, {
            'inline_keyboard': [
                [{'text': '📊 Статистика отзывов', 'callback_data': f'relstats:view:{proposal.id}:0'}],
                [{'text': 'Список (/updates)', 'callback_data': 'v3:ru:list'}],
            ]
        }

    if status == 'cancelled':
        text = (
            f'<b>Отклонено (v{html.escape(proposal.version)})</b>{sha_part}{title_line}\n'
            'Черновик отменён и не был отправлен.'
        )
        return text, {'inline_keyboard': [[{'text': 'Список (/updates)', 'callback_data': 'v3:ru:list'}]]}

    if status == 'scheduled':
        mode_label = 'тихая' if proposal.silent else 'обычная'
        text = (
            f'<b>Запланировано v{html.escape(proposal.version)}</b>{sha_part}{title_line}\n'
            f'Отправка: <b>{format_tomsk(proposal.scheduled_for)} (Томск)</b> · Аудитория: <b>{aud_label}</b> · Режим: <b>{mode_label}</b>'
        )
        markup = {
            'inline_keyboard': [
                [{'text': 'Отменить расписание', 'callback_data': f'v3:ru:unsched:{proposal.id}'}],
                [{'text': 'Отправить сейчас', 'callback_data': f'v3:ru:aud:{proposal.id}:{proposal.audience or "both"}'}],
                [{'text': 'Список (/updates)', 'callback_data': 'v3:ru:list'}],
            ]
        }
        return text, markup

    _s, teachers_msg, markup = render_preview_messages(proposal)
    return teachers_msg, markup


def validate_release_copy(text: str, *, field_name: str = 'text', version: str | None = None) -> list[str]:
    """Validate strict canonical release notes copy rules.

    Canonical format (mandatory when version is provided):
        Вышло обновление <version> на boostudy.ru

        - Первый пункт живым человеческим языком
        - Второй пункт без точки в конце

        Оцените, насколько удобно и важно это обновление, где 1 - бесполезно, стало только хуже, 5 - удобно, теперь учиться приятнее

    Forbidden:
    - bullet markers other than "- " (no "• ", "* ", "1 ", "1. ", prose lines)
    - em-dash ('—') and en-dash ('–')
    - trailing period ('.') at the end of a line or sentence
    Periods inside version numbers (3.8.0), domains (boostudy.ru) or decimals
    are allowed.
    """
    errors: list[str] = []
    lines = (text or '').splitlines()
    if version:
        expected_header = f'Вышло обновление {version.strip()} на boostudy.ru'
        first_idx = next((i for i, raw in enumerate(lines) if raw.strip()), None)
        if first_idx is None:
            errors.append(f'{field_name}: текст пуст, ожидается первая строка "{expected_header}"')
            return errors
        first_line = lines[first_idx].strip()
        if first_line != expected_header:
            errors.append(
                f'{field_name}: первая строка должна быть строго "{expected_header}", сейчас: "{first_line}"'
            )
        elif first_idx + 1 >= len(lines) or lines[first_idx + 1].strip() != '':
            errors.append(
                f'{field_name}: после первой строки "{expected_header}" должна идти пустая строка'
            )
        else:
            last_idx = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].strip()), None)
            if last_idx is None or last_idx <= first_idx + 1 or lines[last_idx].strip() != RELEASE_FEEDBACK_CTA:
                errors.append(
                    f'{field_name}: последняя строка должна быть строго "{RELEASE_FEEDBACK_CTA}"'
                )
                body_end = last_idx + 1 if (last_idx is not None and last_idx > first_idx + 1) else len(lines)
            else:
                if last_idx - 1 <= first_idx + 1 or lines[last_idx - 1].strip() != '':
                    errors.append(
                        f'{field_name}: перед финальной строкой оценки должна идти пустая строка'
                    )
                body_end = last_idx - 1 if (last_idx > first_idx + 1 and lines[last_idx - 1].strip() == '') else last_idx

            body_lines = [
                (i + 1, raw)
                for i, raw in enumerate(lines[first_idx + 2:body_end], start=first_idx + 2)
                if raw.strip()
            ]
            if not body_lines:
                errors.append(
                    f'{field_name}: после шапки "{expected_header}" должно быть от 2 до 6 пунктов в формате "- ..."'
                )
            else:
                if len(body_lines) < 2 or len(body_lines) > 6:
                    errors.append(
                        f'{field_name}: ожидается от 2 до 6 пунктов списка "- ...", сейчас: {len(body_lines)}'
                    )
                for line_no, raw in body_lines:
                    stripped = raw.strip()
                    if re.match(r'^\d+[.)]\s', stripped):
                        errors.append(
                            f'{field_name}: строка {line_no} использует запрещённую нумерацию (нужно "- "): {stripped}'
                        )
                    elif re.match(r'^(?:[•▪*+])\s', stripped):
                        errors.append(
                            f'{field_name}: строка {line_no} использует запрещённый маркер (нужно "- "): {stripped}'
                        )
                    elif not stripped.startswith('- ') or len(stripped[2:].strip()) == 0:
                        errors.append(
                            f'{field_name}: строка {line_no} должна начинаться строго с дефиса и пробела "- " '
                            f'(без "•", "▪", "*", "+", нумерации и подзаголовков): {stripped}'
                        )

    forbidden_dark_theme_re = re.compile(
        r'(?:т[её]мн[а-яё]*\s+тем[а-яё]*|dark\s*mode|dark\s*theme|ночн[а-яё]*\s+тем[а-яё]*)',
        re.IGNORECASE,
    )
    for idx, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line:
            continue
        if forbidden_dark_theme_re.search(line):
            errors.append(
                f'{field_name}: строка {idx} — запрещено упоминать тёмную тему в рассылках '
                '(полноценно реализована только светлая тема)'
            )
        if '—' in line:
            errors.append(f'{field_name}: строка {idx} содержит запрещённое длинное тире "—": {line}')
        if '–' in line:
            errors.append(f'{field_name}: строка {idx} содержит запрещённое среднее тире "–": {line}')
        # Trailing period at end of line (ignoring trailing closing quote/paren/bracket/whitespace)
        if re.search(r'\.(?=[\s"\'»)\]]*$)', line) and not re.search(r'\.\.\.$', line):
            errors.append(f'{field_name}: строка {idx} заканчивается точкой: {line}')
            continue
        # Period ending a sentence mid-line ('. ' followed by Cyrillic/Latin uppercase letter)
        # while allowing dots inside versions (3.0.3), domains (boostudy.ru), decimals.
        for m in re.finditer(r'(?<!\d)\.(?=\s+[А-ЯЁA-Z])', line):
            snippet = line[max(0, m.start() - 12):min(len(line), m.end() + 12)]
            errors.append(f'{field_name}: строка {idx} содержит точку в конце предложения ({snippet!r}): {line}')
    return errors


def create_proposal(
    *,
    version: str,
    title: str,
    text_students: str,
    text_teachers: str,
    text_parents: str = '',
    text_admins: str = '',
    git_sha: str = '',
    send_card: bool = True,
    validate_copy: bool = False,
) -> ReleaseUpdateProposal:
    if validate_copy:
        copy_errors = (
            validate_release_copy(text_students, field_name='text_students', version=version)
            + validate_release_copy(text_teachers, field_name='text_teachers', version=version)
        )
        if copy_errors:
            raise ValueError('Нарушены правила стиля предложки:\n' + '\n'.join(copy_errors))
    proposal = ReleaseUpdateProposal(
        version=version.strip(),
        git_sha=(git_sha or '').strip()[:64],
        title=(title or '').strip()[:200],
        text_students=(text_students or '').strip(),
        text_teachers=(text_teachers or '').strip(),
        text_parents=(text_parents or '').strip(),
        text_admins=(text_admins or '').strip(),
        sent_audiences=[],
        status='draft',
        send_mode='all',
        audience='both',
        variant='auto',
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
                students_msg, teachers_msg, card_markup = render_preview_messages(proposal)
                # Message 1: clean students preview (no buttons)
                send_telegram_message(int(prof.telegram_chat_id), students_msg)
                # Message 2: clean teachers preview + control buttons
                resp = send_telegram_message(
                    int(prof.telegram_chat_id),
                    teachers_msg,
                    reply_markup=card_markup,
                )
                msg_id = ((resp or {}).get('result') or {}).get('message_id')
                if msg_id:
                    proposal.creator_message_id = int(msg_id)
                    db.session.commit()
    return proposal


def _existing_delivered_user_ids(proposal_id: int) -> set[int]:
    """Return user IDs that already have a real (non-copy, non-test) delivery for this proposal."""
    rows = _delivery_rows_for_proposal(proposal_id)
    out: set[int] = set()
    for r in rows:
        dk = str(r.dedupe_key or '')
        if ':copy_' in dk or dk.startswith('release_update_test:'):
            continue
        out.add(int(r.user_id))
    return out


def dispatch_proposal_audiences(
    proposal_id: int,
    audiences: list[str],
    *,
    silent: bool | None = None,
    send_creator_copy: bool = False,
) -> dict:
    """Selectively dispatch a release proposal to chosen role audiences with dedupe & follow-up support."""
    from app.telegram.delivery import enqueue_delivery

    proposal = db.session.get(ReleaseUpdateProposal, int(proposal_id))
    if not proposal:
        return {'ok': False, 'error': 'not_found', 'status_code': 404, 'sent_count': 0}
    if proposal.status in {'cancelled', 'sending'}:
        return {'ok': False, 'error': f'already_{proposal.status}', 'status_code': 409, 'sent_count': 0}

    normalized: list[str] = []
    invalid: list[str] = []
    for raw in (audiences or []):
        norm = normalize_audience_key(raw)
        if not norm:
            invalid.append(str(raw))
        elif norm not in normalized:
            normalized.append(norm)
    if invalid:
        return {
            'ok': False,
            'error': f'Неизвестные аудитории: {", ".join(invalid)}',
            'status_code': 400,
            'sent_count': 0,
        }
    if not normalized:
        return {
            'ok': False,
            'error': 'Выберите хотя бы одну роль для отправки.',
            'status_code': 400,
            'sent_count': 0,
        }

    existing_rows = _delivery_rows_for_proposal(proposal.id)
    already_sent_auds = set(get_effective_sent_audiences(proposal, existing_rows))
    pending_auds = [a for a in normalized if a not in already_sent_auds]
    skipped_auds = [a for a in normalized if a in already_sent_auds]

    if not pending_auds:
        return {
            'ok': False,
            'error': 'Выбранные роли уже получили этот релиз.',
            'status_code': 409,
            'sent_count': 0,
            'skipped_audiences': skipped_auds,
            'sent_audiences': [a for a in ROLE_AUDIENCES if a in already_sent_auds],
        }

    # Validate non-empty copy strictly for every audience being dispatched now.
    for aud in pending_auds:
        if not get_audience_text(proposal, aud):
            label = AUDIENCE_META[aud]['label']
            return {
                'ok': False,
                'error': f'Для аудитории «{label}» текст пуст. Заполните его перед отправкой.',
                'error_code': 'empty_text_for_audience',
                'audience': aud,
                'status_code': 400,
                'sent_count': 0,
            }

    eff_silent = bool(proposal.silent if silent is None else silent)
    already_user_ids = {
        int(r.user_id)
        for r in existing_rows
        if ':copy_' not in str(r.dedupe_key or '') and not str(r.dedupe_key or '').startswith('release_update_test:')
    }
    sent_now_user_ids: set[int] = set()

    from app.telegram.release_feedback import build_release_feedback_keyboard
    feedback_markup = build_release_feedback_keyboard(proposal.id)

    enqueued = 0
    enqueued_by_aud: dict[str, int] = {a: 0 for a in pending_auds}
    for aud in pending_auds:
        msg_text = build_message_for_audience(proposal, aud)
        for user, _prof in get_audience_recipients(aud):
            uid = int(user.id)
            if uid in already_user_ids or uid in sent_now_user_ids:
                continue
            dedupe_key = f'release_update:{proposal.id}:{uid}:{aud}'
            enqueue_delivery(
                uid,
                msg_text,
                kind='release_update',
                priority='normal',
                dedupe_key=dedupe_key,
                reply_markup=feedback_markup,
                disable_notification=eff_silent,
                meta={
                    'release_update_id': proposal.id,
                    'release_version': proposal.version,
                    'release_variant': aud,
                    'release_audience': aud,
                    'recipient_role': str(getattr(user, 'role', 'student')).lower(),
                },
            )
            sent_now_user_ids.add(uid)
            enqueued += 1
            enqueued_by_aud[aud] += 1

    if send_creator_copy:
        creator = get_creator_user()
        if creator:
            c_prof = UserProfile.query.filter_by(user_id=creator.id).first()
            if c_prof and c_prof.telegram_chat_id and int(creator.id) not in sent_now_user_ids:
                for aud in pending_auds:
                    aud_label = AUDIENCE_META[aud]['label']
                    copy_text = build_message_for_audience(
                        proposal,
                        aud,
                        copy_label=f'Копия рассылки · {aud_label}',
                    )
                    enqueue_delivery(
                        creator.id,
                        copy_text,
                        kind='release_update',
                        priority='normal',
                        dedupe_key=f'release_update:{proposal.id}:{creator.id}:copy_{aud}',
                        reply_markup=feedback_markup,
                        disable_notification=eff_silent,
                        meta={
                            'release_update_id': proposal.id,
                            'release_version': proposal.version,
                            'release_variant': aud,
                            'release_audience': aud,
                            'recipient_role': 'creator',
                            'is_copy': True,
                        },
                    )

    updated_sent_auds = [a for a in ROLE_AUDIENCES if a in (already_sent_auds | set(pending_auds))]
    proposal.sent_audiences = updated_sent_auds
    proposal.silent = eff_silent
    proposal.status = 'sent'
    proposal.sent_at = utc_now()
    proposal.audience = ','.join(updated_sent_auds)[:16] if len(','.join(updated_sent_auds)) <= 16 else 'multi'
    proposal.send_mode = 'all'
    proposal.sent_count = len(already_user_ids | sent_now_user_ids)
    db.session.commit()

    refreshed_rows = _delivery_rows_for_proposal(proposal.id)
    delivered_by_aud: dict[str, int] = {}
    for r in refreshed_rows:
        dk = str(r.dedupe_key or '')
        if ':copy_' in dk or dk.startswith('release_update_test:'):
            continue
        meta = (r.payload or {}).get('meta') or {}
        ak = normalize_audience_key(meta.get('release_audience') or meta.get('release_variant'))
        if ak:
            delivered_by_aud[ak] = delivered_by_aud.get(ak, 0) + 1

    logger.info(
        'release_update_selective_dispatched version=%s dispatched=%s skipped=%s sent_now=%d total_recipients=%d',
        proposal.version,
        ','.join(pending_auds),
        ','.join(skipped_auds),
        enqueued,
        proposal.sent_count,
    )
    return {
        'ok': True,
        'status_code': 200,
        'sent_count': enqueued,
        'total_sent_count': int(proposal.sent_count or 0),
        'silent': eff_silent,
        'dispatched_audiences': pending_auds,
        'skipped_audiences': skipped_auds,
        'sent_audiences': updated_sent_auds,
        'enqueued_by_audience': enqueued_by_aud,
        'delivered_by_audience': delivered_by_aud,
        'status': proposal.status,
    }


def dispatch_proposal(
    proposal_id: int,
    *,
    send_mode: str | None = None,
    audience: str | None = None,
    audiences: list[str] | None = None,
    silent: bool | None = None,
    target_user_ids: list[int] | None = None,
    variant: str | None = None,
    send_creator_copy: bool = False,
) -> dict:
    if audiences is not None:
        return dispatch_proposal_audiences(
            proposal_id,
            audiences,
            silent=silent,
            send_creator_copy=send_creator_copy,
        )
    from app.telegram.delivery import enqueue_delivery

    proposal = db.session.get(ReleaseUpdateProposal, int(proposal_id))
    if not proposal:
        return {'ok': False, 'error': 'not_found', 'sent_count': 0}
    if proposal.status in {'sent', 'cancelled', 'sending'}:
        return {'ok': False, 'error': f'already_{proposal.status}', 'sent_count': proposal.sent_count}

    eff_audience = audience or (
        'selected' if send_mode == 'selected' else getattr(proposal, 'audience', None) or 'both'
    )
    eff_mode = 'selected' if eff_audience == 'selected' else 'all'
    eff_silent = bool(proposal.silent if silent is None else silent)
    eff_variant = variant or getattr(proposal, 'variant', None) or 'auto'
    if target_user_ids is not None:
        proposal.target_user_ids = [int(x) for x in target_user_ids]
    proposal.audience = eff_audience
    proposal.send_mode = eff_mode
    proposal.variant = eff_variant
    proposal.silent = eff_silent
    proposal.status = 'sending'
    db.session.commit()

    plan = build_delivery_plan(
        proposal,
        audience=eff_audience,
        target_user_ids=proposal.target_user_ids,
        variant=eff_variant,
    )
    from app.telegram.release_feedback import build_release_feedback_keyboard
    feedback_markup = build_release_feedback_keyboard(proposal.id)
    enqueued = 0
    for item in plan:
        user = item['user']
        msg_text, eff_var = build_message_for_user(
            proposal,
            user,
            variant=item['variant'],
            copy_label=item['copy_label'],
        )
        dedupe_key = f'release_update:{proposal.id}:{user.id}{item["suffix"]}'
        enqueue_delivery(
            user.id,
            msg_text,
            kind='release_update',
            priority='normal',
            dedupe_key=dedupe_key,
            reply_markup=feedback_markup,
            disable_notification=eff_silent,
            meta={
                'release_update_id': proposal.id,
                'release_version': proposal.version,
                'release_variant': eff_var,
                'recipient_role': str(getattr(user, 'role', 'student')).lower(),
            },
        )
        enqueued += 1

    proposal.status = 'sent'
    proposal.sent_at = utc_now()
    proposal.sent_count = enqueued
    db.session.commit()

    aud_log_labels = {
        'students': 'ученикам',
        'teachers': 'преподавателям',
        'both': 'всем',
        'selected': 'выборочно',
    }
    recipients_summary = ','.join(
        f'{getattr(i["user"], "username", None) or i["user"].id}:{i["variant"]}'
        for i in plan
    )
    logger.info(
        'release_update_dispatched version=%s audience=%s mode=%s count=%d recipients=%s',
        proposal.version,
        aud_log_labels.get(eff_audience, eff_audience),
        'silent' if eff_silent else 'normal',
        enqueued,
        recipients_summary[:300],
    )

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

    return {'ok': True, 'sent_count': enqueued, 'silent': eff_silent, 'audience': eff_audience}


def send_test_to_creator(
    proposal_id: int,
    *,
    variant: str = 'both',
    silent: bool = False,
) -> dict:
    """Send a clean final preview strictly to creator without altering proposal status.

    Uses a unique per-call dedupe_key so repeated tests after edits never block each
    other or interfere with the real campaign dispatch.
    """
    import uuid
    from app.telegram.notifications import send_telegram_message

    proposal = db.session.get(ReleaseUpdateProposal, int(proposal_id))
    if not proposal:
        return {'ok': False, 'error': 'not_found', 'sent_count': 0}

    creator = get_creator_user()
    if not creator:
        return {'ok': False, 'error': 'creator_not_found', 'sent_count': 0}

    prof = UserProfile.query.filter_by(user_id=creator.id).first()
    if not prof or not prof.telegram_chat_id:
        return {'ok': False, 'error': 'creator_telegram_not_linked', 'sent_count': 0}

    eff_variant = variant if variant in {'students', 'teachers', 'both'} else 'both'
    variants = ['students', 'teachers'] if eff_variant == 'both' else [eff_variant]
    eff_silent = bool(silent)
    chat_id = int(prof.telegram_chat_id)
    stamp = int(utc_now().timestamp())
    sent_count = 0
    dedupe_keys: list[str] = []
    errors: list[str] = []

    from app.telegram.release_feedback import build_release_feedback_keyboard
    test_markup = build_release_feedback_keyboard(proposal.id)
    for var in variants:
        label = 'ТЕСТ · версия ученика' if var == 'students' else 'ТЕСТ · версия преподавателя'
        msg_text, _ = build_message_for_user(
            proposal,
            creator,
            variant=var,
            copy_label=label,
        )
        dk = f'release_update_test:{proposal.id}:{creator.id}:{var}:{stamp}:{uuid.uuid4().hex[:8]}'
        dedupe_keys.append(dk)
        resp = send_telegram_message(
            chat_id,
            msg_text,
            reply_markup=test_markup,
            disable_notification=eff_silent,
        )
        if resp and resp.get('ok'):
            sent_count += 1
        else:
            desc = (resp or {}).get('description') if isinstance(resp, dict) else 'send_failed'
            errors.append(f'{var}: {desc}')

    ok = sent_count == len(variants)
    logger.info(
        'release_update_test_sent version=%s variants=%s mode=%s sent=%d ok=%s',
        proposal.version,
        ','.join(variants),
        'silent' if eff_silent else 'normal',
        sent_count,
        ok,
    )
    return {
        'ok': ok,
        'sent_count': sent_count,
        'variants': variants,
        'silent': eff_silent,
        'dedupe_keys': dedupe_keys,
        'status': proposal.status,
        'error': '; '.join(errors) if errors else '',
    }


def _delivery_rows_for_proposal(proposal_id: int) -> list[TelegramDelivery]:
    # Match strictly by dedupe_key prefix so older rows saved with kind='generic'
    # are included while test-self rows ('release_update_test:...') stay excluded.
    prefix = f'release_update:{int(proposal_id)}:%'
    return (
        TelegramDelivery.query
        .filter(TelegramDelivery.dedupe_key.like(prefix))
        .order_by(TelegramDelivery.created_at.desc(), TelegramDelivery.delivery_id.desc())
        .all()
    )


def _delivery_stats(rows: list[TelegramDelivery]) -> dict:
    sent = sum(1 for r in rows if r.status == 'sent')
    failed = sum(1 for r in rows if r.status == 'failed')
    pending = sum(1 for r in rows if r.status in {'pending', 'retry', 'processing'})
    return {'total': len(rows), 'sent': sent, 'pending': pending, 'failed': failed}


def retry_failed_deliveries(proposal_id: int) -> dict:
    proposal = db.session.get(ReleaseUpdateProposal, int(proposal_id))
    if not proposal:
        return {'ok': False, 'error': 'not_found', 'retried': 0}
    rows = _delivery_rows_for_proposal(proposal_id)
    now = utc_now()
    retried = 0
    for r in rows:
        if r.status == 'failed':
            r.status = 'retry'
            r.next_attempt_at = now
            r.last_error = None
            retried += 1
    db.session.commit()
    return {'ok': True, 'retried': retried}


def reopen_proposal(proposal_id: int) -> dict:
    """Return a cancelled or scheduled release proposal back to draft."""
    proposal = db.session.get(ReleaseUpdateProposal, int(proposal_id))
    if not proposal:
        return {'ok': False, 'error': 'not_found', 'status_code': 404}
    if proposal.status in {'sent', 'sending'}:
        return {'ok': False, 'error': f'already_{proposal.status}', 'status_code': 409}
    if proposal.status not in {'cancelled', 'scheduled', 'draft'}:
        return {'ok': False, 'error': f'cannot_reopen_{proposal.status}', 'status_code': 409}
    proposal.status = 'draft'
    proposal.scheduled_for = None
    db.session.commit()
    return {'ok': True, 'proposal': serialize_proposal_detail(proposal)['proposal'], 'status_code': 200}


def serialize_proposal_summary(proposal: ReleaseUpdateProposal) -> dict:
    rows = _delivery_rows_for_proposal(proposal.id)
    stats = _delivery_stats(rows)
    sent_auds = get_effective_sent_audiences(proposal, rows)
    return {
        'id': proposal.id,
        'version': proposal.version,
        'git_sha': proposal.git_sha,
        'title': proposal.title,
        'status': proposal.status,
        'audience': getattr(proposal, 'audience', 'both') or 'both',
        'sent_audiences': sent_auds,
        'variant': getattr(proposal, 'variant', 'auto') or 'auto',
        'silent': bool(proposal.silent),
        'scheduled_for': proposal.scheduled_for.isoformat() if proposal.scheduled_for else None,
        'scheduled_for_tomsk': format_tomsk(proposal.scheduled_for),
        'created_at': proposal.created_at.isoformat() if proposal.created_at else None,
        'created_at_tomsk': format_tomsk(proposal.created_at),
        'sent_at': proposal.sent_at.isoformat() if proposal.sent_at else None,
        'sent_at_tomsk': format_tomsk(proposal.sent_at),
        'sent_count': int(proposal.sent_count or 0),
        'stats': stats,
    }


def serialize_proposal_detail(proposal: ReleaseUpdateProposal) -> dict:
    rows = _delivery_rows_for_proposal(proposal.id)
    user_ids = {r.user_id for r in rows}
    users = {u.id: u for u in User.query.filter(User.id.in_(user_ids)).all()} if user_ids else {}
    profs = {p.user_id: p for p in UserProfile.query.filter(UserProfile.user_id.in_(user_ids)).all()} if user_ids else {}

    status_map = {
        'sent': 'Доставлено',
        'failed': 'Ошибка',
        'cancelled': 'Отменено',
        'pending': 'В очереди',
        'retry': 'В очереди',
        'processing': 'В очереди',
    }
    deliveries = []
    for r in rows:
        u = users.get(r.user_id)
        p = profs.get(r.user_id)
        meta = (r.payload or {}).get('meta') or {}
        role = str(getattr(u, 'role', '')).lower()
        dk = str(r.dedupe_key or '')
        is_copy = ':copy_' in dk
        raw_variant = meta.get('release_variant') or ('students' if role == 'student' else 'teachers')
        if is_copy:
            variant_label = 'Копия создателю'
        elif raw_variant == 'students':
            variant_label = 'Ученикам'
        else:
            variant_label = 'Преподавателям'
        uname = getattr(p, 'telegram_username', None)
        created_tomsk = format_tomsk(r.created_at)
        sent_tomsk = format_tomsk(r.sent_at) if r.sent_at else '—'
        deliveries.append({
            'delivery_id': r.delivery_id,
            'user_id': r.user_id,
            'name': (getattr(u, 'username', None) or f'user#{r.user_id}'),
            'username': uname,
            'telegram_username': uname,
            'role': role,
            'variant': raw_variant,
            'variant_label': variant_label,
            'status': r.status,
            'status_label': status_map.get(r.status, r.status),
            'created_at_tomsk': created_tomsk,
            'sent_at_tomsk': sent_tomsk,
            'time_tomsk': format_tomsk(r.sent_at or r.last_attempt_at or r.created_at),
            'error': r.last_error or '',
        })

    recipients = []
    for u, p in get_linked_recipients():
        recipients.append({
            'user_id': u.id,
            'name': getattr(u, 'username', None) or f'user#{u.id}',
            'telegram_username': getattr(p, 'telegram_username', None),
            'role': str(u.role).lower(),
        })

    base = serialize_proposal_summary(proposal)
    base.update({
        'text_students': proposal.text_students,
        'text_teachers': proposal.text_teachers,
        'text_parents': getattr(proposal, 'text_parents', '') or '',
        'text_admins': getattr(proposal, 'text_admins', '') or '',
        'audience_counts': get_audience_counts(),
        'target_user_ids': proposal.target_user_ids or [],
        'stats': _delivery_stats(rows),
        'deliveries': deliveries,
        'linked_recipients': recipients,
    })
    return {'proposal': base}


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
