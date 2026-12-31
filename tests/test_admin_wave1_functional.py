from __future__ import annotations

import os
import py_compile
import re
import threading
from pathlib import Path
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.live_infra

REPO_ROOT = Path(__file__).resolve().parent.parent


def _build_wave1_app():
    from app import create_app
    from app.models import (
        AuditLog,
        Student,
        TariffPlan,
        TelegramDelivery,
        User,
        UserProfile,
        UserRole,
        UserSubscription,
        db,
    )
    from app.telegram.release_updates import ReleaseUpdateProposal
    from core.db_models import BugReport, TestCase, TestStep

    app = create_app()
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False
    app.config["SESSION_COOKIE_SECURE"] = False

    with app.app_context():
        db.create_all()
        creator = User(username="w1_creator", email="c@boostudy.ru", password_hash="x", role="creator", is_active=True)
        admin = User(username="w1_admin", email="a@boostudy.ru", password_hash="x", role="admin", is_active=True)
        st1 = User(username="w1_student1", email="s1@boostudy.ru", password_hash="x", role="student", is_active=True)
        st2 = User(username="w1_student2", email="s2@boostudy.ru", password_hash="x", role="student", is_active=True)
        tester = User(username="w1_tester", email="t@boostudy.ru", password_hash="x", role="tester", is_active=True)
        db.session.add_all([creator, admin, st1, st2, tester])
        db.session.flush()
        for u in (creator, admin, st1, st2, tester):
            db.session.add(UserRole(user_id=u.id, role=u.role))
        db.session.add(Student(name="Иван Тестов", user_id=st1.id, lessons_balance=6))
        db.session.add(UserProfile(
            user_id=st1.id, first_name="Иван", last_name="Тестов",
            telegram_chat_id=777001, telegram_id="ivan_tg", telegram_notifications_enabled=True,
        ))
        plan = TariffPlan(title="ЕГЭ Mentor", price_rub=7990, period_days=30, lessons_count=8, exam="ege", subject="inf", format="mentor", is_active=True)
        db.session.add(plan)
        db.session.flush()
        db.session.add(UserSubscription(user_id=st1.id, plan_id=plan.plan_id, status="active", lessons_remaining=5))
        db.session.add(AuditLog(user_id=st1.id, action="login_success", entity="User", entity_id=st1.id, status="SUCCESS", meta_data='{}'))

        tc1 = TestCase(title="Сценарий с 1 шагом", area="Админка", status="ACTIVE")
        tc2 = TestCase(title="Сценарий с 2 шагами", area="Песочница", status="PASSED")
        tc3 = TestCase(title="Сценарий с 5 шагами", area="Тренажер", status="FAILED")
        db.session.add_all([tc1, tc2, tc3])
        db.session.flush()
        db.session.add(TestStep(test_case_id=tc1.id, step_number=1, action_text="Открыть страницу", expected_result="HTTP 200"))
        for i in range(1, 3):
            db.session.add(TestStep(test_case_id=tc2.id, step_number=i, action_text=f"Шаг {i}", expected_result="ОК"))
        for i in range(1, 6):
            db.session.add(TestStep(test_case_id=tc3.id, step_number=i, action_text=f"Действие {i}", expected_result="ОК"))

        bug = BugReport(title="Тестовый баг W1", severity="CRITICAL", status="NEW", page_url="/admin/users", reporter_id=tester.id, expected_vs_actual="Ожидали 200")
        db.session.add(bug)

        d_ok = TelegramDelivery(user_id=st1.id, telegram_chat_id=777001, kind="lesson_reminder", status="sent", dedupe_key="w1-ok-1", payload={"text": "Урок через 30 минут"})
        d_fail = TelegramDelivery(user_id=st1.id, telegram_chat_id=777001, kind="assignment_deadline", status="failed", dedupe_key="w1-fail-1", last_error="timeout", attempt_count=1, payload={"text": "Дедлайн ДЗ завтра"})
        db.session.add_all([d_ok, d_fail])

        rp = ReleaseUpdateProposal(
            version="3.13.0",
            git_sha="ee5f3907",
            title="Обновление 3.13.0",
            text_students="Вышло обновление 3.13.0 на boostudy.ru.\n\n- Улучшили скорость работы",
            text_teachers="Вышло обновление 3.13.0 на boostudy.ru.\n\n- Обновили интерфейс",
            status="sent",
            audience="both",
            sent_count=12,
        )
        db.session.add(rp)
        db.session.commit()

        return app, {
            "creator_id": creator.id,
            "admin_id": admin.id,
            "st1_id": st1.id,
            "st2_id": st2.id,
            "tester_id": tester.id,
            "tc1_id": tc1.id,
            "bug_id": bug.id,
            "d_fail_id": d_fail.delivery_id,
        }


def test_wave1_py_compile():
    py_compile.compile(str(REPO_ROOT / "app" / "admin" / "wave1_api.py"), doraise=True)
    py_compile.compile(str(REPO_ROOT / "app" / "admin" / "routes.py"), doraise=True)


def test_wave1_rbac_student_blocked():
    app, ids = _build_wave1_app()
    with app.test_client() as tc:
        with tc.session_transaction() as sess:
            sess["_user_id"] = str(ids["st1_id"])
            sess["_fresh"] = True
        assert tc.get("/admin/users/export.csv").status_code in (302, 403)
        assert tc.get(f"/admin/users/{ids['st1_id']}/summary").status_code in (302, 403)
        assert tc.post("/admin/users/bulk", json={"action": "block", "user_ids": [ids["st2_id"]]}).status_code in (302, 403)
        assert tc.post(f"/admin/users/{ids['st2_id']}/toggle-active", json={"is_active": False}).status_code in (302, 403)
        assert tc.post(f"/admin/users/{ids['st2_id']}/reset-password").status_code in (302, 403)
        assert tc.post("/admin/permissions/bulk", json={"mode": "category", "role": "tutor", "category": "users", "enabled": True}).status_code in (302, 403)
        assert tc.get("/admin/permissions/history").status_code in (302, 403)
        assert tc.get(f"/admin/qa/test-cases/{ids['tc1_id']}").status_code in (302, 403)
        assert tc.post(f"/admin/qa/test-cases/{ids['tc1_id']}/status", json={"status": "PASSED"}).status_code in (302, 403)
        assert tc.post(f"/admin/qa/test-cases/{ids['tc1_id']}/duplicate").status_code in (302, 403)
        assert tc.post(f"/admin/qa/test-cases/{ids['tc1_id']}/delete").status_code in (302, 403)
        assert tc.post(f"/admin/telegram-links/{ids['st1_id']}/toggle-notifications", json={"enabled": False}).status_code in (302, 403)
        assert tc.post(f"/admin/telegram-links/{ids['st1_id']}/send-test", json={"text": "ping"}).status_code in (302, 403)
        assert tc.post(f"/admin/telegram-links/deliveries/{ids['d_fail_id']}/retry").status_code in (302, 403)


def test_wave1_backend_users_permissions_qa_telegram():
    from app.models import TelegramDelivery, User, UserProfile, db
    from core.db_models import TestCase

    app, ids = _build_wave1_app()
    with app.test_client() as tc:
        # Login as admin (NOT creator!) to verify creator protection
        with tc.session_transaction() as sess:
            sess["_user_id"] = str(ids["admin_id"])
            sess["_fresh"] = True

        # 1) Users summary
        r = tc.get(f"/admin/users/{ids['st1_id']}/summary")
        assert r.status_code == 200
        js = r.get_json()
        assert js["ok"] is True
        assert js["telegram"]["linked"] is True
        assert js["telegram"]["username"] == "ivan_tg"
        assert js["subscriptions"]["lessons_remaining_total"] == 5
        assert len(js["audit_events"]) >= 1

        # 2) Users bulk: creator & current_user protected, st1/st2 affected
        r = tc.post("/admin/users/bulk", json={
            "action": "block",
            "user_ids": [ids["creator_id"], ids["admin_id"], ids["st1_id"]],
        })
        assert r.status_code == 200
        js = r.get_json()
        assert js["affected"] == 1
        assert set(js["skipped_protected"]) == {ids["creator_id"], ids["admin_id"]}

        # Unblock st1
        r = tc.post("/admin/users/bulk", json={"action": "unblock", "user_ids": [ids["st1_id"]]})
        assert r.status_code == 200 and r.get_json()["affected"] == 1

        # Self toggle-active blocked
        assert tc.post(f"/admin/users/{ids['admin_id']}/toggle-active", json={"is_active": False}).status_code == 400
        assert tc.post(f"/admin/users/{ids['creator_id']}/toggle-active", json={"is_active": False}).status_code == 403

        # Admin cannot reset creator password
        assert tc.post(f"/admin/users/{ids['creator_id']}/reset-password").status_code == 403
        # Admin CAN reset student password
        r = tc.post(f"/admin/users/{ids['st1_id']}/reset-password")
        assert r.status_code == 200
        pwd = r.get_json()["temp_password"]
        assert len(pwd) >= 10
        with app.app_context():
            u = db.session.get(User, ids["st1_id"])
            assert u.check_password(pwd) is True
            assert u.must_change_password is True

        # Bulk delete skips creator/admin, deletes st2
        r = tc.post("/admin/users/bulk", json={"action": "delete", "user_ids": [ids["creator_id"], ids["admin_id"], ids["st2_id"]]})
        assert r.status_code == 200
        js = r.get_json()
        assert js["affected"] == 1
        assert set(js["skipped_protected"]) == {ids["creator_id"], ids["admin_id"]}

        # CSV export with UTF-8 BOM
        r = tc.get("/admin/users/export.csv?role=student")
        assert r.status_code == 200
        raw_csv = r.get_data(as_text=True)
        assert raw_csv.startswith("\ufeff")
        assert "w1_student1" in raw_csv

        # 3) Permissions bulk: category + copy + history + protected roles
        assert tc.post("/admin/permissions/bulk", json={"mode": "category", "role": "creator", "category": "users", "enabled": False}).status_code == 400
        assert tc.post("/admin/permissions/bulk", json={"mode": "copy", "source_role": "tutor", "target_role": "admin"}).status_code == 400
        r = tc.post("/admin/permissions/bulk", json={"mode": "category", "role": "tester", "category": "users", "enabled": True})
        assert r.status_code == 200 and r.get_json()["ok"] is True
        r = tc.post("/admin/permissions/bulk", json={"mode": "copy", "source_role": "tutor", "target_role": "tester"})
        assert r.status_code == 200 and r.get_json()["ok"] is True
        r = tc.get("/admin/permissions/history")
        assert r.status_code == 200 and len(r.get_json()["items"]) >= 2

        # 4) QA Center: detail, status, edit, duplicate, delete + bug 404 fix
        r = tc.get(f"/admin/qa/test-cases/{ids['tc1_id']}")
        assert r.status_code == 200 and r.get_json()["test_case"]["title"] == "Сценарий с 1 шагом"
        r = tc.post(f"/admin/qa/test-cases/{ids['tc1_id']}/status", json={"status": "PASSED"})
        assert r.status_code == 200 and r.get_json()["status"] == "PASSED"
        r = tc.post(f"/admin/qa/test-cases/{ids['tc1_id']}/edit", json={"title": "Обновлённый кейс", "area": "Админка"})
        assert r.status_code == 200 and r.get_json()["test_case"]["title"] == "Обновлённый кейс"
        r = tc.post(f"/admin/qa/test-cases/{ids['tc1_id']}/duplicate")
        assert r.status_code == 200
        dup_id = r.get_json()["test_case"]["id"]
        assert dup_id != ids["tc1_id"]
        r = tc.post(f"/admin/qa/test-cases/{dup_id}/delete")
        assert r.status_code == 200
        with app.app_context():
            assert db.session.get(TestCase, dup_id) is None

        # Non-existent bug report returns 404 (not legacy 444!)
        assert tc.post("/admin/qa/bug-reports/999999/status", json={"status": "RESOLVED"}).status_code == 404
        assert tc.post(f"/admin/qa/bug-reports/{ids['bug_id']}/status", json={"status": "IN_PROGRESS"}).status_code == 200

        # Check Russian step plurals on /admin/testers HTML
        html_qa = tc.get("/admin/testers").get_data(as_text=True)
        assert "1 шаг" in html_qa and "1 шагов" not in html_qa
        assert "2 шага" in html_qa and "2 шагов" not in html_qa
        assert "5 шагов" in html_qa

        # 5) Telegram links: toggle, send-test (mocked), retry failed (mocked), release history tab
        r = tc.post(f"/admin/telegram-links/{ids['st1_id']}/toggle-notifications", json={"enabled": False})
        assert r.status_code == 200 and r.get_json()["enabled"] is False
        with app.app_context():
            assert UserProfile.query.filter_by(user_id=ids["st1_id"]).first().telegram_notifications_enabled is False

        with patch("app.telegram.notifications.send_telegram_message", return_value={"ok": True, "result": {"message_id": 1}}):
            r = tc.post(f"/admin/telegram-links/{ids['st1_id']}/send-test", json={"text": "Тестовое сообщение"})
            assert r.status_code == 200 and r.get_json()["ok"] is True

            r = tc.post(f"/admin/telegram-links/deliveries/{ids['d_fail_id']}/retry")
            assert r.status_code == 200 and r.get_json()["status"] == "sent"
            with app.app_context():
                assert db.session.get(TelegramDelivery, ids["d_fail_id"]).status == "sent"

        html_tg = tc.get("/admin/telegram-links").get_data(as_text=True)
        assert "История релизов (Telegram)" in html_tg
        assert "v3.13.0" in html_tg


def test_wave1_playwright_1920_light_and_dark():
    sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
    from werkzeug.serving import make_server

    app, ids = _build_wave1_app()
    with app.test_client() as tc:
        with tc.session_transaction() as sess:
            sess["_user_id"] = str(ids["creator_id"])
            sess["_fresh"] = True
        tc.get("/admin/users")
        cookie = tc.get_cookie("session")

    srv = make_server("127.0.0.1", 0, app, threaded=True)
    port = srv.server_port
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    shot_dir = Path(os.environ.get("ADMIN_QA_SHOT_DIR", "")) if os.environ.get("ADMIN_QA_SHOT_DIR") else None
    if shot_dir:
        shot_dir.mkdir(parents=True, exist_ok=True)

    sections = [
        ("01_users", "/admin/users"),
        ("02_permissions", "/admin/permissions"),
        ("03_testers", "/admin/testers"),
        ("04_telegram_links", "/admin/telegram-links"),
    ]
    failures = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                executable_path="/usr/bin/chromium",
                args=["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage"],
            )
            for theme in ("light", "dark"):
                ctx = browser.new_context(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
                ctx.add_cookies([{"name": cookie.key, "value": cookie.value, "domain": "127.0.0.1", "path": "/"}])
                ctx.add_init_script(f"try {{ localStorage.setItem('bs_admin_theme', '{theme}'); }} catch(_) {{}}")
                page = ctx.new_page()

                for name, url in sections:
                    pes, ces, bads = [], [], []
                    page.on("pageerror", lambda e: pes.append(str(e)[:200]))
                    page.on("console", lambda m: ces.append(m.text[:200]) if m.type == "error" else None)
                    page.on("response", lambda r: bads.append(f"{r.status} {r.url}") if r.status >= 400 and "favicon" not in r.url else None)
                    resp = page.goto(f"http://127.0.0.1:{port}{url}", wait_until="domcontentloaded", timeout=15000)
                    assert resp is not None and resp.status == 200
                    page.wait_for_timeout(250)
                    ov = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
                    if ov > 2:
                        failures.append(f"{theme} {name} overflow={ov}px")
                    if pes:
                        failures.append(f"{theme} {name} page_errors={pes}")
                    if ces:
                        failures.append(f"{theme} {name} console_errors={ces}")
                    if bads:
                        failures.append(f"{theme} {name} bad_reqs={bads}")
                    if shot_dir:
                        page.screenshot(path=str(shot_dir / f"{name}_{theme}.png"), full_page=False)

                if theme == "light":
                    # Users: select checkbox -> Bulk Bar appears, open inspector -> loads /summary
                    page.goto(f"http://127.0.0.1:{port}/admin/users", wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(200)
                    page.locator(".user-select-cb").first.click(force=True)
                    page.wait_for_timeout(120)
                    assert page.evaluate("() => document.getElementById('users-bulk-bar').classList.contains('is-visible')") is True
                    page.locator("#user-table-body tr.user-row").first.click()
                    page.wait_for_timeout(280)
                    assert page.evaluate("() => !document.getElementById('user-inspector').hidden") is True
                    assert page.locator("#ui-active-switch").count() == 1
                    if shot_dir:
                        page.screenshot(path=str(shot_dir / "01_users_bulk_and_inspector.png"), full_page=False)

                    # Permissions: role count badges + history drawer
                    page.goto(f"http://127.0.0.1:{port}/admin/permissions", wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(200)
                    assert page.locator("[data-role-count]").count() >= 8
                    page.get_by_role("button", name="История изменений").click()
                    page.wait_for_timeout(220)
                    assert page.evaluate("() => document.getElementById('perm-history-drawer').classList.contains('is-open')") is True
                    page.keyboard.press("Escape")

                    # Testers: bug tab + runner drawer + Russian plurals
                    page.goto(f"http://127.0.0.1:{port}/admin/testers", wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(200)
                    qa_txt = page.evaluate("() => document.body.innerText")
                    assert not re.search(r"\b[123]\s+шагов\b", qa_txt)
                    page.locator(".tc-card-item").first.click()
                    page.wait_for_timeout(240)
                    assert page.evaluate("() => document.getElementById('tc-runner-drawer').classList.contains('is-open')") is True
                    if shot_dir:
                        page.screenshot(path=str(shot_dir / "03_testers_runner_open.png"), full_page=False)
                    page.keyboard.press("Escape")
                    page.click("#qa-tab-bugs")
                    page.wait_for_timeout(120)
                    assert page.evaluate("() => !document.getElementById('qa-panel-bugs').hidden") is True
                    if shot_dir:
                        page.screenshot(path=str(shot_dir / "03_testers_bugs_tab.png"), full_page=False)

                    # Telegram: send drawer + release history tab
                    page.goto(f"http://127.0.0.1:{port}/admin/telegram-links", wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(200)
                    page.locator("#tg-links-table button:has-text('Написать')").first.click()
                    page.wait_for_timeout(180)
                    assert page.evaluate("() => document.getElementById('tg-send-drawer').classList.contains('is-open')") is True
                    page.keyboard.press("Escape")
                    page.click("#tg-tab-releases")
                    page.wait_for_timeout(120)
                    assert page.evaluate("() => !document.getElementById('tg-panel-releases').hidden") is True
                    if shot_dir:
                        page.screenshot(path=str(shot_dir / "04_telegram_releases_tab.png"), full_page=False)

                ctx.close()
            browser.close()
    finally:
        srv.shutdown()

    assert not failures, "Wave 1 Playwright failures:\n" + "\n".join(failures)
