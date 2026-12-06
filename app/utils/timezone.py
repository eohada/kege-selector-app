"""BooStudy Canonical Timezone & Instant Module.

Unified contract:
1. Every temporal instant (lesson date/time, deadline, submission, Celery ETA)
   is represented in Python as a timezone-aware datetime in UTC (UTC instant).
2. Serialization to JSON/API is ISO-8601 with trailing 'Z' (YYYY-MM-DDTHH:mm:ssZ).
3. Database storage: TIMESTAMP WITH TIME ZONE (or UTC instant in SQLite).
4. Profile stores full IANA timezone name (e.g. Europe/Moscow, Asia/Kathmandu).
5. User input: local date + local time + profile IANA timezone -> converted to UTC instant once.
6. Display: converted to viewer's IANA timezone at render time.
7. Schedule grid/week calculations: calculated relative to viewer's IANA timezone.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

UTC = timezone.utc
LEGACY_TIMEZONE_NAME = 'Europe/Moscow'
LEGACY_TIMEZONE = ZoneInfo(LEGACY_TIMEZONE_NAME)
MOSCOW_TIMEZONE = LEGACY_TIMEZONE


class NonexistentLocalTimeError(ValueError):
    """A wall-clock time skipped by a timezone transition."""


class AmbiguousLocalTimeError(ValueError):
    """A wall-clock time that occurs twice during a timezone transition."""

_TIMEZONE_ALIASES: dict[str, str] = {
    'moscow': 'Europe/Moscow',
    'europe/moscow': 'Europe/Moscow',
    'msk': 'Europe/Moscow',
    'tomsk': 'Asia/Tomsk',
    'asia/tomsk': 'Asia/Tomsk',
    'yekaterinburg': 'Asia/Yekaterinburg',
    'ekaterinburg': 'Asia/Yekaterinburg',
    'yekt': 'Asia/Yekaterinburg',
    'novosibirsk': 'Asia/Novosibirsk',
    'krasnoyarsk': 'Asia/Krasnoyarsk',
    'kaliningrad': 'Europe/Kaliningrad',
    'vladivostok': 'Asia/Vladivostok',
    'utc': 'UTC',
    'gmt': 'UTC',
    'z': 'UTC',
}


def utc_now() -> datetime:
    """Return current timestamp as timezone-aware UTC datetime."""
    return datetime.now(UTC)


def today_in_timezone(timezone_name: str | None) -> date:
    """Return today's calendar date in an explicit IANA timezone, never the host zone."""
    return utc_now().astimezone(get_timezone(timezone_name)).date()


def is_valid_timezone(name: str | None) -> bool:
    """Check if string is a valid IANA timezone identifier."""
    if not name or not isinstance(name, str):
        return False
    candidate = name.strip()
    candidate = _TIMEZONE_ALIASES.get(candidate.lower(), candidate)
    try:
        ZoneInfo(candidate)
        return True
    except (ZoneInfoNotFoundError, ValueError):
        return False


def canonical_timezone_name(name: str | None, fallback: str = LEGACY_TIMEZONE_NAME) -> str:
    """Normalize and validate IANA timezone name.

    Returns canonical IANA key (e.g. 'Europe/Moscow') or fallback if invalid.
    """
    raw = (name or '').strip()
    if not raw:
        return fallback
    candidate = _TIMEZONE_ALIASES.get(raw.lower(), raw)
    try:
        return ZoneInfo(candidate).key
    except (ZoneInfoNotFoundError, ValueError):
        return fallback


def get_timezone(name: str | None, fallback: str = LEGACY_TIMEZONE_NAME) -> ZoneInfo:
    """Return ZoneInfo object for given timezone name with safe fallback."""
    return ZoneInfo(canonical_timezone_name(name, fallback))


def _local_time_candidates(wall_time: datetime, tz: ZoneInfo) -> list[datetime]:
    candidates: list[datetime] = []
    for fold in (0, 1):
        candidate = wall_time.replace(tzinfo=tz, fold=fold).astimezone(UTC)
        if candidate.astimezone(tz).replace(tzinfo=None) == wall_time and candidate not in candidates:
            candidates.append(candidate)
    return sorted(candidates)


def parse_local_to_utc(
    date_str: str,
    time_str: str,
    tz_name: str | None,
    fold: int | str | None = None,
    *,
    ambiguous_policy: str = 'earlier',
) -> datetime:
    """Convert user-entered local date and time in given IANA timezone to aware UTC instant.

    Supports date in YYYY-MM-DD or DD.MM.YYYY format.
    Supports time in HH:MM or HH:MM:SS format.
    Resolves repeated wall times by explicit fold (0/1) or the named policy;
    rejects wall times skipped by a forward DST transition.
    """
    tz = get_timezone(tz_name)
    d = (date_str or '').strip()
    t = (time_str or '12:00').strip()
    if len(t) > 5 and ':' in t[:5]:
        t = t[:5]
    elif not t:
        t = '12:00'

    wall_time: datetime
    if '.' in d:
        try:
            wall_time = datetime.strptime(f'{d} {t}', '%d.%m.%Y %H:%M')
        except ValueError:
            wall_time = datetime.strptime(f'{d} {t}', '%Y-%m-%d %H:%M')
    else:
        try:
            wall_time = datetime.strptime(f'{d} {t}', '%Y-%m-%d %H:%M')
        except ValueError:
            wall_time = datetime.strptime(f'{d} {t}', '%d.%m.%Y %H:%M')

    candidates = _local_time_candidates(wall_time, tz)
    if not candidates:
        raise NonexistentLocalTimeError(
            f"Local time {wall_time.isoformat(timespec='minutes')} does not exist in timezone {tz.key}"
        )
    if len(candidates) == 1:
        return candidates[0]

    if fold in (0, 1, '0', '1'):
        selected_fold = int(fold)
        for candidate in candidates:
            if candidate.astimezone(tz).fold == selected_fold:
                return candidate
    policy = str(ambiguous_policy or 'earlier').strip().lower()
    if policy in {'reject', 'require_fold'}:
        raise AmbiguousLocalTimeError(
            f"Local time {wall_time.isoformat(timespec='minutes')} occurs twice in {tz.key}; choose fold 0 or 1"
        )
    if policy not in {'earlier', 'later'}:
        raise ValueError("ambiguous_policy must be 'earlier', 'later', or 'reject'")
    return candidates[0] if policy == 'earlier' else candidates[-1]


def to_utc_instant(
    dt_or_str: datetime | str | None,
    *,
    assume_utc_if_naive: bool = True,
    legacy_fallback_tz: str | None = None
) -> datetime | None:
    """Normalize any datetime object or ISO string to timezone-aware UTC datetime.

    - If aware: converts directly to UTC.
    - If naive datetime and assume_utc_if_naive=True: attaches UTC.
    - If naive datetime and assume_utc_if_naive=False: interprets as legacy_fallback_tz (default Europe/Moscow).
    - If string: parses ISO-8601 (handling 'Z', offset, or naive).
    """
    if dt_or_str is None:
        return None

    if isinstance(dt_or_str, str):
        val = dt_or_str.strip()
        if not val:
            return None
        # Handle trailing Z
        if val.endswith('Z') or val.endswith('z'):
            val = val[:-1] + '+00:00'
        # Normalize space to T
        if ' ' in val and 'T' not in val:
            val = val.replace(' ', 'T', 1)
        try:
            parsed = datetime.fromisoformat(val)
        except ValueError:
            # Fallback for simple date or Russian format
            if '.' in val:
                try:
                    parsed = datetime.strptime(val[:16], '%d.%m.%Y %H:%M')
                except ValueError:
                    parsed = datetime.strptime(val[:10], '%d.%m.%Y')
            else:
                try:
                    parsed = datetime.strptime(val[:16], '%Y-%m-%d %H:%M')
                except ValueError:
                    parsed = datetime.strptime(val[:10], '%Y-%m-%d')

        if parsed.tzinfo is not None:
            return parsed.astimezone(UTC)
        dt_or_str = parsed

    if isinstance(dt_or_str, datetime):
        if dt_or_str.tzinfo is not None:
            return dt_or_str.astimezone(UTC)
        if assume_utc_if_naive:
            return dt_or_str.replace(tzinfo=UTC)
        fallback_zone = get_timezone(legacy_fallback_tz or LEGACY_TIMEZONE_NAME)
        return dt_or_str.replace(tzinfo=fallback_zone).astimezone(UTC)

    return None


def parse_iso_instant(value: str | datetime) -> datetime:
    """Parse an absolute ISO-8601 timestamp and require an explicit UTC offset."""
    if isinstance(value, datetime):
        parsed = value
    else:
        raw = str(value or '').strip()
        if not raw:
            raise ValueError('An ISO-8601 instant is required')
        if raw.endswith(('Z', 'z')):
            raw = raw[:-1] + '+00:00'
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise ValueError('Timestamp must be a valid ISO-8601 instant') from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError('Timestamp must include Z or an explicit UTC offset')
    return parsed.astimezone(UTC)


def format_utc_iso_z(
    dt: datetime | None,
    *,
    assume_utc_if_naive: bool = True,
    legacy_fallback_tz: str | None = None,
) -> str | None:
    """Format an instant as strict UTC ISO-8601 ending with 'Z'.

    Naive legacy wall times must opt in to their documented fallback timezone.
    """
    u = to_utc_instant(
        dt,
        assume_utc_if_naive=assume_utc_if_naive,
        legacy_fallback_tz=legacy_fallback_tz,
    )
    if u is None:
        return None
    return u.isoformat(timespec='auto').replace('+00:00', 'Z')


def to_viewer_tz(
    dt: datetime | str | None,
    viewer_tz: str | None = None,
    *,
    assume_utc_if_naive: bool = True,
    legacy_fallback_tz: str | None = None,
) -> datetime | None:
    """Convert an instant to the viewer's IANA timezone.

    Naive input defaults to UTC. Callers handling a field with a documented
    legacy wall-time contract may explicitly pass that fallback timezone.
    """
    instant = to_utc_instant(
        dt,
        assume_utc_if_naive=assume_utc_if_naive,
        legacy_fallback_tz=legacy_fallback_tz,
    )
    if instant is None:
        return None
    target_zone = get_timezone(viewer_tz)
    return instant.astimezone(target_zone)


def format_viewer_dt(
    dt: datetime | str | None,
    viewer_tz: str | None = None,
    fmt: str = '%d.%m.%Y %H:%M'
) -> str:
    """Convert UTC instant to viewer's timezone and format as string."""
    local = to_viewer_tz(dt, viewer_tz)
    if local is None:
        return '—'
    return local.strftime(fmt)


def _format_signed_offset(minutes: int) -> str:
    sign = '+' if minutes >= 0 else '-'
    hours, remainder = divmod(abs(int(minutes)), 60)
    return f'{sign}{hours}:{remainder:02d}' if remainder else f'{sign}{hours}'


def moscow_offset_minutes(instant: datetime | str, timezone_name: str | None) -> int:
    """Return viewer-zone offset relative to Moscow at the same absolute instant."""
    utc_instant = to_utc_instant(instant, assume_utc_if_naive=True)
    if utc_instant is None:
        raise ValueError('An absolute instant is required')
    zone = get_timezone(timezone_name)
    viewer_offset = utc_instant.astimezone(zone).utcoffset()
    moscow_offset = utc_instant.astimezone(MOSCOW_TIMEZONE).utcoffset()
    if viewer_offset is None or moscow_offset is None:
        raise ValueError('Timezone offset is unavailable')
    return int((viewer_offset - moscow_offset).total_seconds() // 60)


def utc_offset_minutes(instant: datetime | str, timezone_name: str | None) -> int:
    utc_instant = to_utc_instant(instant, assume_utc_if_naive=True)
    if utc_instant is None:
        raise ValueError('An absolute instant is required')
    offset = utc_instant.astimezone(get_timezone(timezone_name)).utcoffset()
    if offset is None:
        raise ValueError('Timezone offset is unavailable')
    return int(offset.total_seconds() // 60)


def format_moscow_offset(instant: datetime | str, timezone_name: str | None) -> str:
    """Format the user's compact BooStudy offset (relative to Moscow)."""
    return _format_signed_offset(moscow_offset_minutes(instant, timezone_name))


def timezone_explanation(
    timezone_name: str | None,
    instant: datetime | str | None = None,
    city_label: str | None = None,
) -> str:
    """Build the full tooltip form, e.g. 'Томское время · МСК+4 · UTC+7'."""
    zone = get_timezone(timezone_name)
    at = to_utc_instant(instant, assume_utc_if_naive=True) if instant is not None else utc_now()
    assert at is not None
    relative = _format_signed_offset(moscow_offset_minutes(at, zone.key))
    utc_offset = _format_signed_offset(utc_offset_minutes(at, zone.key))
    if city_label:
        city = city_label.strip()
    else:
        city = zone.key
    return f'{city} · МСК{relative} · UTC{utc_offset}'


def format_zoned_datetime(
    instant: datetime | str | None,
    timezone_name: str | None,
    fmt: str = '%d.%m.%Y %H:%M',
    *,
    assume_utc_if_naive: bool = True,
    legacy_fallback_tz: str | None = None,
) -> str:
    """Format for a viewer and include Moscow-relative offset.

    Legacy naive columns must opt into their documented source timezone;
    all new values remain strict UTC instants by default.
    """
    local = to_viewer_tz(
        instant,
        timezone_name,
        assume_utc_if_naive=assume_utc_if_naive,
        legacy_fallback_tz=legacy_fallback_tz,
    )
    if local is None:
        return '—'
    return f'{local.strftime(fmt)} ({format_moscow_offset(local, timezone_name)})'


def format_zoned_time_range(
    start: datetime | str | None,
    end: datetime | str | None,
    timezone_name: str | None,
    fmt: str = '%H:%M',
) -> str:
    """Format an absolute interval in one viewer zone with explicit offset(s)."""
    start_local = to_viewer_tz(start, timezone_name)
    end_local = to_viewer_tz(end, timezone_name)
    if start_local is None or end_local is None:
        return '—'
    start_offset = format_moscow_offset(start_local, timezone_name)
    end_offset = format_moscow_offset(end_local, timezone_name)
    start_label = start_local.strftime(fmt)
    end_label = end_local.strftime(fmt)
    if start_offset == end_offset:
        return f'{start_label}–{end_label} ({start_offset})'
    return f'{start_label} ({start_offset})–{end_label} ({end_offset})'


def format_relative_datetime(
    instant: datetime | str | None,
    timezone_name: str | None,
    *,
    now: datetime | None = None,
) -> str:
    """Format an absolute instant as a viewer-local calendar relation and time."""
    utc_instant = to_utc_instant(instant, assume_utc_if_naive=True)
    if utc_instant is None:
        return '—'
    zone = get_timezone(timezone_name)
    local = utc_instant.astimezone(zone)
    local_now_utc = to_utc_instant(now, assume_utc_if_naive=True) if now is not None else utc_now()
    local_now = (local_now_utc or utc_now()).astimezone(zone)
    day_delta = (local.date() - local_now.date()).days
    relative = {0: 'Сегодня', 1: 'Завтра', -1: 'Вчера'}.get(day_delta)
    date_label = relative or local.strftime('%d.%m.%Y')
    return f'{date_label}, {local.strftime("%H:%M")} ({format_moscow_offset(utc_instant, zone.key)})'


def local_day_bounds_utc(day: date, timezone_name: str | None) -> tuple[datetime, datetime]:
    """Return the half-open UTC interval for one local calendar day."""
    zone = get_timezone(timezone_name)
    start_local = datetime.combine(day, time.min, tzinfo=zone)
    end_local = datetime.combine(day + timedelta(days=1), time.min, tzinfo=zone)
    return start_local.astimezone(UTC), end_local.astimezone(UTC)


def local_week_bounds_utc(
    day: date,
    timezone_name: str | None,
    week_offset: int = 0,
) -> tuple[datetime, datetime]:
    """Return the half-open UTC interval for a Monday-to-Monday local week."""
    monday = day - timedelta(days=day.weekday()) + timedelta(weeks=week_offset)
    zone = get_timezone(timezone_name)
    start_local = datetime.combine(monday, time.min, tzinfo=zone)
    end_local = datetime.combine(monday + timedelta(days=7), time.min, tzinfo=zone)
    return start_local.astimezone(UTC), end_local.astimezone(UTC)


def get_schedule_week_bounds(
    ref_date_or_now: date | datetime | None,
    week_offset: int,
    viewer_tz: str | None = None
) -> dict[str, Any]:
    """Calculate Monday..Sunday week boundaries relative to viewer's IANA timezone.

    Prevents date shifts caused by server running in a different timezone (e.g. UTC vs MSK).
    """
    tz = get_timezone(viewer_tz)
    if ref_date_or_now is None:
        viewer_now = utc_now().astimezone(tz)
        today_date = viewer_now.date()
    elif isinstance(ref_date_or_now, datetime):
        if ref_date_or_now.tzinfo is None:
            ref_date_or_now = ref_date_or_now.replace(tzinfo=UTC)
        today_date = ref_date_or_now.astimezone(tz).date()
    else:
        today_date = ref_date_or_now

    # Monday of the target week
    diff_to_monday = today_date.weekday()
    target_monday = today_date - timedelta(days=diff_to_monday) + timedelta(weeks=week_offset)
    target_sunday = target_monday + timedelta(days=6)

    day_names = ['ПН', 'ВТ', 'СР', 'ЧТ', 'ПТ', 'СБ', 'ВС']
    weekdays: list[dict[str, Any]] = []
    for i in range(7):
        cur_day = target_monday + timedelta(days=i)
        weekdays.append({
            'name': day_names[i],
            'date': cur_day.day,
            'iso': cur_day.isoformat(),
            'is_today': (cur_day == today_date),
            'weekday_index': i,
        })

    # UTC intervals for SQL querying covering the whole week in viewer's timezone
    week_start_local = datetime.combine(target_monday, time.min, tzinfo=tz)
    week_end_local = datetime.combine(target_sunday + timedelta(days=1), time.min, tzinfo=tz)
    week_start_utc = week_start_local.astimezone(UTC)
    week_end_utc = week_end_local.astimezone(UTC)

    return {
        'today': today_date,
        'week_start': target_monday,
        'week_end': target_sunday,
        'week_start_local': week_start_local,
        'week_end_local': week_end_local,
        'week_start_utc': week_start_utc,
        'week_end_utc': week_end_utc,
        'weekdays': weekdays,
        'viewer_tz': tz.key,
    }


def get_grouped_timezones_for_ui() -> list[dict[str, Any]]:
    """Return full grouped IANA timezone choices with Russian labels and UTC offsets."""
    now_utc = utc_now()

    groups = [
        {
            'group': 'Россия',
            'zones': [
                ('Europe/Kaliningrad', 'Калининград (МСК-1)'),
                ('Europe/Moscow', 'Москва, Санкт-Петербург (МСК)'),
                ('Europe/Kirov', 'Киров (МСК)'),
                ('Europe/Volgograd', 'Волгоград (МСК)'),
                ('Europe/Astrakhan', 'Астрахань, Ульяновск (МСК+1)'),
                ('Europe/Samara', 'Самара, Саратов, Ижевск (МСК+1)'),
                ('Europe/Ulyanovsk', 'Ульяновск (МСК+1)'),
                ('Asia/Yekaterinburg', 'Екатеринбург, Пермь, Тюмень, Уфа, Челябинск (МСК+2)'),
                ('Asia/Omsk', 'Омск (МСК+3)'),
                ('Asia/Barnaul', 'Барнаул, Алтай (МСК+4)'),
                ('Asia/Novosibirsk', 'Новосибирск (МСК+4)'),
                ('Asia/Tomsk', 'Томск (МСК+4)'),
                ('Asia/Novokuznetsk', 'Новокузнецк, Кемерово (МСК+4)'),
                ('Asia/Krasnoyarsk', 'Красноярск (МСК+4)'),
                ('Asia/Irkutsk', 'Иркутск, Улан-Удэ (МСК+5)'),
                ('Asia/Chita', 'Чита (МСК+6)'),
                ('Asia/Yakutsk', 'Якутск (МСК+6)'),
                ('Asia/Khandyga', 'Хандыга (МСК+6)'),
                ('Asia/Vladivostok', 'Владивосток, Хабаровск (МСК+7)'),
                ('Asia/Ust-Nera', 'Усть-Нера (МСК+7)'),
                ('Asia/Magadan', 'Магадан (МСК+8)'),
                ('Asia/Sakhalin', 'Южно-Сахалинск (МСК+8)'),
                ('Asia/Srednekolymsk', 'Среднеколымск (МСК+8)'),
                ('Asia/Kamchatka', 'Петропавловск-Камчатский (МСК+9)'),
                ('Asia/Anadyr', 'Анадырь, Чукотка (МСК+9)'),
            ]
        },
        {
            'group': 'СНГ и соседние страны',
            'zones': [
                ('Europe/Minsk', 'Минск (Беларусь)'),
                ('Asia/Almaty', 'Алматы, Астана (Казахстан)'),
                ('Asia/Qyzylorda', 'Кызылорда, Актобе (Казахстан)'),
                ('Asia/Tashkent', 'Ташкент, Самарканд (Узбекистан)'),
                ('Asia/Bishkek', 'Бишкек (Кыргызстан)'),
                ('Asia/Dushanbe', 'Душанбе (Таджикистан)'),
                ('Asia/Ashgabat', 'Ашхабад (Туркменистан)'),
                ('Asia/Tbilisi', 'Тбилиси (Грузия)'),
                ('Asia/Yerevan', 'Ереван (Армения)'),
                ('Asia/Baku', 'Баку (Азербайджан)'),
                ('Europe/Chisinau', 'Кишинёв (Молдова)'),
            ]
        },
        {
            'group': 'Европа',
            'zones': [
                ('Europe/London', 'Лондон, Дублин (GMT/BST)'),
                ('Europe/Berlin', 'Берлин, Франкфурт (CET/CEST)'),
                ('Europe/Paris', 'Париж, Брюссель, Амстердам (CET/CEST)'),
                ('Europe/Rome', 'Рим, Милан (CET/CEST)'),
                ('Europe/Madrid', 'Мадрид, Барселона (CET/CEST)'),
                ('Europe/Warsaw', 'Варшава, Краков (CET/CEST)'),
                ('Europe/Prague', 'Прага, Братислава (CET/CEST)'),
                ('Europe/Vienna', 'Вена, Цюрих (CET/CEST)'),
                ('Europe/Belgrade', 'Белград, Загреб, Сараево (CET/CEST)'),
                ('Europe/Athens', 'Афины, Салоники (EET/EEST)'),
                ('Europe/Bucharest', 'Бухарест, София (EET/EEST)'),
                ('Europe/Helsinki', 'Хельсинки, Таллин, Рига, Вильнюс (EET/EEST)'),
                ('Europe/Kyiv', 'Киев (EET/EEST)'),
                ('Europe/Istanbul', 'Стамбул, Анкара (TRT, UTC+3)'),
                ('Europe/Lisbon', 'Лиссабон (WET/WEST)'),
            ]
        },
        {
            'group': 'Азия и Ближний Восток',
            'zones': [
                ('Asia/Dubai', 'Дубай, Абу-Даби (GST, UTC+4)'),
                ('Asia/Riyadh', 'Эр-Рияд, Джидда (AST, UTC+3)'),
                ('Asia/Jerusalem', 'Иерусалим, Тель-Авив (IDT)'),
                ('Asia/Tehran', 'Тегеран (IRST)'),
                ('Asia/Karachi', 'Карачи, Исламабад (PKT, UTC+5)'),
                ('Asia/Kolkata', 'Дели, Мумбаи (IST, UTC+5:30)'),
                ('Asia/Kathmandu', 'Катманду (NPT, UTC+5:45)'),
                ('Asia/Dhaka', 'Дакка (BST, UTC+6)'),
                ('Asia/Bangkok', 'Бангкок, Ханой, Джакарта (ICT, UTC+7)'),
                ('Asia/Singapore', 'Сингапур, Куала-Лумпур (SGT, UTC+8)'),
                ('Asia/Hong_Kong', 'Гонконг (HKT, UTC+8)'),
                ('Asia/Shanghai', 'Пекин, Шанхай (CST, UTC+8)'),
                ('Asia/Seoul', 'Сеул (KST, UTC+9)'),
                ('Asia/Tokyo', 'Токио (JST, UTC+9)'),
            ]
        },
        {
            'group': 'Америка',
            'zones': [
                ('America/New_York', 'Нью-Йорк, Вашингтон, Майами (Eastern)'),
                ('America/Chicago', 'Чикаго, Хьюстон, Даллас (Central)'),
                ('America/Denver', 'Денвер, Солт-Лейк-Сити (Mountain)'),
                ('America/Phoenix', 'Феникс, Аризона (MST, без DST)'),
                ('America/Los_Angeles', 'Лос-Анджелес, Сан-Франциско, Сиэтл (Pacific)'),
                ('America/Anchorage', 'Анкоридж, Аляска (AKST/AKDT)'),
                ('Pacific/Honolulu', 'Гонолулу, Гавайи (HST, UTC-10)'),
                ('America/Toronto', 'Торонто, Монреаль (Канада)'),
                ('America/Vancouver', 'Ванкувер (Канада)'),
                ('America/St_Johns', 'Сент-Джонс, Ньюфаундленд (NST/NDT, UTC-3:30 / UTC-2:30)'),
                ('America/Mexico_City', 'Мехико (Мексика)'),
                ('America/Bogota', 'Богота, Лима (UTC-5)'),
                ('America/Sao_Paulo', 'Сан-Паулу, Рио-де-Жанейро (BRT, UTC-3)'),
                ('America/Buenos_Aires', 'Буэнос-Айрес (ART, UTC-3)'),
                ('America/Santiago', 'Сантьяго (Чили)'),
            ]
        },
        {
            'group': 'Австралия и Океания',
            'zones': [
                ('Australia/Perth', 'Перт (AWST, UTC+8)'),
                ('Australia/Darwin', 'Дарвин (ACST, UTC+9:30)'),
                ('Australia/Adelaide', 'Аделаида (ACST/ACDT, UTC+9:30 / UTC+10:30)'),
                ('Australia/Brisbane', 'Брисбен (AEST, UTC+10)'),
                ('Australia/Sydney', 'Сидней, Мельбурн, Канберра (AEST/AEDT, UTC+10 / UTC+11)'),
                ('Pacific/Auckland', 'Окленд, Веллингтон (NZST/NZDT, UTC+12 / UTC+13)'),
                ('Pacific/Fiji', 'Фиджи (FJT, UTC+12)'),
            ]
        },
        {
            'group': 'Африка и UTC',
            'zones': [
                ('UTC', 'UTC (Всемирное координированное время)'),
                ('Africa/Cairo', 'Каир (EET/EEST, UTC+2 / UTC+3)'),
                ('Africa/Johannesburg', 'Йоханнесбург, Кейптаун (SAST, UTC+2)'),
                ('Africa/Nairobi', 'Найроби, Аддис-Абеба (EAT, UTC+3)'),
                ('Africa/Lagos', 'Лагос (WAT, UTC+1)'),
                ('Africa/Casablanca', 'Касабланка (WET/WEST)'),
            ]
        }
    ]

    result: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    time_names = {
        'Europe/Kaliningrad': 'Калининградское время',
        'Europe/Moscow': 'Московское время',
        'Europe/Samara': 'Самарское время',
        'Asia/Yekaterinburg': 'Екатеринбургское время',
        'Asia/Omsk': 'Омское время',
        'Asia/Tomsk': 'Томское время',
        'Asia/Krasnoyarsk': 'Красноярское время',
        'Asia/Irkutsk': 'Иркутское время',
        'Asia/Yakutsk': 'Якутское время',
        'Asia/Vladivostok': 'Владивостокское время',
        'Asia/Magadan': 'Магаданское время',
        'Asia/Kamchatka': 'Камчатское время',
    }

    def _choice(tz_key: str, city_label: str) -> dict[str, str]:
        moscow_offset = format_moscow_offset(now_utc, tz_key)
        utc_offset = _format_signed_offset(utc_offset_minutes(now_utc, tz_key))
        time_label = time_names.get(tz_key, city_label)
        return {
            'key': tz_key,
            'label': f'{city_label} ({moscow_offset})',
            'short_label': f'{city_label} ({moscow_offset})',
            'offset': moscow_offset,
            'utc_offset': f'UTC{utc_offset}',
            'full_label': timezone_explanation(tz_key, now_utc, time_label),
        }

    for g in groups:
        g_zones = []
        for tz_key, label in g['zones']:
            if tz_key not in seen_keys and is_valid_timezone(tz_key):
                seen_keys.add(tz_key)
                city_label = label.split(' (', 1)[0].strip() or tz_key
                g_zones.append(_choice(tz_key, city_label))
        if g_zones:
            result.append({'group': g['group'], 'zones': g_zones})

    other_zones = []
    for tz_key in sorted(available_timezones() - seen_keys):
        if tz_key in {'Factory', 'localtime'} or tz_key.startswith(('posix/', 'right/')):
            continue
        if not is_valid_timezone(tz_key):
            continue
        other_zones.append(_choice(tz_key, tz_key))
    if other_zones:
        result.append({'group': 'Другие часовые пояса IANA', 'zones': other_zones})

    return result


def local_to_utc_instant(date_str: str, time_str: str, tz_name: str | None) -> datetime:
    """Convert local date and time in given IANA timezone to aware UTC instant."""
    return parse_local_to_utc(date_str, time_str, tz_name)


def utc_to_local_naive(dt: datetime | str | None, tz_name: str | None) -> datetime | None:
    """Convert UTC instant to naive local datetime in given IANA timezone."""
    local_aware = to_viewer_tz(dt, tz_name)
    if local_aware is None:
        return None
    return local_aware.replace(tzinfo=None)

