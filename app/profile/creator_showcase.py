"""Backend context builder for the exclusive Snow-Cosmic Creator Edition profile.

Strictly activates only when ``target_user.role == 'creator'``. Never alters DB schema
and never exposes private owner fields (email, Telegram unlink controls, edit controls)
to visitors.
"""
from __future__ import annotations

import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

logger = logging.getLogger(__name__)

CREATOR_ORIGIN_DATE = date(2025, 9, 1)
CREATOR_DEFAULT_TIMEZONE = "Asia/Tomsk"
_TASK_COUNT_TTL_SECONDS = 300.0
_TASK_COUNT_CACHE: dict[str, Any] = {"value": None, "ts": 0.0}

_TG_PREFIX_RE = re.compile(r"^(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me)/", re.IGNORECASE)
_TG_HANDLE_CLEAN_RE = re.compile(r"[^A-Za-z0-9_]")


def is_creator_target(target_user: Any) -> bool:
    """Return True strictly when the target user's primary role is ``creator``."""
    if target_user is None:
        return False
    raw_role = getattr(target_user, "role", None)
    return str(raw_role or "").strip().lower() == "creator"


def pluralize_ru_days(count: int) -> str:
    """Return correct Russian noun form for days count."""
    n = abs(int(count))
    mod10 = n % 10
    mod100 = n % 100
    if 11 <= mod100 <= 14:
        return "дней"
    if mod10 == 1:
        return "день"
    if 2 <= mod10 <= 4:
        return "дня"
    return "дней"


def normalize_telegram_handle(raw: Any) -> str:
    """Normalize a Telegram username/link to a bare handle without leading ``@``.

    Examples:
        ``"@@eohada"`` -> ``"eohada"``
        ``"https://t.me/eohada"`` -> ``"eohada"``
        ``"123456789"`` -> ``""`` (purely numeric IDs are not usernames)
    """
    if raw is None:
        return ""
    value = str(raw).strip()
    if not value:
        return ""
    value = _TG_PREFIX_RE.sub("", value)
    value = value.split("?", 1)[0].split("#", 1)[0].split("/", 1)[0]
    value = value.lstrip("@").strip()
    if not value or value.isdigit():
        return ""
    cleaned = _TG_HANDLE_CLEAN_RE.sub("", value)
    return cleaned if cleaned and not cleaned.isdigit() else ""


def _resolve_zoneinfo(tz_name: str | None) -> tuple[Any, str]:
    candidate = (tz_name or "").strip() or CREATOR_DEFAULT_TIMEZONE
    for name in (candidate, CREATOR_DEFAULT_TIMEZONE):
        try:
            return ZoneInfo(name), name
        except (ZoneInfoNotFoundError, Exception):
            continue
    return timezone(timedelta(hours=7)), CREATOR_DEFAULT_TIMEZONE


def get_creator_streak(
    today_local: date | None = None,
    tz_name: str = CREATOR_DEFAULT_TIMEZONE,
) -> dict[str, Any]:
    """Compute the continuous creation streak since 1 September 2025.

    On 2026-12-30 this evaluates to 486 days, incrementing automatically by +1 each day.
    """
    tz_obj, effective_tz = _resolve_zoneinfo(tz_name)
    if today_local is None:
        today_local = datetime.now(tz_obj).date()
    days = max(1, (today_local - CREATOR_ORIGIN_DATE).days + 1)
    word = pluralize_ru_days(days)
    return {
        "days": days,
        "word": word,
        "label": f"{days} {word}",
        "short_label": f"{days} дн.",
        "since_label": "с 1 сентября 2025",
        "since_short": "01.09.2025",
        "today_iso": today_local.isoformat(),
        "timezone": effective_tz,
    }


def format_spaced_int(value: int) -> str:
    """Format an integer with thin/regular spaces as thousands separators (``15 385``)."""
    return f"{int(value):,}".replace(",", " ")


def _format_tasks_short_badge(count: int) -> str:
    if count >= 1000:
        return f"{count // 1000}k+ задач"
    if count > 0:
        return f"{format_spaced_int(count)} задач"
    return "Банк знаний"


def _get_platform_task_count(override: int | None = None) -> int:
    if override is not None:
        return max(0, int(override))
    now_mono = time.monotonic()
    cached = _TASK_COUNT_CACHE.get("value")
    cached_ts = float(_TASK_COUNT_CACHE.get("ts") or 0.0)
    if cached is not None and (now_mono - cached_ts) < _TASK_COUNT_TTL_SECONDS:
        return int(cached)
    try:
        from core.db_models import Tasks

        count = int(Tasks.query.count())
        _TASK_COUNT_CACHE["value"] = count
        _TASK_COUNT_CACHE["ts"] = now_mono
        return count
    except Exception:
        logger.debug("creator_showcase: unable to query Tasks count", exc_info=True)
        try:
            from app.models import db

            db.session.rollback()
        except Exception:
            pass
        return int(cached or 0)


def _extract_creator_tg_handle(target_user: Any) -> str:
    profile = getattr(target_user, "profile", None)
    candidates = (
        getattr(target_user, "telegram_username", None),
        getattr(target_user, "telegram_link", None),
        getattr(profile, "telegram_id", None) if profile else None,
    )
    for raw in candidates:
        handle = normalize_telegram_handle(raw)
        if handle:
            return handle
    return ""


def _resolve_app_version(override: str | None = None) -> str:
    if override:
        return str(override).strip().lstrip("v")
    try:
        from app.qa.sandbox_mode import get_app_version

        return get_app_version()
    except Exception:
        return "3.36.0"


def build_creator_showcase_context(
    target_user: Any,
    viewer_user: Any = None,
    *,
    now_date: date | None = None,
    task_count: int | None = None,
    app_version: str | None = None,
) -> dict[str, Any] | None:
    """Build the complete Creator Edition context dict, or ``None`` for non-creators."""
    if not is_creator_target(target_user):
        return None

    viewer_is_auth = bool(viewer_user is not None and getattr(viewer_user, "is_authenticated", False))
    viewer_id = getattr(viewer_user, "id", None) if viewer_is_auth else None
    target_id = getattr(target_user, "id", None)
    is_self = bool(viewer_is_auth and viewer_id is not None and viewer_id == target_id)

    profile = getattr(target_user, "profile", None)
    raw_tz = getattr(target_user, "timezone_iana", None) or (
        getattr(profile, "timezone", None) if profile else None
    )
    # Streak uses profile timezone if configured, falling back to Asia/Tomsk (UTC+7).
    streak_tz_obj, streak_tz_name = _resolve_zoneinfo(raw_tz or CREATOR_DEFAULT_TIMEZONE)
    tomsk_tz_obj, tomsk_tz_name = _resolve_zoneinfo(CREATOR_DEFAULT_TIMEZONE)

    now_tomsk = datetime.now(tomsk_tz_obj)
    now_streak_date = now_date if now_date is not None else datetime.now(streak_tz_obj).date()
    streak = get_creator_streak(today_local=now_streak_date, tz_name=streak_tz_name)

    resolved_tasks = _get_platform_task_count(override=task_count)
    tasks_display = f"{format_spaced_int(resolved_tasks)}+" if resolved_tasks > 0 else "0"
    version_str = _resolve_app_version(override=app_version)

    tg_handle = _extract_creator_tg_handle(target_user)
    is_tg_linked = bool(
        (profile and getattr(profile, "telegram_chat_id", None))
        or getattr(target_user, "telegram_chat_id", None)
        or getattr(target_user, "telegram_id", None)
    )

    display_name = (
        getattr(target_user, "full_name", None)
        or getattr(target_user, "username", None)
        or "Создатель"
    )
    handle = str(getattr(target_user, "username", None) or "creator").lstrip("@")
    bio = (
        getattr(target_user, "about_me", None)
        or getattr(target_user, "custom_status", None)
        or "Создаю BooStudy из Сибири — чтобы каждая задача, урок и строчка кода ощущались как полёт в открытый космос."
    )
    avatar_url = (
        getattr(target_user, "avatar_url", None)
        or (getattr(profile, "avatar_url", None) if profile else None)
        or "/static/images/default-avatar.svg"
    )
    github_link = (getattr(target_user, "github_link", None) or "").strip()

    stat_cards = [
        {
            "id": "streak",
            "kicker": "Серия созидания",
            "value": str(streak["days"]),
            "unit": streak["word"],
            "subtitle": f"Непрерывный импульс с {streak['since_short']}",
            "accent": "cyan",
            "icon_key": "flame",
        },
        {
            "id": "tasks",
            "kicker": "Вселенная задач",
            "value": tasks_display,
            "unit": "",
            "subtitle": "В банке знаний BooStudy",
            "accent": "indigo",
            "icon_key": "database",
        },
        {
            "id": "core",
            "kicker": "Доступ к ядру",
            "value": "ROOT · ∞",
            "unit": "",
            "subtitle": f"Версия ядра v{version_str} · Все системы онлайн",
            "accent": "violet",
            "icon_key": "shield",
        },
        {
            "id": "orbit",
            "kicker": "Сибирская орбита",
            "value": now_tomsk.strftime("%H:%M:%S"),
            "unit": "",
            "subtitle": f"{tomsk_tz_name} · Командный центр",
            "accent": "frost",
            "icon_key": "orbit",
            "is_live_clock": True,
            "timezone": tomsk_tz_name,
        },
    ]

    achievements = [
        {
            "id": "architect-of-worlds",
            "title": "Архитектор Миров",
            "rarity": "ORIGIN",
            "rarity_label": "ORIGIN",
            "short_desc": "Спроектировал и запустил экосистему BooStudy с первой строчки кода",
            "lore": (
                "Первая строка архитектуры, первые шаблоны, живые уроки и банк задач — "
                "всё собрано в единую орбитальную экосистему BooStudy. "
                "Точка отсчёта: 1 сентября 2025 года."
            ),
            "icon_key": "planet",
            "date_label": "01.09.2025",
            "accent": "cyan",
        },
        {
            "id": "lord-of-code",
            "title": "Повелитель Кода",
            "rarity": "SINGULARITY",
            "rarity_label": "SINGULARITY",
            "short_desc": "Встроил собственный Python-движок, Черепаху, трассировщик и BooStudy OS",
            "lore": (
                "Интерактивная среда прямо внутри урока: выполнение Python, визуальная Черепаха, "
                "пошаговый трассировщик и многооконный BooStudy OS — без сторонних костылей "
                "и лишних переключений между вкладками."
            ),
            "icon_key": "terminal",
            "date_label": "Core Engine",
            "accent": "indigo",
        },
        {
            "id": "eternal-winter-siberia",
            "title": "Вечная Зима Сибири",
            "rarity": "FROST",
            "rarity_label": "FROST",
            "short_desc": "Выкатывает космические релизы из Томска, пока остальные видят сны",
            "lore": (
                "Когда за окном сибирская метель и тишина ночного Томска (Asia/Tomsk, UTC+7), "
                "на prod-01 уходят сине-зелёные релизы с нулевым простоем и кристальной точностью."
            ),
            "icon_key": "snowflake",
            "date_label": tomsk_tz_name,
            "accent": "frost",
        },
        {
            "id": "keeper-of-time",
            "title": "Хранитель Времени",
            "rarity": "MYTHIC",
            "rarity_label": "MYTHIC",
            "short_desc": "Держит непрерывную серию созидания с 1 сентября 2025 года",
            "lore": (
                f"Каждый новый день увеличивает счётчик созидания ровно на +1. "
                f"На сегодня импульс составляет {streak['label']} — с {streak['since_label']}."
            ),
            "icon_key": "hourglass",
            "date_label": streak["short_label"],
            "accent": "violet",
        },
        {
            "id": "creator-of-knowledge",
            "title": "Творец Знаний",
            "rarity": "COSMIC",
            "rarity_label": "COSMIC",
            "short_desc": "Объединил тысячи задач ЕГЭ/ОГЭ, теорию и живые уроки в одном пространстве",
            "lore": (
                f"В банке знаний BooStudy собрано {format_spaced_int(resolved_tasks)} задач, "
                "интерактивная теория, тренажёры и рабочие пространства учеников и преподавателей."
            ),
            "icon_key": "constellation",
            "date_label": _format_tasks_short_badge(resolved_tasks),
            "accent": "sky",
        },
        {
            "id": "zero-impossible",
            "title": "Ноль Невозможного",
            "rarity": "LEGEND",
            "rarity_label": "LEGEND",
            "short_desc": "Доказал, что учебная платформа может ощущаться как произведение искусства",
            "lore": (
                "Образовательный софт не обязан быть скучной таблицей. "
                "Эстетика, скорость, забота о деталях и характер Бу делают обучение "
                "по-настоящему запоминающимся."
            ),
            "icon_key": "crown",
            "date_label": "LVL 777",
            "accent": "aurora",
        },
    ]

    return {
        "enabled": True,
        "is_self": is_self,
        "display_name": display_name,
        "handle": handle,
        "avatar_url": avatar_url,
        "bio": bio,
        "email": getattr(target_user, "email", None) if is_self else None,
        "github_link": github_link,
        "tg_handle": tg_handle,
        "tg_display": f"@{tg_handle}" if tg_handle else "",
        "tg_url": f"https://t.me/{tg_handle}" if tg_handle else "",
        "is_tg_linked": is_tg_linked,
        "show_owner_actions": is_self,
        "show_telegram_panel": is_self,
        "role_badge": "СОЗДАТЕЛЬ ПЛАТФОРМЫ",
        "level": 777,
        "rank_title": "Архитектор Вселенной",
        "rank_badge": "УРОВЕНЬ 777 · СОЗДАТЕЛЬ ПЛАТФОРМЫ",
        "xp_display": "∞ / ∞ XP",
        "progress_pct": 100,
        "status_description": (
            "Исключительный уровень доступа и созидания. Все контуры платформы, "
            "архитектура релизов и орбитальные модули BooStudy находятся под личным управлением."
        ),
        "status_tags": ["Ядро BooStudy", "Ступень ∞", "Frost Cosmos"],
        "streak": streak,
        "task_count": resolved_tasks,
        "tasks_display": tasks_display,
        "app_version": version_str,
        "tomsk_timezone": tomsk_tz_name,
        "tomsk_time_initial": now_tomsk.strftime("%H:%M:%S"),
        "stat_cards": stat_cards,
        "achievements": achievements,
        "motto": "Строить с холодной головой сибирской зимы и масштабом открытого космоса.",
    }
