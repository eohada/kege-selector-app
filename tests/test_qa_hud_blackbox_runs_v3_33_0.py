"""Tests for QA Platform v3.33.0:
- 1-to-1 Virtual Telegram parity (HTML tags, parse_mode, reply_markup, raw_payload)
- Overdue homework edge case (ДЗ #4 deadline guaranteed in past, is_late=True)
- Test Runs CRUD, verdict recording, progress & readiness calculation
- Rich Bug Reports with Blackbox (secret masking) + screenshot + lifecycle + Fix Prompt Markdown
- QA Bridge sync (Sandbox <-> Prod)
- Strict prod isolation (regular student HTML never loads qa-blackbox.js / qa-hud.js / qa-xray.js)
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from werkzeug.security import generate_password_hash

from core.db_models import (
    Assignment,
    BugReport,
    QATestRun,
    Submission,
    TestCase,
    TestStep,
    User,
    db,
)
from app.qa.sandbox_mode import (
    clear_sandbox_tg_messages,
    get_app_version,
    list_sandbox_tg_messages,
    sign_bridge_request,
)
from app.qa.sandbox_scenarios import create_homework_edge_cases_scenario
from app.qa.schema import ensure_qa_v333_schema

ROOT = Path(__file__).resolve().parents[1]


def _make_app(tmp_path, monkeypatch, *, sandbox: bool):
    monkeypatch.setenv("SANDBOX_MODE", "1" if sandbox else "0")
    monkeypatch.setenv("IS_SANDBOX", "1" if sandbox else "0")
    monkeypatch.setenv("ENVIRONMENT", "local")
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("QA_BRIDGE_SECRET", "test-bridge-v333-secret")
    db_file = tmp_path / ("sb_v333.sqlite3" if sandbox else "prod_v333.sqlite3")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")

    from app import create_app
    app = create_app()
    app.config.update(
        TESTING=True,
        SANDBOX_MODE=sandbox,
        QA_BRIDGE_SECRET="test-bridge-v333-secret",
        SQLALCHEMY_DATABASE_URI=f"sqlite:///{db_file}",
        WTF_CSRF_ENABLED=False,
    )
    return app


def test_virtual_telegram_1to1_parity(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox=True)
    with app.app_context():
        db.create_all()
        ensure_qa_v333_schema(force=True)
        clear_sandbox_tg_messages()

        u = User(
            username="tg_student",
            email="tg_student@test.local",
            password_hash=generate_password_hash("Pass!1"),
            role="student",
            is_active=True,
        )
        db.session.add(u)
        db.session.commit()

        from app.telegram.delivery import enqueue_delivery
        html_text = (
            '<b>Работа проверена</b>\n'
            'Оценка: <code>92/100</code>\n'
            '<a href="https://sandbox.boostudy.ru/submissions/10">Открыть работу</a>'
        )
        markup = {
            "inline_keyboard": [
                [{"text": "Открыть разбор", "url": "https://sandbox.boostudy.ru/submissions/10"}],
                [{"text": "Подтвердить", "callback_data": "ack:10"}],
            ]
        }
        row = enqueue_delivery(u.id, html_text, kind="homework_checked", reply_markup=markup)
        db.session.commit()
        assert row.status == "sent"

        msgs = list_sandbox_tg_messages(limit=5)
        assert len(msgs) == 1
        m = msgs[0]
        assert m["text"] == html_text
        assert m["parse_mode"] == "HTML"
        assert m["event_kind"] == "homework_checked"
        assert m["method"] == "sendMessage"
        assert m["reply_markup"] == markup
        assert m["raw_payload"]["text"] == html_text
        assert m["raw_payload"]["parse_mode"] == "HTML"
        assert m["raw_payload"]["reply_markup"] == markup
        assert m["raw_payload"]["disable_web_page_preview"] is True

        # tg_notifier.send_tg_message in real code has NO parse_mode -> parity must store empty/None!
        clear_sandbox_tg_messages()
        from app.utils.tg_notifier import send_tg_message
        assert send_tg_message(999111, "Plain <b>raw</b> text") is True
        plain_msgs = list_sandbox_tg_messages(limit=5)
        assert len(plain_msgs) == 1
        assert plain_msgs[0]["parse_mode"] == ""
        assert "parse_mode" not in (plain_msgs[0]["raw_payload"] or {})

        # _tg_post keeps exact raw payload including disable_notification & reply_markup
        clear_sandbox_tg_messages()
        from app.telegram.notifications import _tg_post
        exact = {"chat_id": 999111, "text": "<i>Note</i>", "parse_mode": "HTML", "disable_notification": True, "reply_markup": markup}
        res = _tg_post("sendMessage", exact)
        assert res["sandbox_intercepted"] is True
        posted = list_sandbox_tg_messages(limit=5)[0]
        assert posted["raw_payload"] == exact
        assert posted["reply_markup"] == markup


def test_dz4_overdue_deadline_guaranteed_in_past(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox=True)
    with app.app_context():
        db.create_all()
        creator = User(
            username="creator",
            email="creator@test.local",
            password_hash=generate_password_hash("Pass!1"),
            role="creator",
            is_active=True,
        )
        db.session.add(creator)
        db.session.commit()

        create_homework_edge_cases_scenario()
        dz4 = Assignment.query.filter(Assignment.title.like("%ДЗ #4: Просроченный дедлайн%")).first()
        assert dz4 is not None
        assert dz4.deadline is not None
        now = datetime.now(timezone.utc)
        dl = dz4.deadline if dz4.deadline.tzinfo else dz4.deadline.replace(tzinfo=timezone.utc)
        assert dl < now - timedelta(hours=40), f"Expected ДЗ #4 deadline at least ~2d in past, got {dl}"
        sub = Submission.query.filter_by(assignment_id=dz4.assignment_id).first()
        assert sub is not None and sub.is_late is True


def test_test_runs_blackbox_lifecycle_prompt_and_bridge(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox=False)
    client = app.test_client()
    with app.app_context():
        db.create_all()
        ensure_qa_v333_schema(force=True)
        expected_version = (Path(__file__).resolve().parents[1] / "VERSION").read_text(encoding="utf-8").strip()
        assert get_app_version() == expected_version

        creator = User(
            username="qa_creator",
            email="qa_creator@test.local",
            password_hash=generate_password_hash("Pass!1"),
            role="creator",
            is_active=True,
        )
        db.session.add(creator)
        db.session.flush()

        tc1 = TestCase(title="Открыть ДЗ", area="ДЗ", priority="P0", target_url="/assignments", required_role="student", status="ACTIVE")
        tc2 = TestCase(title="Проверить урок", area="Уроки", priority="P1", target_url="/schedule", required_role="tutor", status="ACTIVE")
        db.session.add_all([tc1, tc2])
        db.session.flush()
        db.session.add(TestStep(test_case_id=tc1.id, step_number=1, action_text="Открыть список ДЗ", expected_result="Список отображается"))
        db.session.commit()

        # Log in as creator
        with client.session_transaction() as sess:
            sess["_user_id"] = str(creator.id)
            sess["_fresh"] = True

        # 1. Create Test Run
        r_run = client.post("/api/qa/runs", json={"title": "Релиз v3.33.0 Smoke", "scope": "all"})
        assert r_run.status_code == 200
        run_data = r_run.get_json()["run"]
        run_id = run_data["id"]
        assert run_data["app_version"] == expected_version
        assert run_data["metrics"]["total"] == 2
        assert run_data["status"] == "in_progress"

        # 2. Record PASSED on tc1, BLOCKED on tc2 -> blocked
        r_p = client.post(f"/api/qa/runs/{run_id}/result", json={"test_case_id": tc1.id, "verdict": "PASSED", "duration_sec": 12})
        assert r_p.status_code == 200
        assert r_p.get_json()["run"]["metrics"]["passed"] == 1
        r_b = client.post(f"/api/qa/runs/{run_id}/result", json={"test_case_id": tc2.id, "verdict": "BLOCKED"})
        assert r_b.status_code == 200
        assert r_b.get_json()["run"]["status"] == "blocked"

        # 3. Create rich BugReport with blackbox (incl. secret that MUST be masked) + screenshot
        tiny_png = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
        r_bug = client.post("/api/qa/bugs", json={
            "title": "Кнопка сдать не отвечает",
            "severity": "CRITICAL",
            "module": "ДЗ",
            "description": "Клик на кнопку не шлёт POST",
            "expected_vs_actual": "Ожидался 200, ничего не происходит",
            "page_url": "https://sandbox.boostudy.ru/assignments",
            "test_case_id": tc1.id,
            "test_run_id": run_id,
            "viewport": "1440x900",
            "screenshot_data": tiny_png,
            "blackbox": {
                "console_errors": [{"level": "error", "message": "TypeError: foo is not a function"}],
                "network_errors": [{"method": "POST", "url": "/api/submit", "status": 500, "duration_ms": 142, "body_snippet": "Internal Error", "password": "secretValue123"}],
                "breadcrumbs": [{"type": "click", "label": "Сдать работу", "target": "button.submit"}],
                "env": {"viewport": "1440x900", "version": "3.33.0", "role": "student"},
            },
        })
        assert r_bug.status_code == 200
        bug_id = r_bug.get_json()["bug_id"]

        # Read detail with screenshot + verify secret masking
        r_det = client.get(f"/api/qa/bugs/{bug_id}")
        assert r_det.status_code == 200
        bug = r_det.get_json()["bug"]
        assert bug["screenshot_data"] == tiny_png
        assert bug["blackbox"]["network_errors"][0]["password"] == "***"
        assert bug["blackbox_counts"]["console"] == 1
        assert bug["blackbox_counts"]["network_failed"] == 1

        # 4. Lifecycle: NEW -> IN_PROGRESS -> RETEST (fix_version) -> VERIFIED -> REOPENED
        assert client.post(f"/api/qa/bugs/{bug_id}/status", json={"status": "IN_PROGRESS"}).get_json()["bug"]["status"] == "IN_PROGRESS"
        retest_b = client.post(
            f"/api/qa/bugs/{bug_id}/status",
            json={"status": "RETEST", "fix_version": "v3.33.2", "fix_commit": "abc12345", "fix_note": "Починили обработчик клика"},
        ).get_json()["bug"]
        assert retest_b["status"] == "RETEST"
        assert retest_b["fix_version"] == "v3.33.2"
        assert retest_b["fix_commit"] == "abc12345"
        assert retest_b["fix_note"] == "Починили обработчик клика"
        assert client.post(f"/api/qa/bugs/{bug_id}/status", json={"status": "VERIFIED"}).get_json()["bug"]["status"] == "VERIFIED"
        assert client.post(f"/api/qa/bugs/{bug_id}/status", json={"status": "REOPENED"}).get_json()["bug"]["status"] == "REOPENED"

        # 5. Fix Prompt Markdown generator
        r_pr = client.post("/api/qa/bugs/prompt", json={"ids": [bug_id]})
        assert r_pr.status_code == 200
        md = r_pr.get_json()["markdown"]
        assert f"#{bug_id}" in md
        assert "CRITICAL" in md
        assert "TypeError: foo is not a function" in md
        assert "POST /api/submit -> HTTP 500" in md
        assert "Сдать работу" in md
        assert "1440x900" in md

        # 6. Signed QA bridge returns runs + rich bugs
        ts, sig = sign_bridge_request(b"", secret="test-bridge-v333-secret")
        br_res = client.get("/internal/qa-bridge/data", headers={"X-QA-Bridge-Ts": ts, "X-QA-Bridge-Sig": sig})
        assert br_res.status_code == 200
        br_json = br_res.get_json()
        assert len(br_json["test_runs"]) == 1
        assert any(b["id"] == bug_id for b in br_json["bug_reports"])


def test_prod_isolation_regular_student_no_qa_scripts(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox=False)
    client = app.test_client()
    with app.app_context():
        db.create_all()
        student = User(
            username="regular_student",
            email="regular_student@test.local",
            password_hash=generate_password_hash("Pass!1"),
            role="student",
            is_active=True,
        )
        tester = User(
            username="qa_tester",
            email="qa_tester@test.local",
            password_hash=generate_password_hash("Pass!1"),
            role="tester",
            is_active=True,
        )
        db.session.add_all([student, tester])
        db.session.commit()

        from flask import render_template_string
        tpl = '{% include "sandbox/components/_qa_dock.html" %}'

        # Ordinary student on prod: ZERO QA scripts/HUD/dock
        with client.application.test_request_context("/"):
            from flask_login import login_user
            login_user(student)
            html_student = render_template_string(tpl, is_sandbox_mode=False, app_version="3.33.0")
        assert "qa-blackbox.js" not in html_student
        assert "qa-hud.js" not in html_student
        assert "qa-xray.js" not in html_student
        assert "qa-unified-dock" not in html_student

        # Tester on prod: QA dock & scripts rendered
        with client.application.test_request_context("/"):
            from flask_login import login_user
            login_user(tester)
            html_tester = render_template_string(tpl, is_sandbox_mode=False, app_version="3.33.0")
        assert "qa-blackbox.js" in html_tester
        assert "qa-hud.js" in html_tester
        assert "qa-xray.js" in html_tester
        assert "qa-unified-dock" in html_tester


def test_v3331_tg_scenarios_use_real_templates(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox=True)
    with app.app_context():
        db.create_all()
        ensure_qa_v333_schema(force=True)
        creator = User(
            username="creator",
            email="creator@test.local",
            password_hash=generate_password_hash("Pass!1"),
            role="creator",
            is_active=True,
        )
        db.session.add(creator)
        db.session.commit()

        from app.qa.sandbox_scenarios import create_live_lesson_scenario, create_homework_edge_cases_scenario
        from app.telegram.notification_templates import render_telegram_notification
        from core.db_models import Lesson

        clear_sandbox_tg_messages()
        sc = create_live_lesson_scenario()
        lesson = db.session.get(Lesson, sc["lesson_id"])
        s1 = User.query.filter_by(username="sb_student_1").first()
        expected_text, expected_markup = render_telegram_notification(
            user_id=s1.id,
            kind="lesson_started_student",
            title="Урок начался",
            link_url=sc["url"],
            meta={
                "lesson_id": lesson.lesson_id,
                "topic": lesson.topic,
                "subject": lesson.subject,
                "teacher_name": getattr(creator, "full_name", None) or creator.username,
                "recipient_role": "student",
            },
        )
        msg = list_sandbox_tg_messages(limit=5)[0]
        assert msg["event_kind"] == "lesson_started_student"
        assert msg["text"] == expected_text
        assert msg["reply_markup"] == expected_markup

        clear_sandbox_tg_messages()
        sc_hw = create_homework_edge_cases_scenario()
        hw_msg = list_sandbox_tg_messages(limit=5)[0]
        assert hw_msg["event_kind"] == "homework_submitted"
        assert hw_msg["parse_mode"] == "HTML"
        assert "[SB] ДЗ #5: На проверке с ответами" in hw_msg["text"]
        assert hw_msg["reply_markup"] and hw_msg["reply_markup"].get("inline_keyboard")


def test_v3331_rbac_block_skip_and_multiple_bugs_per_case(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox=False)
    client = app.test_client()
    with app.app_context():
        db.create_all()
        ensure_qa_v333_schema(force=True)

        creator = User(username="u_creator", email="c@t.local", password_hash=generate_password_hash("P!1"), role="creator", is_active=True)
        chief_admin = User(username="u_chief", email="ca@t.local", password_hash=generate_password_hash("P!1"), role="chief_admin", is_active=True)
        admin = User(username="u_admin", email="a@t.local", password_hash=generate_password_hash("P!1"), role="admin", is_active=True)
        tester = User(username="u_tester", email="t@t.local", password_hash=generate_password_hash("P!1"), role="tester", is_active=True)
        db.session.add_all([creator, chief_admin, admin, tester])
        db.session.flush()

        tc1 = TestCase(title="Сдача ДЗ", area="ДЗ", priority="P0", target_url="/assignments", required_role="student", status="ACTIVE")
        tc2 = TestCase(title="Видеозвонок", area="Уроки", priority="P1", target_url="/schedule", required_role="tutor", status="ACTIVE")
        tc3 = TestCase(title="Второстепенный кейс", area="UI", priority="P3", target_url="/", required_role="student", status="ACTIVE")
        db.session.add_all([tc1, tc2, tc3])
        db.session.commit()

        def login_as(u):
            with client.session_transaction() as sess:
                sess["_user_id"] = str(u.id)
                sess["_fresh"] = True

        # Creator creates run, logs 2 bugs on tc1, Block on tc2 with reason+screenshot, Skip on tc3 with reason
        login_as(creator)
        run_id = client.post("/api/qa/runs", json={"title": "v3.33.2 Run", "scope": "all"}).get_json()["run"]["id"]
        tiny_png = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
        b1 = client.post("/api/qa/bugs", json={"title": "Bug #1 on tc1", "severity": "CRITICAL", "test_case_id": tc1.id, "test_run_id": run_id, "step_index": 2}).get_json()["bug_id"]
        b2 = client.post("/api/qa/bugs", json={"title": "Bug #2 on tc1", "severity": "HIGH", "test_case_id": tc1.id, "test_run_id": run_id}).get_json()["bug_id"]
        assert b1 != b2
        client.post(f"/api/qa/runs/{run_id}/result", json={"test_case_id": tc2.id, "verdict": "BLOCKED", "reason": "Заблокировано багом #" + str(b1), "evidence_screenshot": tiny_png, "step_index": 2, "step_label": "Шаг 2: Нажать старт"})
        client.post(f"/api/qa/runs/{run_id}/result", json={"test_case_id": tc3.id, "verdict": "SKIPPED", "reason": "Нет данных на стенде"})

        # Verify run breakdown has 2 bugs on tc1 + Block reason/screenshot/step + Skip reason
        r_det = client.get(f"/api/qa/runs/{run_id}").get_json()["run"]
        res_by_tc = {x["test_case_id"]: x for x in r_det["results"]}
        assert len(res_by_tc[tc1.id]["bug_reports"]) == 2
        assert {x["id"] for x in res_by_tc[tc1.id]["bug_reports"]} == {b1, b2}
        b1_detail = client.get(f"/api/qa/bugs/{b1}").get_json()["bug"]
        assert b1_detail["step_index"] == 2
        assert res_by_tc[tc2.id]["verdict"] == "BLOCKED"
        assert res_by_tc[tc2.id]["step_index"] == 2
        assert "Шаг 2" in (res_by_tc[tc2.id]["step_label"] or "")
        assert f"#{b1}" in res_by_tc[tc2.id]["reason"]
        assert res_by_tc[tc2.id]["evidence_screenshot"] == tiny_png
        assert res_by_tc[tc3.id]["verdict"] == "SKIPPED"
        assert "Нет данных" in res_by_tc[tc3.id]["reason"]

        # Send b1 to RETEST with fix_note so Chief Admin sees it in acceptance queue
        r_retest = client.post(f"/api/qa/bugs/{b1}/status", json={"status": "RETEST", "fix_version": "v3.33.2", "fix_note": "Исправлена валидация кнопки"})
        assert r_retest.status_code == 200
        assert r_retest.get_json()["bug"]["fix_note"] == "Исправлена валидация кнопки"

        # Creator workspace: Release Gate, dev tab, prompt button, preview switcher
        html_creator = client.get("/admin/testers").get_data(as_text=True)
        assert "Центр релизов и разработки" in html_creator
        assert "Release Gate" in html_creator
        assert "В разработку" in html_creator
        assert "Собрать промпт" in html_creator
        assert "qa_view=admin" in html_creator
        assert client.post("/api/qa/bugs/prompt", json={"ids": [b1, b2]}).status_code == 200
        assert client.post("/qa/bugs/export-prompt", json={"ids": [b1]}).status_code == 200

        # Creator can preview admin workspace UI via ?qa_view=admin
        html_preview_admin = client.get("/admin/testers?qa_view=admin").get_data(as_text=True)
        assert "Пульт руководителя QA" in html_preview_admin
        assert "На ретест" in html_preview_admin

        # chief_admin, admin, tester -> NO prompt button, HTTP 403 on prompt/delete/retest
        for non_creator in (chief_admin, admin, tester):
            login_as(non_creator)
            assert client.post("/api/qa/bugs/prompt", json={"ids": [b1]}).status_code == 403
            assert client.post("/qa/bugs/export-prompt", json={"ids": [b1]}).status_code == 403
            assert client.delete(f"/api/qa/bugs/{b1}").status_code == 403
            assert client.delete(f"/api/qa/runs/{run_id}").status_code == 403
            assert client.post(f"/api/qa/bugs/{b1}/status", json={"status": "IN_PROGRESS"}).status_code == 403
            assert client.post(f"/api/qa/bugs/{b1}/status", json={"status": "RETEST", "fix_version": "v3.33.2"}).status_code == 403
            # Can verify / reopen on retest!
            assert client.post(f"/api/qa/bugs/{b1}/status", json={"status": "VERIFIED"}).status_code == 200
            assert client.post(f"/api/qa/bugs/{b1}/status", json={"status": "REOPENED"}).status_code == 200

        # Restore b1 back to RETEST with fix_note so chief_admin HTML shows acceptance card
        login_as(creator)
        assert client.post(f"/api/qa/bugs/{b1}/status", json={"status": "RETEST", "fix_version": "v3.33.2", "fix_note": "Исправлена валидация кнопки"}).status_code == 200

        # chief_admin workspace: Acceptance & control dashboard, NO Release Gate / prompt / delete / dev buttons
        login_as(chief_admin)
        html_chief = client.get("/admin/testers").get_data(as_text=True)
        assert "Пульт руководителя QA" in html_chief
        assert "На ретест" in html_chief
        assert "Исправлена валидация кнопки" in html_chief
        assert "Фикс подтверждён (Закрыть)" in html_chief
        assert "Не починено (Вернуть в доработку)" in html_chief
        assert "Собрать промпт" not in html_chief
        assert '<div class="qa-gate"' not in html_chief
        assert "В разработку" not in html_chief

        # tester workspace: Compact 2-tab workspace
        login_as(tester)
        html_tester_qa = client.get("/qa").get_data(as_text=True)
        assert "Рабочее место тестировщика" in html_tester_qa
        assert "Активные прогоны" in html_tester_qa
        assert "Мои баги и ретест" in html_tester_qa
        assert "Собрать промпт" not in html_tester_qa
        assert '<div class="qa-gate"' not in html_tester_qa
