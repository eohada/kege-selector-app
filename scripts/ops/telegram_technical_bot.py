#!/usr/bin/env python3
"""Read-only, owner-allowlisted ORISTERA Telegram diagnostics bot."""

from __future__ import annotations

import json
import logging
import os
import random
import tempfile
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


API_ROOT = os.environ.get("ORISTERA_OPS_API", "http://127.0.0.1:8765/api/v1").rstrip("/")
HEALTH_HOST = os.environ.get("ORISTERA_BOT_HEALTH_BIND", "127.0.0.1")
HEALTH_PORT = int(os.environ.get("ORISTERA_BOT_HEALTH_PORT", "8766"))
STATE_FILE = Path(os.environ.get("ORISTERA_BOT_STATE", "/var/lib/oristera-ops-bot/state.json"))
POLL_TIMEOUT = 30
REQUEST_TIMEOUT = 40
RATE_LIMIT_SECONDS = 5
MAX_RECENT_UPDATES = 2000
MAX_REPLY_LENGTH = 4000
LOGGER = logging.getLogger("oristera_technical_bot")

COMMANDS = {
    "/status": ("summary", "Состояние системы"),
    "/servers": ("servers", "Серверы и ресурсы"),
    "/services": ("services", "Состояние сервисов"),
    "/backups": ("backups", "Свежесть резервных копий"),
    "/queues": ("queues", "Очереди фоновых задач"),
    "/livekit": ("livekit", "Комнаты LiveKit"),
    "/telegram": ("telegram", "Состояние Telegram-доставки"),
}


class BotRequestError(RuntimeError):
    """A safe request failure; never carries a URL, response body, or token."""


class RetryAfter(BotRequestError):
    def __init__(self, seconds: int) -> None:
        super().__init__("remote service requested a retry delay")
        self.seconds = max(1, min(int(seconds), 3600))


def read_credential(name: str) -> bytes:
    directory = os.environ.get("CREDENTIALS_DIRECTORY")
    if not directory:
        raise RuntimeError("systemd credentials are unavailable")
    value = (Path(directory) / name).read_bytes().strip()
    if not value:
        raise RuntimeError("required credential is empty")
    return value


def read_owner_ids(path: Path) -> set[int]:
    values = {int(line.strip()) for line in path.read_text(encoding="utf-8").splitlines()
              if line.strip() and not line.lstrip().startswith("#")}
    if not values or any(value <= 0 for value in values):
        raise RuntimeError("a non-empty numeric owner allowlist is required")
    return values


def log_event(event: str, **fields: Any) -> None:
    # Only fixed event names and bounded numeric metadata are ever emitted.
    safe = {key: value for key, value in fields.items()
            if key in {"delay_seconds", "error_type"} and isinstance(value, (str, int))}
    LOGGER.info(json.dumps({"event": event, **safe}, separators=(",", ":")))


def request_json(url: str, *, payload: dict[str, Any] | None = None,
                 bearer: bytes | None = None) -> dict[str, Any] | list[Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if bearer is not None:
        headers["Authorization"] = b"Bearer " + bearer
    request = Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            raw = response.read(256 * 1024)
    except HTTPError as exc:
        try:
            body = json.loads(exc.read(32 * 1024))
            delay = body.get("parameters", {}).get("retry_after")
        except (json.JSONDecodeError, AttributeError, OSError):
            delay = None
        if delay:
            raise RetryAfter(delay) from None
        raise BotRequestError("remote HTTP request failed") from None
    except (OSError, URLError, TimeoutError):
        raise BotRequestError("remote request failed") from None
    try:
        result = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise BotRequestError("remote response was invalid") from None
    if not isinstance(result, (dict, list)):
        raise BotRequestError("remote response had an unexpected shape")
    return result


def compact_status(resource: str, value: Any) -> str:
    """Render a bounded, allowlisted view without arbitrary payloads."""
    if resource == "summary" and isinstance(value, dict):
        reasons = value.get("status_reasons") or []
        lines = [f"ORISTERA: {value.get('status', 'UNKNOWN')}",
                 f"Обновлено: {value.get('updated_at') or 'неизвестно'}"]
        lines.extend(f"• {str(item)[:240]}" for item in reasons[:5])
        return "\n".join(lines)
    if resource == "servers" and isinstance(value, list):
        lines = []
        for item in value[:4]:
            server = item.get("metrics") or {}
            resources = item.get("resources") or {}
            memory = resources.get("memory") or {}
            lines.append(f"{item.get('id', 'server')}: {item.get('status', 'UNKNOWN')}; "
                         f"CPU={server.get('cpu_count', '?')}; "
                         f"RAM available={memory.get('available_bytes', '?')} bytes")
        return "\n".join(lines) or "Нет данных о серверах."
    if resource == "services" and isinstance(value, dict):
        rows = []
        for name, item in sorted(value.items()):
            status = item.get("status", "UNKNOWN") if isinstance(item, dict) else "UNKNOWN"
            rows.append(f"{name}: {status}")
        return "\n".join(rows[:30]) or "Нет данных о сервисах."
    if resource == "backups" and isinstance(value, dict):
        return (f"Резервирование: {value.get('status', 'UNKNOWN')}\n"
                f"Последний набор: {value.get('latest_backup_id', 'неизвестно')}\n"
                f"Возраст: {value.get('age_seconds', 'неизвестно')} сек.\n"
                f"Integrity: {value.get('local_integrity_marker_present', 'UNKNOWN')}\n"
                f"Drive: {value.get('backup_check_status', 'UNKNOWN')}")
    if resource == "queues" and isinstance(value, dict):
        depths = value.get("depths") or {}
        return (f"Очереди: {value.get('status', 'UNKNOWN')}\n"
                f"Ready={depths.get('ready', 'UNKNOWN')}; "
                f"unacked={depths.get('unacked', 'UNKNOWN')}; "
                f"pending={value.get('pending_count', 'UNKNOWN')}")
    if resource == "livekit" and isinstance(value, dict):
        return (f"LiveKit: {value.get('status', 'UNKNOWN')}\n"
                f"Активных комнат: {value.get('active_rooms', 'UNKNOWN')}\n"
                f"Последний relay E2E: {value.get('last_relay_e2e_test_date', 'неизвестно')}")
    if resource == "telegram" and isinstance(value, dict):
        delivery = value.get("delivery_outbox") or {}
        return (f"Poller: {value.get('status', 'UNKNOWN')}\n"
                f"Доставка: {value.get('delivery_status', 'UNKNOWN')}\n"
                f"Dispatch enabled: {value.get('delivery_dispatch_enabled', 'UNKNOWN')}\n"
                f"Pending due={delivery.get('pending_due', 'UNKNOWN')}; "
                f"failed 24h={delivery.get('failed_last_24h', 'UNKNOWN')}")
    return "Нет доступных данных для этой команды."


class TechnicalBot:
    def __init__(self, bot_token: bytes, api_token: bytes, owner_ids: set[int],
                 state_file: Path, telegram_call: Callable[[str, dict[str, Any]], Any] | None = None,
                 api_get: Callable[[str], Any] | None = None,
                 clock: Callable[[], float] = time.time,
                 sleeper: Callable[[float], None] = time.sleep) -> None:
        if not bot_token or not api_token or not owner_ids:
            raise ValueError("bot credentials and owner allowlist are required")
        self._bot_token = bot_token
        self._api_token = api_token
        self._owner_ids = set(owner_ids)
        self._state_file = state_file
        self._telegram_call = telegram_call or self._call_telegram
        self._api_get = api_get or self._call_operations_api
        self._clock = clock
        self._sleep = sleeper
        self._state = self._load_state()
        self._last_poll_ok = 0.0
        self._halt = threading.Event()

    def _load_state(self) -> dict[str, Any]:
        try:
            value = json.loads(self._state_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"offset": None, "recent_update_ids": [], "last_reply_by_owner": {}}
        except json.JSONDecodeError:
            log_event("state_file_invalid")
            raise RuntimeError("state file is invalid; refusing to reset the Telegram cursor") from None
        if not isinstance(value, dict):
            log_event("state_file_invalid")
            raise RuntimeError("state file has an invalid shape; refusing to reset the Telegram cursor")
        return value

    def _save_state(self) -> None:
        self._state_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".state.", dir=self._state_file.parent)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(self._state, handle, separators=(",", ":"), sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(name, self._state_file)
            os.chmod(self._state_file, 0o600)
        finally:
            try:
                os.unlink(name)
            except FileNotFoundError:
                pass

    def _call_telegram(self, method: str, payload: dict[str, Any]) -> Any:
        url = f"https://api.telegram.org/bot{self._bot_token.decode('utf-8')}/{method}"
        result = request_json(url, payload=payload)
        if isinstance(result, dict) and result.get("ok") is False:
            delay = (result.get("parameters") or {}).get("retry_after")
            if delay:
                raise RetryAfter(delay)
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise BotRequestError("Telegram API rejected the request")
        return result.get("result")

    def _call_operations_api(self, resource: str) -> Any:
        url = f"{API_ROOT}/{quote(resource, safe='')}"
        result = request_json(url, bearer=self._api_token)
        return result

    def process_update(self, update: dict[str, Any]) -> bool:
        update_id = update.get("update_id")
        if not isinstance(update_id, int) or update_id < 0:
            return False
        recent = self._state.setdefault("recent_update_ids", [])
        if update_id in recent:
            self._state["offset"] = max(int(self._state.get("offset") or 0), update_id + 1)
            self._save_state()
            return False

        message = update.get("message") or {}
        sender = message.get("from") or {}
        chat = message.get("chat") or {}
        owner_id = sender.get("id")
        private_chat = chat.get("type") == "private" and chat.get("id") == owner_id
        text = message.get("text")
        reply: str | None = None
        if private_chat and isinstance(owner_id, int) and owner_id in self._owner_ids and isinstance(text, str):
            command = text.strip().split(maxsplit=1)[0].split("@", 1)[0].lower()
            now = self._clock()
            last_reply = float(self._state.setdefault("last_reply_by_owner", {}).get(str(owner_id), 0))
            if command in COMMANDS and now - last_reply >= RATE_LIMIT_SECONDS:
                resource, _ = COMMANDS[command]
                try:
                    reply = compact_status(resource, self._api_get(resource))
                except BotRequestError as exc:
                    log_event("operations_api_read_failed", error_type=type(exc).__name__)
                    reply = "Сервис диагностики временно недоступен. Повторите позже."
                self._state["last_reply_by_owner"][str(owner_id)] = now
                self._telegram_call("sendMessage", {
                    "chat_id": owner_id,
                    "text": reply[:MAX_REPLY_LENGTH],
                    "disable_web_page_preview": True,
                })

        recent.append(update_id)
        self._state["recent_update_ids"] = recent[-MAX_RECENT_UPDATES:]
        self._state["offset"] = max(int(self._state.get("offset") or 0), update_id + 1)
        self._save_state()
        return reply is not None

    def poll_once(self) -> int:
        offset = self._state.get("offset")
        payload: dict[str, Any] = {"timeout": POLL_TIMEOUT, "allowed_updates": ["message"]}
        if isinstance(offset, int):
            payload["offset"] = offset
        updates = self._telegram_call("getUpdates", payload)
        if not isinstance(updates, list):
            raise BotRequestError("Telegram returned an invalid update list")
        self._last_poll_ok = self._clock()
        processed = 0
        for update in updates:
            if isinstance(update, dict):
                self.process_update(update)
                processed += 1
        return processed

    def run(self) -> None:
        backoff = 1.0
        while not self._halt.is_set():
            try:
                self.poll_once()
                backoff = 1.0
            except RetryAfter as exc:
                log_event("telegram_retry_after", delay_seconds=exc.seconds)
                self._sleep(float(exc.seconds) + random.random())
            except BotRequestError as exc:
                log_event("request_failed", error_type=type(exc).__name__)
                self._sleep(backoff + random.random())
                backoff = min(backoff * 2.0, 60.0)

    def stop(self) -> None:
        self._halt.set()

    def health(self) -> dict[str, Any]:
        age = max(0.0, self._clock() - self._last_poll_ok) if self._last_poll_ok else None
        return {"status": "HEALTHY" if age is not None and age <= 90 else "DEGRADED",
                "last_successful_poll_age_seconds": int(age) if age is not None else None,
                "read_only": True}


def start_health_server(bot: TechnicalBot) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - standard library handler API
            if self.path != "/healthz":
                self.send_error(404)
                return
            body = json.dumps(bot.health(), separators=(",", ":")).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:  # noqa: N802 - standard library handler API
            self.send_error(405)

        def log_message(self, fmt: str, *args: Any) -> None:
            # Do not log request paths, headers, message text, or credentials.
            return

    server = ThreadingHTTPServer((HEALTH_HOST, HEALTH_PORT), Handler)
    thread = threading.Thread(target=server.serve_forever, name="bot-health", daemon=True)
    thread.start()
    return server


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    credentials = os.environ.get("CREDENTIALS_DIRECTORY")
    if not credentials:
        raise SystemExit("required systemd credentials are unavailable")
    credential_dir = Path(credentials)
    owners_path = credential_dir / "owner-ids"
    bot = TechnicalBot(
        read_credential("bot-token"),
        read_credential("ops-api-token"),
        read_owner_ids(owners_path),
        STATE_FILE,
    )
    health_server = start_health_server(bot)
    try:
        bot.run()
    finally:
        bot.stop()
        health_server.shutdown()
        health_server.server_close()


if __name__ == "__main__":
    main()
