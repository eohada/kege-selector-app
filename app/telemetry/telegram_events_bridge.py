"""Reusable bridge for connecting the user-facing Telegram bot (aiogram 3)
to ORISTERA Command Center product_events in ~5 lines of code.

Zero hard dependency on aiogram at import time.

Example hookup inside the user Telegram bot (once ready):

    from app.telemetry.telegram_events_bridge import create_aiogram_audit_middleware

    async def resolve_role(tg_user_id: int) -> tuple[str, str]:
        # Return (role, display_name) from your user DB/cache, e.g. ("student", "Иван П.")
        return ("student", "")

    dp.update.outer_middleware(
        create_aiogram_audit_middleware(role_resolver=resolve_role)
    )
"""
from __future__ import annotations

import inspect
import time
import traceback
from typing import Any, Awaitable, Callable

from app.telemetry.product_events import emit_telegram_event, normalize_actor_role


def _extract_update_info(update: Any) -> dict[str, Any]:
    """Safely extract user, action label, section and target from an aiogram Update-like object."""
    info: dict[str, Any] = {
        "tg_user_id": "",
        "tg_name": "",
        "section": "ТГ-бот",
        "action": "Событие бота",
        "target": "",
        "kind": "update",
        "callback_data": "",
    }
    try:
        cb = getattr(update, "callback_query", None)
        msg = getattr(update, "message", None)
        edited = getattr(update, "edited_message", None)

        if cb is not None:
            user = getattr(cb, "from_user", None)
            data = str(getattr(cb, "data", "") or "")
            info["kind"] = "callback_query"
            info["callback_data"] = data[:120]
            info["section"] = "ТГ-бот / Кнопка"
            info["action"] = f"Нажал кнопку ({data[:64]})" if data else "Нажал кнопку в боте"
            info["target"] = data[:120]
        elif msg is not None or edited is not None:
            obj = msg or edited
            user = getattr(obj, "from_user", None)
            text = str(getattr(obj, "text", "") or "").strip()
            info["kind"] = "message" if msg is not None else "edited_message"
            if text.startswith("/"):
                cmd = text.split()[0][:64]
                info["section"] = "ТГ-бот / Команда"
                info["action"] = f"Отправил команду {cmd}"
                info["target"] = cmd
            elif text:
                info["section"] = "ТГ-бот / Сообщение"
                info["action"] = "Отправил сообщение боту"
                # Never log raw user text (may contain personal data / passwords)
                info["target"] = f"текст ({len(text)} симв.)"
            elif getattr(obj, "document", None) or getattr(obj, "photo", None):
                info["section"] = "ТГ-бот / Файл"
                info["action"] = "Отправил вложение боту"
            else:
                info["section"] = "ТГ-бот / Сообщение"
                info["action"] = "Отправил событие боту"
        else:
            user = getattr(update, "from_user", None)

        if user is not None:
            info["tg_user_id"] = str(getattr(user, "id", "") or "")
            first = str(getattr(user, "first_name", "") or "").strip()
            username = str(getattr(user, "username", "") or "").strip()
            info["tg_name"] = first or (f"@{username}" if username else info["tg_user_id"])
    except Exception:
        pass
    return info


def record_aiogram_event(
    update: Any,
    *,
    role: str = "guest",
    display_name: str = "",
    duration_ms: int | None = None,
    error: BaseException | None = None,
    extra_technical: dict[str, Any] | None = None,
) -> bool:
    """Emit a single normalized event from a Telegram bot update (never raises)."""
    try:
        meta = _extract_update_info(update)
        actor_name = display_name or meta["tg_name"] or meta["tg_user_id"]
        status = "error" if error is not None else "ok"
        err_code = type(error).__name__ if error is not None else ""
        err_summary = str(error)[:400] if error is not None else ""
        technical: dict[str, Any] = {
            "update_kind": meta["kind"],
            "tg_user_id": meta["tg_user_id"],
        }
        if meta["callback_data"]:
            technical["callback_data"] = meta["callback_data"]
        if error is not None:
            technical["exception"] = type(error).__name__
            technical["traceback"] = "".join(
                traceback.format_exception(type(error), error, error.__traceback__, limit=8)
            )[:1200]
        if isinstance(extra_technical, dict):
            technical.update(extra_technical)
        return emit_telegram_event(
            action=meta["action"],
            actor_role=normalize_actor_role(role),
            actor_id=meta["tg_user_id"],
            actor_name=actor_name,
            section=meta["section"],
            target=meta["target"],
            status=status,
            duration_ms=duration_ms,
            error_code=err_code,
            error_summary=err_summary,
            technical=technical,
        )
    except Exception:
        return False


def create_aiogram_audit_middleware(
    *,
    role_resolver: Callable[[int], Any] | None = None,
    emit_ok_events: bool = True,
) -> Callable[..., Awaitable[Any]]:
    """Create an aiogram 3 outer middleware callable compatible with dp.update.outer_middleware(...).

    Works as either a plain async callable or aiogram BaseMiddleware subclass
    depending on how it is registered.
    """

    async def _resolve_role(tg_user_id_raw: str) -> tuple[str, str]:
        if role_resolver is None or not tg_user_id_raw:
            return ("guest", "")
        try:
            tg_id = int(tg_user_id_raw)
            res = role_resolver(tg_id)
            if inspect.isawaitable(res):
                res = await res
            if isinstance(res, tuple) and len(res) >= 2:
                return (str(res[0] or "guest"), str(res[1] or ""))
            if isinstance(res, str):
                return (res, "")
        except Exception:
            pass
        return ("guest", "")

    async def _middleware(
        handler: Callable[[Any, dict[str, Any]], Awaitable[Any]],
        event: Any,
        data: dict[str, Any],
    ) -> Any:
        started = time.monotonic()
        info = _extract_update_info(event)
        role, display_name = await _resolve_role(info["tg_user_id"])
        try:
            result = await handler(event, data)
            if emit_ok_events:
                dur = int((time.monotonic() - started) * 1000)
                record_aiogram_event(
                    event,
                    role=role,
                    display_name=display_name,
                    duration_ms=dur,
                )
            return result
        except Exception as exc:
            dur = int((time.monotonic() - started) * 1000)
            record_aiogram_event(
                event,
                role=role,
                display_name=display_name,
                duration_ms=dur,
                error=exc,
            )
            raise

    return _middleware
