from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any

import telegram_technical_bot as bot_module


def update(update_id: int, owner: int = 42, text: str = "/status",
           chat_type: str = "private", chat_id: int | None = None) -> dict[str, Any]:
    return {
        "update_id": update_id,
        "message": {
            "from": {"id": owner},
            "chat": {"id": owner if chat_id is None else chat_id, "type": chat_type},
            "text": text,
        },
    }


class TechnicalBotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.state = Path(self.temp.name) / "state.json"
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.api_calls: list[str] = []
        self.now = [100.0]
        self.api_result: Any = {"status": "DEGRADED", "updated_at": "2026-12-14T00:00:00Z",
                                "status_reasons": ["Sandbox Worker is in maintenance."]}
        self.bot = bot_module.TechnicalBot(
            b"fake-bot-token", b"fake-api-token", {42}, self.state,
            telegram_call=self.telegram_call,
            api_get=self.api_get,
            clock=lambda: self.now[0],
            sleeper=lambda _: None,
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def telegram_call(self, method: str, payload: dict[str, Any]) -> Any:
        self.calls.append((method, payload))
        if method == "getUpdates":
            return []
        return {"message_id": 1}

    def api_get(self, resource: str) -> Any:
        self.api_calls.append(resource)
        if isinstance(self.api_result, Exception):
            raise self.api_result
        return self.api_result

    def test_owner_status_reads_only_summary_and_sends_bounded_text(self) -> None:
        self.assertTrue(self.bot.process_update(update(1)))
        self.assertEqual(self.api_calls, ["summary"])
        self.assertEqual(self.calls[0][0], "sendMessage")
        self.assertEqual(self.calls[0][1]["chat_id"], 42)
        self.assertIn("ORISTERA: DEGRADED", self.calls[0][1]["text"])
        self.assertNotIn("fake-api-token", self.calls[0][1]["text"])
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)

    def test_non_owner_and_group_updates_are_ignored(self) -> None:
        self.assertFalse(self.bot.process_update(update(2, owner=7)))
        self.assertFalse(self.bot.process_update(update(3, owner=42, chat_type="group", chat_id=-42)))
        self.assertEqual(self.api_calls, [])
        self.assertEqual(self.calls, [])

    def test_update_deduplication_prevents_duplicate_reply(self) -> None:
        self.assertTrue(self.bot.process_update(update(4)))
        self.assertFalse(self.bot.process_update(update(4)))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.bot._state["offset"], 5)

    def test_owner_rate_limit_is_persisted(self) -> None:
        self.assertTrue(self.bot.process_update(update(5)))
        self.now[0] += 1
        self.assertFalse(self.bot.process_update(update(6, text="/backups")))
        self.assertEqual(self.api_calls, ["summary"])
        self.now[0] += bot_module.RATE_LIMIT_SECONDS
        self.assertTrue(self.bot.process_update(update(7, text="/backups")))
        self.assertEqual(self.api_calls, ["summary", "backups"])

    def test_api_failure_returns_generic_message_without_exception_details(self) -> None:
        self.api_result = bot_module.BotRequestError("sensitive response content")
        self.assertTrue(self.bot.process_update(update(8)))
        response = self.calls[-1][1]["text"]
        self.assertEqual(response, "Сервис диагностики временно недоступен. Повторите позже.")
        self.assertNotIn("sensitive", response)

    def test_polling_advances_offset_and_reports_loopback_health(self) -> None:
        self.bot._state["offset"] = 19
        self.assertEqual(self.bot.poll_once(), 0)
        self.assertEqual(self.calls[-1][0], "getUpdates")
        self.assertEqual(self.calls[-1][1]["offset"], 19)
        self.assertEqual(self.bot.health(), {
            "status": "HEALTHY", "last_successful_poll_age_seconds": 0, "read_only": True})

    def test_empty_owner_allowlist_is_rejected(self) -> None:
        owners = Path(self.temp.name) / "owners.txt"
        owners.write_text("# no configured owner\n", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            bot_module.read_owner_ids(owners)

    def test_corrupt_state_is_preserved_instead_of_resetting_offset(self) -> None:
        self.state.write_text("not-json", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            bot_module.TechnicalBot(b"fake-bot-token", b"fake-api-token", {42}, self.state)
        self.assertEqual(self.state.read_text(encoding="utf-8"), "not-json")


if __name__ == "__main__":
    unittest.main()
