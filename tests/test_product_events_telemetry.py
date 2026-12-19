"""Tests for non-blocking ORISTERA product & Telegram event telemetry."""
from __future__ import annotations

import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest
from flask import Flask, flash, jsonify

from app.telemetry import (
    create_aiogram_audit_middleware,
    emit_product_event,
    emit_telegram_event,
    flush_sync,
    normalize_actor_role,
    sanitize_payload,
)
from app.telemetry.flask_hooks import _rate_buckets, register_flask_telemetry


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    # Drain any leftover items before each test
    flush_sync(max_items=500)
    _rate_buckets.clear()
    monkeypatch.setenv("ORISTERA_EVENTS_TOKEN", "test_tok_123456")
    monkeypatch.setenv("ORISTERA_EVENTS_URL", "http://127.0.0.1:9/unreachable")
    monkeypatch.setenv("ORISTERA_EVENTS_ENV", "sandbox")
    yield
    flush_sync(max_items=500)
    _rate_buckets.clear()


def test_role_normalization():
    assert normalize_actor_role("creator") == "creator"
    assert normalize_actor_role("admin") == "admin"
    assert normalize_actor_role("chief_admin") == "admin"
    assert normalize_actor_role("tutor") == "tutor"
    assert normalize_actor_role("teacher") == "tutor"
    assert normalize_actor_role("student") == "student"
    assert normalize_actor_role("parent") == "parent"
    assert normalize_actor_role("guest") == "guest"
    assert normalize_actor_role("tester") == "guest"
    assert normalize_actor_role("designer") == "guest"
    assert normalize_actor_role("system") == "system"
    assert normalize_actor_role(None) == "guest"
    assert normalize_actor_role("") == "guest"


def test_secret_sanitizer_recursive():
    raw = {
        "password": "secret-password",
        "passwd": "pw",
        "token": "abc",
        "csrf_token": "csrf123",
        "authorization": "Bearer eyJ1234567890abcdef",
        "cookie": "session=xyz",
        "api_key": "k-123",
        "dsn": "postgresql://u:p@host:5432/db",
        "session_id": "s-999",
        "nested": {
            "secret": "top",
            "note": "ok with postgresql://user:pass@db:5432/prod and 123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ12345",
        },
        "lesson_id": 42,
    }
    cleaned = sanitize_payload(raw)
    assert cleaned["password"] == "[СКРЫТО]"
    assert cleaned["passwd"] == "[СКРЫТО]"
    assert cleaned["token"] == "[СКРЫТО]"
    assert cleaned["csrf_token"] == "[СКРЫТО]"
    assert cleaned["authorization"] == "[СКРЫТО]"
    assert cleaned["cookie"] == "[СКРЫТО]"
    assert cleaned["api_key"] == "[СКРЫТО]"
    assert cleaned["dsn"] == "[СКРЫТО]"
    assert cleaned["session_id"] == "[СКРЫТО]"
    assert cleaned["nested"]["secret"] == "[СКРЫТО]"
    assert "user:pass" not in cleaned["nested"]["note"]
    assert "ABCDEFGHIJKLMNOPQRSTUVWXYZ12345" not in cleaned["nested"]["note"]
    assert cleaned["lesson_id"] == 42


def test_disabled_when_token_empty(monkeypatch):
    monkeypatch.setenv("ORISTERA_EVENTS_TOKEN", "")
    assert emit_product_event(action="Should skip") is False
    assert emit_telegram_event(action="Should skip tg") is False


def test_unreachable_url_never_blocks_or_raises():
    t0 = time.monotonic()
    for i in range(5):
        ok = emit_product_event(action=f"Action {i}", actor_role="tutor", section="Расписание")
        assert ok is True
    elapsed = time.monotonic() - t0
    assert elapsed < 0.2, f"enqueue should be instant, took {elapsed:.3f}s"


def test_flask_hooks_hidden_json_flash_and_client_error(monkeypatch):
    captured: list[dict] = []

    def fake_enqueue(**kwargs):
        captured.append(kwargs)
        return True

    monkeypatch.setattr("app.telemetry.flask_hooks.emit_product_event", fake_enqueue)

    app = Flask(__name__)
    app.secret_key = "test-secret"
    register_flask_telemetry(app)

    @app.route("/api/schedule/create_lesson", methods=["POST"])
    def create_lesson():
        return jsonify({"ok": False, "error": "Конфликт времени с уроком #9"}), 200

    @app.route("/schedule/silent-success-false", methods=["POST"])
    def silent_false():
        return jsonify({"success": False, "message": "Не удалось сохранить"}), 200

    @app.route("/flash-fail", methods=["GET"])
    def flash_fail():
        flash("Ошибка доступа к задаче", "danger")
        return "ok", 200

    @app.route("/ready", methods=["GET"])
    def ready():
        return jsonify({"ok": True}), 200

    @app.route("/boom", methods=["GET"])
    def boom():
        raise RuntimeError("boom-test-error")

    client = app.test_client()

    # 1. Noise GET /ready -> ignored
    assert client.get("/ready").status_code == 200
    assert captured == []

    # 2. Bot probe 404 -> ignored
    assert client.get("/.env").status_code == 404
    assert client.get("/wp-login.php").status_code == 404
    assert captured == []

    # 3. Hidden JSON error at HTTP 200 (ok: false)
    r = client.post("/api/schedule/create_lesson", json={"lesson_date": "2026-12-21", "password": "pw"})
    assert r.status_code == 200
    assert r.get_json()["ok"] is False
    assert len(captured) == 1
    ev = captured[0]
    assert ev["status"] == "error"
    assert ev["section"] == "Расписание и уроки"
    assert ev["action"] == "Назначил урок в расписании"
    assert "Конфликт времени" in ev["error_summary"]
    assert ev["technical"]["params"]["password"] == "[СКРЫТО]"

    # 4. Hidden JSON error (success: false)
    r = client.post("/schedule/silent-success-false")
    assert r.status_code == 200
    assert captured[-1]["status"] == "error"
    assert "Не удалось сохранить" in captured[-1]["error_summary"]

    # 5. Hidden Flask flash error
    assert client.get("/flash-fail").status_code == 200
    assert captured[-1]["status"] == "error"
    assert "Ошибка доступа к задаче" in captured[-1]["error_summary"]

    # 6. Client JS/fetch error endpoint
    r = client.post(
        "/api/telemetry/client-error",
        json={
            "kind": "fetch_error",
            "page": "/schedule?week=1",
            "api_url": "/api/schedule/events",
            "status": 500,
            "message": "Server error token=123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ12345",
        },
    )
    assert r.status_code == 200
    ev = captured[-1]
    assert ev["status"] == "error"
    assert "Тихая ошибка API" in ev["action"]
    assert "ABCDEFGHIJKLMNOPQRSTUVWXYZ12345" not in ev["error_summary"]

    # 7. Rate limit (>20 client errors/min -> throttled 202)
    throttled = 0
    for i in range(25):
        rr = client.post("/api/telemetry/client-error", json={"kind": "js_error", "message": f"e{i}"})
        if rr.status_code == 202:
            throttled += 1
    assert throttled >= 5

    # 8. Unhandled Python exception captured cleanly
    r = client.get("/boom")
    assert r.status_code == 500
    assert captured[-1]["status"] == "error"
    assert captured[-1]["error_code"] == "RuntimeError"
    assert "boom-test-error" in captured[-1]["error_summary"]


def test_telegram_event_and_aiogram_middleware(monkeypatch):
    captured: list[dict] = []

    def fake_tg(**kwargs):
        captured.append(kwargs)
        return True

    monkeypatch.setattr("app.telemetry.telegram_events_bridge.emit_telegram_event", fake_tg)

    async def fake_role_resolver(tg_id: int):
        return ("student", "Иван П.")

    mw = create_aiogram_audit_middleware(role_resolver=fake_role_resolver)
    fake_cb = SimpleNamespace(
        callback_query=SimpleNamespace(
            from_user=SimpleNamespace(id=1001, first_name="Ivan", username="ivan"),
            data="homework:open:5",
        ),
        message=None,
        edited_message=None,
    )

    async def run():
        async def ok_handler(event, data):
            return "done"

        res = await mw(ok_handler, fake_cb, {})
        assert res == "done"

        async def fail_handler(event, data):
            raise ValueError("bad cb")

        with pytest.raises(ValueError):
            await mw(fail_handler, fake_cb, {})

    asyncio.run(run())
    assert len(captured) == 2
    assert captured[0]["actor_role"] == "student"
    assert captured[0]["actor_name"] == "Иван П."
    assert "homework:open:5" in captured[0]["action"]
    assert captured[1]["status"] == "error"
    assert captured[1]["error_code"] == "ValueError"


def test_real_batch_post_to_mock_receiver(monkeypatch):
    received: list[tuple[str, dict]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(ln).decode("utf-8"))
            received.append((self.headers.get("X-Events-Token") or "", body))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true,"accepted":2}')

        def log_message(self, fmt, *args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        monkeypatch.setenv("ORISTERA_EVENTS_URL", f"http://127.0.0.1:{port}/api/events/ingest")
        monkeypatch.setenv("ORISTERA_EVENTS_TOKEN", "live_secret_tok")
        assert emit_product_event(action="Тест платформы", actor_role="creator", section="Расписание")
        assert emit_telegram_event(action="Тест бота", actor_role="student", section="ТГ-бот")
        # Wait briefly for daemon batch worker or force flush
        deadline = time.monotonic() + 3.0
        while not received and time.monotonic() < deadline:
            time.sleep(0.1)
        if not received:
            flush_sync()
        assert received, "expected at least one POST batch"
        tok, payload = received[0]
        assert tok == "live_secret_tok"
        events = payload["events"]
        assert any(e["source"] == "platform" and e["actor_role"] == "creator" for e in events)
        assert any(e["source"] == "telegram_bot" and e["actor_role"] == "student" for e in events)
    finally:
        srv.shutdown()
        srv.server_close()
