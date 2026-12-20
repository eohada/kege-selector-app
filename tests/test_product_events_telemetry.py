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


def test_rich_lesson_lifecycle_and_context(monkeypatch):
    """Verify FIO+@login+#ID actor, before->after snapshots, Russian statuses, reasons, and zero raw endpoint names."""
    from datetime import datetime, timezone

    captured: list[dict] = []
    state = {
        "lesson": {
            "lesson_id": 899,
            "student_id": 106,
            "student_label": "Иван Петров (@ivan_p, #106)",
            "teacher_id": 5,
            "teacher_label": "Анна Сидорова (@anna_t, #5)",
            "lesson_date_raw": "2026-12-20T13:00:00+00:00",
            "lesson_date": "20 дек., 16:00",
            "duration": 60,
            "status": "planned",
            "subject": "Информатика",
            "topic": "Рекурсия",
            "lesson_type": "regular",
        },
        "student": {
            "student_id": 106,
            "user_id": 206,
            "label": "Иван Петров (@ivan_p, #106)",
            "name": "Иван Петров",
            "lessons_balance": 4,
            "target_score": 85,
            "diagnostic_level": "mid",
            "category": "ege",
        },
        "submission": {
            "submission_id": 55,
            "assignment_id": 12,
            "assignment_title": "Вариант ЕГЭ №3",
            "assignment_type": "ДЗ",
            "deadline": "22 дек., 23:59",
            "student_id": 106,
            "student_label": "Иван Петров (@ivan_p, #106)",
            "status": "SUBMITTED",
            "total_score": None,
            "max_score": 10,
            "percentage": None,
            "teacher_feedback": "",
        },
        "user": {
            "id": 206,
            "label": "Иван Петров (@ivan_p, #206)",
            "role": "student",
            "is_active": True,
            "first_name": "Иван",
            "last_name": "Петров",
        },
        "ticket": {
            "id": 17,
            "title": "Не открывается задача #14",
            "category": "bug",
            "status": "new",
        },
        "lesson_deleted": False,
    }

    def fake_capture(ids, path):
        snap = {}
        if "lesson_id" in ids and not state["lesson_deleted"]:
            snap["lesson"] = dict(state["lesson"])
        if "student_id" in ids:
            snap["student"] = dict(state["student"])
        if "submission_id" in ids:
            snap["submission"] = dict(state["submission"])
        if "user_id" in ids:
            snap["user"] = dict(state["user"])
        if ids.get("ticket_id"):
            snap["ticket"] = dict(state["ticket"])
        return snap

    monkeypatch.setattr("app.telemetry.flask_hooks._capture_snapshot", fake_capture)
    monkeypatch.setattr("app.telemetry.flask_hooks.emit_product_event", lambda **kw: captured.append(kw) or True)
    monkeypatch.setattr(
        "app.telemetry.flask_hooks._resolve_actor",
        lambda: ("creator", "1", "Егор Охада (@eohada, #1)"),
    )

    app = Flask(__name__)
    app.secret_key = "test-secret"
    register_flask_telemetry(app)

    @app.route("/schedule/create-lesson", methods=["POST"])
    def schedule_create_lesson():
        state["lesson_deleted"] = False
        state["lesson"]["lesson_date"] = "21 дек., 18:00"
        return jsonify({"ok": True, "lesson_id": 899}), 200

    @app.route("/schedule/api/lesson/<int:lesson_id>/reschedule", methods=["POST"])
    def schedule_reschedule_lesson(lesson_id: int):
        state["lesson"]["lesson_date"] = "22 дек., 19:00"
        return jsonify({"ok": True}), 200

    @app.route("/schedule/api/lesson/<int:lesson_id>/set-status", methods=["POST"])
    def schedule_set_status(lesson_id: int):
        state["lesson"]["status"] = "completed"
        return jsonify({"ok": True}), 200

    @app.route("/schedule/api/lesson/<int:lesson_id>/delete", methods=["POST"])
    def schedule_delete_lesson(lesson_id: int):
        state["lesson_deleted"] = True
        return jsonify({"ok": True}), 200

    @app.route("/api/user/<int:user_id>/lessons-remaining", methods=["POST"])
    def api_update_lessons_remaining(user_id: int):
        state["student"]["lessons_balance"] = 8
        return jsonify({"ok": True}), 200

    @app.route("/submissions/<int:submission_id>/grade", methods=["POST"])
    def submission_grade_save(submission_id: int):
        state["submission"]["status"] = "CHECKED"
        state["submission"]["total_score"] = 9
        return jsonify({"ok": True}), 200

    @app.route("/api/admin/users/<int:user_id>", methods=["PUT"])
    def api_users_update(user_id: int):
        state["user"]["role"] = "tutor"
        return jsonify({"ok": True}), 200

    @app.route("/support/ticket/<int:ticket_id>/update", methods=["POST"])
    def support_ticket_update(ticket_id: int):
        state["ticket"]["status"] = "resolved"
        return jsonify({"ok": True}), 200

    @app.route("/some/custom/endpoint", methods=["POST"])
    def weird_internal_fn_name():
        return jsonify({"ok": True}), 200

    client = app.test_client()

    # 1. Create lesson
    assert client.post(
        "/schedule/create-lesson",
        json={"student_id": 106, "lesson_date": "2026-12-21T15:00:00Z", "duration": 60, "subject": "Информатика", "topic": "Рекурсия"},
    ).status_code == 200
    ev = captured[-1]
    assert ev["actor_name"] == "Егор Охада (@eohada, #1)"
    assert ev["action"] == "Назначил урок в расписании"
    assert "Иван Петров (@ivan_p, #106)" in ev["target"]
    assert "21 дек., 18:00 (60 мин)" in ev["target"]
    assert "Информатика" in ev["target"]
    assert "Анна Сидорова (@anna_t, #5)" in ev["target"]

    # 2. Reschedule lesson (must NOT contain raw endpoint name!)
    assert client.post(
        "/schedule/api/lesson/899/reschedule",
        json={"new_date": "2026-12-22", "new_time": "19:00", "reason": "Ученик заболел"},
    ).status_code == 200
    ev = captured[-1]
    assert ev["action"] == "Перенёс урок в расписании"
    assert "schedule_reschedule_lesson" not in ev["action"]
    assert "Иван Петров (@ivan_p, #106)" in ev["target"]
    assert "Было: 21 дек., 18:00 → Стало: 22 дек., 19:00" in ev["target"]
    assert "Причина: Ученик заболел" in ev["target"]
    assert ev["technical"]["diff"]["lesson_date"]["after"] == "22 дек., 19:00"

    # 3. Set status (Russian translation planned -> completed)
    assert client.post(
        "/schedule/api/lesson/899/set-status",
        json={"status": "completed", "reason": "Урок прошёл отлично"},
    ).status_code == 200
    ev = captured[-1]
    assert ev["action"] == "Изменил статус урока"
    assert "Статус: Запланирован → Проведён" in ev["target"]
    assert "Причина: Урок прошёл отлично" in ev["target"]

    # 4. Delete lesson (before-snapshot preserves deleted lesson context!)
    assert client.post(
        "/schedule/api/lesson/899/delete",
        json={"reason": "Дубль в расписании"},
    ).status_code == 200
    ev = captured[-1]
    assert ev["action"] == "Удалил урок из расписания"
    assert "Иван Петров (@ivan_p, #106)" in ev["target"]
    assert "Был назначен на 22 дек., 19:00" in ev["target"]
    assert "Статус: Проведён" in ev["target"]
    assert "Причина: Дубль в расписании" in ev["target"]

    # 5. Balance update
    assert client.post(
        "/api/user/206/lessons-remaining",
        json={"student_id": 106, "delta": 4, "reason": "Оплата абонемента"},
    ).status_code == 200
    ev = captured[-1]
    assert "Баланс уроков: 4 → 8 (+4)" in ev["target"]
    assert "Оплата абонемента" in ev["target"]

    # 6. Submission grade
    assert client.post(
        "/submissions/55/grade",
        json={"total_score": 9, "teacher_feedback": "Отличное решение"},
    ).status_code == 200
    ev = captured[-1]
    assert "Вариант ЕГЭ №3" in ev["target"]
    assert "Сдано → Проверено" in ev["target"]
    assert "Балл: — → 9/10" in ev["target"]
    assert "Отличное решение" in ev["target"]

    # 7. User role change
    assert client.put("/api/admin/users/206", json={"role": "tutor"}).status_code == 200
    ev = captured[-1]
    assert "Роль: Ученик → Преподаватель" in ev["target"]

    # 8. Support ticket status change
    assert client.post("/support/ticket/17/update", json={"status": "resolved"}).status_code == 200
    ev = captured[-1]
    assert "Обращение #17" in ev["target"]
    assert "Новое → Решено" in ev["target"]

    # 9. Unknown endpoint must NOT leak raw function name and masks secrets
    assert client.post("/some/custom/endpoint", json={"note": "Тестовая заметка", "password": "secret"}).status_code == 200
    ev = captured[-1]
    assert "weird_internal_fn_name" not in ev["action"]
    assert "Тестовая заметка" in ev["target"]
    assert "secret" not in ev["target"]
    assert ev["technical"]["params"]["password"] == "[СКРЫТО]"


def test_actor_name_formatter_without_fio():
    from app.telemetry.flask_hooks import _format_user_label

    u = SimpleNamespace(id=42, username="eohada", profile=SimpleNamespace(first_name="", last_name=""))
    assert _format_user_label(u) == "@eohada (#42)"
    u2 = SimpleNamespace(id=42, username="eohada", profile=SimpleNamespace(first_name="Егор", last_name="Охада"))
    assert _format_user_label(u2) == "Егор Охада (@eohada, #42)"


def test_fmt_dt_ru_converts_to_asia_tomsk():
    from datetime import datetime, timezone
    from app.telemetry.flask_hooks import _fmt_dt_ru

    dt_utc = datetime(2026, 12, 20, 6, 0, tzinfo=timezone.utc)
    assert _fmt_dt_ru(dt_utc, "Asia/Tomsk") == "20 дек., 13:00"
    assert _fmt_dt_ru(dt_utc) == "20 дек., 13:00"  # default fallback is Asia/Tomsk
    assert _fmt_dt_ru("2026-12-20T06:00:00Z", "Asia/Tomsk") == "20 дек., 13:00"
    assert _fmt_dt_ru(datetime(2026, 12, 20, 6, 0), "Asia/Tomsk") == "20 дек., 13:00"
    assert _fmt_dt_ru(dt_utc, "Europe/Moscow") == "20 дек., 09:00"


def test_reschedule_reason_only_action_label(monkeypatch):
    captured: list[dict] = []
    same_lesson = {
        "lesson_id": 899,
        "student_id": 106,
        "student_label": "Иван Петров (@ivan_p, #106)",
        "teacher_id": 1,
        "teacher_label": "Егор Охада (@eohada, #1)",
        "lesson_date": "20 дек., 13:00",
        "duration": 60,
        "status": "planned",
        "subject": "Информатика",
        "topic": "Рекурсия",
    }
    monkeypatch.setattr("app.telemetry.flask_hooks._capture_snapshot", lambda ids, path: {"lesson": dict(same_lesson)})
    monkeypatch.setattr("app.telemetry.flask_hooks.emit_product_event", lambda **kw: captured.append(kw) or True)
    monkeypatch.setattr("app.telemetry.flask_hooks._resolve_actor", lambda: ("creator", "1", "Егор Охада (@eohada, #1)"))

    app = Flask(__name__)
    app.secret_key = "test-secret"
    register_flask_telemetry(app)

    @app.route("/schedule/api/lesson/<int:lesson_id>/reschedule", methods=["POST"])
    def schedule_reschedule_lesson(lesson_id: int):
        return jsonify({"ok": True}), 200

    client = app.test_client()
    r = client.post("/schedule/api/lesson/899/reschedule", json={"reason": "Попросили перенести на вечер"})
    assert r.status_code == 200
    assert len(captured) == 1
    ev = captured[0]
    assert ev["action"] == "Указал причину переноса урока"
    assert "Иван Петров (@ivan_p, #106)" in ev["target"]
    assert "20 дек., 13:00" in ev["target"]
    assert "Попросили перенести на вечер" in ev["target"]


def test_guest_404_dropped_but_auth_and_5xx_kept(monkeypatch):
    captured: list[dict] = []
    monkeypatch.setattr("app.telemetry.flask_hooks.emit_product_event", lambda **kw: captured.append(kw) or True)
    monkeypatch.setattr("app.telemetry.flask_hooks._resolve_actor", lambda: ("guest", "", "Гость"))

    app = Flask(__name__)
    app.secret_key = "test-secret"
    register_flask_telemetry(app)

    @app.route("/unauth")
    def unauth():
        return "nope", 401

    @app.route("/forbid")
    def forbid():
        return "no", 403

    @app.route("/err500")
    def err500():
        return "fail", 500

    client = app.test_client()
    assert client.get("/vendor/phpunit/src/Util/PHP/eval-stdin.php").status_code == 404
    assert client.get("/.well-known/security.txt").status_code == 404
    assert client.get("/random-scanner-probe").status_code == 404
    assert captured == []

    assert client.get("/unauth").status_code == 401
    assert client.get("/forbid").status_code == 403
    assert client.get("/err500").status_code == 500
    codes = [e["http_status"] for e in captured]
    assert codes == [401, 403, 500]


def test_task_workspace_human_labels_and_autosave_antispam(monkeypatch):
    from flask import request as flask_request
    import app.telemetry.flask_hooks as fh

    fh._autosave_last_ts.clear()
    captured: list[dict] = []
    monkeypatch.setattr("app.telemetry.flask_hooks.emit_product_event", lambda **kw: captured.append(kw) or True)
    monkeypatch.setattr("app.telemetry.flask_hooks._resolve_actor", lambda: ("student", "145", "Алина (@alina, #145)"))
    monkeypatch.setattr(
        "app.telemetry.flask_hooks._build_task_workspace_target",
        lambda **kw: "ДЗ: Вариант 5 · Задание 3 (№12, #11129)",
    )

    app = Flask(__name__)
    app.secret_key = "test-secret"
    register_flask_telemetry(app)

    @app.route("/task-workspace/")
    def workspace_page():
        return "ok", 200

    @app.route("/task-workspace/api/run", methods=["POST"])
    def workspace_run_api():
        return jsonify({"success": True}), 200

    @app.route("/task-workspace/api/code", methods=["POST"])
    def workspace_code_api():
        if (flask_request.get_json(silent=True) or {}).get("force_409"):
            return jsonify({"success": False, "error": "stale_revision"}), 409
        return jsonify({"success": True, "revision": 5}), 200

    @app.route("/task-workspace/api/save", methods=["POST"])
    def workspace_save_api():
        return jsonify({"success": True, "revision": 6}), 200

    @app.route("/task-workspace/api/board", methods=["POST"])
    def workspace_board_api():
        return jsonify({"success": True}), 200

    @app.route("/task-workspace/api/state", methods=["POST"])
    def workspace_state_api():
        return jsonify({"success": True}), 200

    client = app.test_client()

    # 1. Main open logged with human label; embedded=answer iframe open skipped
    assert client.get("/task-workspace/?context_type=submission_task&context_id=269&assignment_task_id=2177").status_code == 200
    assert client.get("/task-workspace/?context_type=submission_task&context_id=269&assignment_task_id=2177&embedded=answer").status_code == 200
    assert len(captured) == 1
    assert captured[0]["section"] == "Редактор задания"
    assert captured[0]["action"] == "Открыл(а) задание"
    assert captured[0]["target"] == "ДЗ: Вариант 5 · Задание 3 (№12, #11129)"

    # 2. Code run is always logged immediately (never throttled)
    assert client.post("/task-workspace/api/run", json={"context_type": "submission_task", "context_id": 269, "client_id": "11111111-2222-3333-4444-555555555555"}).status_code == 200
    assert len(captured) == 2
    assert captured[1]["action"] == "Запустил(а) код"
    assert "11111111" not in captured[1]["target"]

    # 3. Autosave anti-spam: first HTTP 200 logs, next repeats within 5 min are suppressed
    assert client.post("/task-workspace/api/code", json={"context_type": "submission_task", "context_id": 269, "client_id": "uuid-abc"}).status_code == 200
    assert client.post("/task-workspace/api/code", json={"context_type": "submission_task", "context_id": 269, "client_id": "uuid-abc"}).status_code == 200
    assert client.post("/task-workspace/api/save", json={"context_type": "submission_task", "context_id": 269, "client_id": "uuid-abc"}).status_code == 200
    assert client.post("/task-workspace/api/board", json={"context_type": "submission_task", "context_id": 269}).status_code == 200
    assert client.post("/task-workspace/api/state", json={"context_type": "submission_task", "context_id": 269}).status_code == 200
    assert len(captured) == 3
    assert captured[2]["action"] == "Сохранил(а) решение"
    assert "uuid-abc" not in captured[2]["target"]

    # 4. Different context_id is allowed immediately
    assert client.post("/task-workspace/api/board", json={"context_type": "submission_task", "context_id": 270}).status_code == 200
    assert len(captured) == 4
    assert captured[3]["action"] == "Сохранил(а) доску"

    # 5. Errors (HTTP 409) bypass throttling and are always recorded!
    assert client.post("/task-workspace/api/code", json={"context_type": "submission_task", "context_id": 269, "force_409": True}).status_code == 409
    assert len(captured) == 5
    assert captured[4]["http_status"] == 409
    assert captured[4]["status"] == "warning"

    # 6. Fallback summary must never leak raw client_id UUID / context_type
    from app.telemetry.flask_hooks import _summarize_safe_payload

    summary = _summarize_safe_payload({
        "client_id": "11111111-2222-3333-4444-555555555555",
        "context_type": "submission_task",
        "context_id": 269,
        "assignment_task_id": 2177,
        "revision": 4,
    })
    assert summary == ""

    # 7. After 5 minutes (300s), next autosave is logged again
    assert fh._should_throttle_workspace_autosave("145", 999, now=1000.0) is False
    assert fh._should_throttle_workspace_autosave("145", 999, now=1100.0) is True
    assert fh._should_throttle_workspace_autosave("145", 999, now=1301.0) is False


def test_task_workspace_save_code_revision_sync_and_real_conflict(monkeypatch):
    """Alternating api/code and api/save with synced revision yields zero 409s;
    a stale second tab still gets rejected with ValueError (409)."""
    from types import SimpleNamespace
    import app.task_workspace.service as svc

    state = {"files": {"main.py": ""}, "open_tabs": ["main.py"], "active_file": "main.py", "revision": 1}

    monkeypatch.setattr(svc, "load_workspace_multi_file_state", lambda ctx: dict(state))
    monkeypatch.setattr(svc, "save_workspace_trace", lambda *a, **kw: None)
    monkeypatch.setattr(svc, "save_workspace_version", lambda *a, **kw: None)

    def fake_cache(ctx, code, answer="", frames=None, **kw):
        state["revision"] = int(kw["revision"])
        state["files"] = dict(kw.get("files") or state["files"])

    monkeypatch.setattr(svc, "cache_workspace_snapshot", fake_cache)

    ctx = SimpleNamespace(
        context_type="lesson",
        context_id=10,
        task_id=11129,
        student_user_id=145,
        student_id=145,
        lesson_task_id=None,
        submission_id=None,
        assignment_task_id=None,
        answer_id=None,
        mmr_policy="always",
    )

    # Sequential alternating saves with synced revision (code -> save -> code -> save)
    rev = 1
    for i in range(4):
        rev = svc.save_workspace_code(ctx, f"# code {i}", revision=rev)
        assert rev == i + 2
    assert state["revision"] == 5

    # Stale second tab sending old revision MUST still be rejected (409 Conflict)
    with pytest.raises(ValueError, match="Stale revision 2 < current 5"):
        svc.save_workspace_code(ctx, "# stale tab", revision=2)


def test_activity_timer_duration_seconds_suppressed_and_asset_ver(monkeypatch):
    captured: list[dict] = []
    monkeypatch.setenv("BUILD_SHA", "abcdef1234567890")
    monkeypatch.setattr("app.telemetry.flask_hooks.emit_product_event", lambda **kw: captured.append(kw) or True)
    monkeypatch.setattr("app.telemetry.flask_hooks._resolve_actor", lambda: ("student", "145", "Алина (@alina, #145)"))

    app = Flask(__name__, static_folder="static")
    app.secret_key = "test-secret"
    register_flask_telemetry(app)

    @app.route("/api/activity/tick", methods=["POST"])
    def activity_tick():
        return jsonify({"ok": True}), 200

    @app.route("/api/activity/fail", methods=["POST"])
    def activity_fail():
        return jsonify({"ok": False}), 500

    client = app.test_client()
    assert client.post("/api/activity/tick", json={"duration_seconds": 60}).status_code == 200
    assert client.post("/api/activity/tick?duration_seconds=60", json={}).status_code == 200
    assert captured == []

    # Errors on timer endpoint MUST still be recorded
    assert client.post("/api/activity/fail", json={"duration_seconds": 60}).status_code == 500
    assert len(captured) == 1
    assert captured[0]["http_status"] == 500

    # asset_ver context helper includes BUILD_SHA prefix
    with app.app_context():
        ctx_fn = app.jinja_env.globals.get("asset_ver")
        if ctx_fn is None:
            for cp in app.template_context_processors[None]:
                res = cp()
                if "asset_ver" in res:
                    ctx_fn = res["asset_ver"]
                    break
        assert ctx_fn is not None
        ver = ctx_fn("js/oristera-client-telemetry.js")
        assert ver.startswith("abcdef12")




