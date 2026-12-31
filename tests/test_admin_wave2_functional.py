from __future__ import annotations

import os
import py_compile
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest

pytestmark = pytest.mark.live_infra

REPO_ROOT = Path(__file__).resolve().parent.parent


def _build_wave2_app():
    from app import create_app
    from app.models import (
        AuditLog,
        PromoCode,
        PromoCodeUsage,
        Student,
        TariffPlan,
        User,
        UserRole,
        UserSubscription,
        db,
    )

    app = create_app()
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False
    app.config["SESSION_COOKIE_SECURE"] = False
    app.config["REDIS_URL"] = ""

    with app.app_context():
        db.create_all()
        creator = User(username="w2_creator", email="w2c@boostudy.ru", password_hash="x", role="creator", is_active=True)
        student = User(username="w2_student", email="w2s@boostudy.ru", password_hash="x", role="student", is_active=True)
        db.session.add_all([creator, student])
        db.session.flush()
        for u in (creator, student):
            db.session.add(UserRole(user_id=u.id, role=u.role))
        db.session.add(Student(name="Мария Волновая", user_id=student.id, lessons_balance=4))

        plan1 = TariffPlan(
            title="ЕГЭ Инф Solo",
            price_rub=3990,
            period_days=30,
            lessons_count=0,
            exam="ege",
            subject="inf",
            format="solo",
            allow_trainer=True,
            is_active=True,
        )
        plan2 = TariffPlan(
            title="ЕГЭ Инф Mentor",
            price_rub=8990,
            period_days=30,
            lessons_count=8,
            exam="ege",
            subject="inf",
            format="mentor",
            allow_trainer=True,
            allow_lessons=True,
            is_active=True,
        )
        plan3 = TariffPlan(
            title="ОГЭ Мат Архив",
            price_rub=2500,
            period_days=60,
            lessons_count=4,
            exam="oge",
            subject="math",
            format="solo",
            is_active=False,
        )
        db.session.add_all([plan1, plan2, plan3])
        db.session.flush()

        now = datetime.utcnow()
        sub_expiring = UserSubscription(
            user_id=student.id,
            plan_id=plan2.plan_id,
            status="active",
            lessons_remaining=3,
            started_at=now - timedelta(days=25),
            ends_at=now + timedelta(days=4),
        )
        sub_zero = UserSubscription(
            user_id=student.id,
            plan_id=plan1.plan_id,
            status="active",
            lessons_remaining=0,
            started_at=now - timedelta(days=10),
            ends_at=now + timedelta(days=20),
        )
        db.session.add_all([sub_expiring, sub_zero])
        db.session.flush()

        promo_used = PromoCode(
            code="WAVE2USED",
            discount_percent=15,
            is_active=True,
            usage_limit=10,
            usage_count=1,
            plan_id=plan2.plan_id,
            note="Использованный промокод",
        )
        promo_unused = PromoCode(
            code="WAVE2FREE",
            bonus_lessons=2,
            is_active=True,
            usage_limit=5,
            usage_count=0,
            note="Свободный промокод",
        )
        db.session.add_all([promo_used, promo_unused])
        db.session.flush()
        db.session.add(PromoCodeUsage(
            promocode_id=promo_used.id,
            user_id=student.id,
            subscription_id=sub_expiring.subscription_id,
        ))

        log1 = AuditLog(
            user_id=creator.id,
            action="subscription_quick_adjust",
            entity="UserSubscription",
            entity_id=sub_expiring.subscription_id,
            status="SUCCESS",
            ip_address="127.0.0.1",
            timestamp=now - timedelta(minutes=10),
            meta_data='{"before": {"lessons_remaining": 1}, "after": {"lessons_remaining": 3}, "note": "Бонус"}',
        )
        log2 = AuditLog(
            user_id=student.id,
            action="login_error",
            entity="User",
            entity_id=student.id,
            status="ERROR",
            ip_address="10.0.0.1",
            timestamp=now - timedelta(days=3),
            meta_data='{"reason": "bad_password"}',
        )
        db.session.add_all([log1, log2])
        db.session.commit()

        return app, {
            "creator_id": creator.id,
            "student_id": student.id,
            "plan1_id": plan1.plan_id,
            "plan2_id": plan2.plan_id,
            "plan3_id": plan3.plan_id,
            "sub_expiring_id": sub_expiring.subscription_id,
            "sub_zero_id": sub_zero.subscription_id,
            "promo_used_id": promo_used.id,
            "promo_unused_id": promo_unused.id,
            "log1_id": log1.id,
            "log2_id": log2.id,
        }


def test_wave2_py_compile():
    py_compile.compile(str(REPO_ROOT / "app" / "admin" / "wave2_api.py"), doraise=True)
    py_compile.compile(str(REPO_ROOT / "app" / "admin" / "routes.py"), doraise=True)


def test_wave2_rbac_student_blocked():
    app, ids = _build_wave2_app()
    with app.test_client() as tc:
        with tc.session_transaction() as sess:
            sess["_user_id"] = str(ids["student_id"])
            sess["_fresh"] = True

        assert tc.post(f"/admin/tariffs/{ids['plan1_id']}/duplicate").status_code in (302, 403)
        assert tc.post("/admin/tariffs/bulk", json={"action": "archive", "plan_ids": [ids["plan1_id"]]}).status_code in (302, 403)
        assert tc.get("/admin/tariffs/export.csv").status_code in (302, 403)
        assert tc.post(f"/admin/tariffs/subscriptions/{ids['sub_expiring_id']}/quick-adjust", json={"lessons_delta": 1}).status_code in (302, 403)
        assert tc.get("/admin/tariffs/subscriptions/export.csv").status_code in (302, 403)
        assert tc.get(f"/admin/promocodes/{ids['promo_used_id']}/details").status_code in (302, 403)
        assert tc.post(f"/admin/promocodes/{ids['promo_used_id']}/duplicate").status_code in (302, 403)
        assert tc.post("/admin/promocodes/bulk", json={"action": "disable", "promo_ids": [ids["promo_used_id"]]}).status_code in (302, 403)
        assert tc.get("/admin/promocodes/export.csv").status_code in (302, 403)
        assert tc.get("/admin/audit/tail?since_id=0").status_code in (302, 403)
        assert tc.get("/admin/audit/export.csv").status_code in (302, 403)
        assert tc.get("/admin/diagnostics/telemetry").status_code in (302, 403)


def test_wave2_backend_tariffs_promos_audit_diagnostics(monkeypatch):
    from app.models import AuditLog, PromoCode, TariffPlan, UserSubscription, db

    app, ids = _build_wave2_app()
    with app.test_client() as tc:
        with tc.session_transaction() as sess:
            sess["_user_id"] = str(ids["creator_id"])
            sess["_fresh"] = True

        # --- TARIFFS ---
        r = tc.post(f"/admin/tariffs/{ids['plan1_id']}/duplicate")
        assert r.status_code == 200
        dup_plan = r.get_json()["plan"]
        assert dup_plan["is_active"] is False
        assert "(копия)" in dup_plan["title"]

        r = tc.post("/admin/tariffs/bulk", json={"action": "archive", "plan_ids": [ids["plan1_id"], ids["plan2_id"]]})
        assert r.status_code == 200 and r.get_json()["affected"] == 2
        with app.app_context():
            assert db.session.get(TariffPlan, ids["plan1_id"]).is_active is False

        r = tc.post("/admin/tariffs/bulk", json={"action": "publish", "plan_ids": [ids["plan1_id"]]})
        assert r.status_code == 200 and r.get_json()["affected"] == 1

        # Quick adjust subscription: +4, -1, reject < 0
        r = tc.post(f"/admin/tariffs/subscriptions/{ids['sub_expiring_id']}/quick-adjust", json={"lessons_delta": 4, "days_delta": 14, "note": "w2 test"})
        assert r.status_code == 200
        assert r.get_json()["lessons_remaining"] == 7

        r = tc.post(f"/admin/tariffs/subscriptions/{ids['sub_expiring_id']}/quick-adjust", json={"lessons_delta": -1})
        assert r.status_code == 200 and r.get_json()["lessons_remaining"] == 6

        r = tc.post(f"/admin/tariffs/subscriptions/{ids['sub_expiring_id']}/quick-adjust", json={"lessons_delta": -99})
        assert r.status_code == 400
        with app.app_context():
            assert db.session.get(UserSubscription, ids["sub_expiring_id"]).lessons_remaining == 6
            adj_logs = AuditLog.query.filter_by(action="subscription_quick_adjust", entity_id=ids["sub_expiring_id"]).all()
            assert len(adj_logs) >= 2

        r_csv = tc.get("/admin/tariffs/export.csv")
        assert r_csv.status_code == 200 and r_csv.get_data(as_text=True).startswith("\ufeff")
        r_scsv = tc.get("/admin/tariffs/subscriptions/export.csv")
        assert r_scsv.status_code == 200 and r_scsv.get_data(as_text=True).startswith("\ufeff")

        # --- PROMOCODES ---
        r = tc.get(f"/admin/promocodes/{ids['promo_used_id']}/details")
        assert r.status_code == 200
        pjs = r.get_json()
        assert pjs["promo"]["code"] == "WAVE2USED"
        assert len(pjs["usages"]) == 1
        assert pjs["usages"][0]["username"] == "w2_student"

        r = tc.post(f"/admin/promocodes/{ids['promo_used_id']}/duplicate")
        assert r.status_code == 200
        dup_code = r.get_json()["promo"]["code"]
        assert dup_code.startswith("BOO-") and dup_code != "WAVE2USED"

        r = tc.post("/admin/promocodes/bulk", json={"action": "disable", "promo_ids": [ids["promo_unused_id"]]})
        assert r.status_code == 200 and ids["promo_unused_id"] in r.get_json()["affected_ids"]
        r = tc.post("/admin/promocodes/bulk", json={"action": "enable", "promo_ids": [ids["promo_unused_id"]]})
        assert r.status_code == 200

        # Deleting a used promo must deactivate it instead of deleting!
        r = tc.post("/admin/promocodes/bulk", json={"action": "delete", "promo_ids": [ids["promo_used_id"], ids["promo_unused_id"]]})
        assert r.status_code == 200
        bjs = r.get_json()
        assert ids["promo_used_id"] in bjs["deactivated_instead"]
        assert ids["promo_unused_id"] in bjs["affected_ids"]
        with app.app_context():
            assert db.session.get(PromoCode, ids["promo_used_id"]).is_active is False
            assert db.session.get(PromoCode, ids["promo_unused_id"]) is None

        r_pcsv = tc.get("/admin/promocodes/export.csv")
        assert r_pcsv.status_code == 200 and r_pcsv.get_data(as_text=True).startswith("\ufeff")

        # --- AUDIT ---
        r_aud = tc.get("/admin/audit?source=db&period=24h")
        assert r_aud.status_code == 200
        html_aud = r_aud.get_data(as_text=True)
        assert "subscription_quick_adjust" in html_aud
        assert "login_error" not in html_aud  # 3 days old

        r_tail = tc.get(f"/admin/audit/tail?since_id={ids['log1_id']}")
        assert r_tail.status_code == 200
        tjs = r_tail.get_json()
        assert tjs["ok"] is True
        assert all(item["id"] > ids["log1_id"] for item in tjs["items"])

        r_acsv = tc.get("/admin/audit/export.csv?period=7d")
        assert r_acsv.status_code == 200 and r_acsv.get_data(as_text=True).startswith("\ufeff")
        r_ajson = tc.get("/admin/audit/export.csv?format=json&status=ERROR")
        assert r_ajson.status_code == 200
        a_items = r_ajson.get_json()
        assert isinstance(a_items, list) and any(x["action"] == "login_error" for x in a_items)

        # --- DIAGNOSTICS ---
        monkeypatch.setenv("PYTHON_TASK_SANDBOX_URL", "http://127.0.0.1:1")
        monkeypatch.delenv("SOCKETIO_INTERNAL_URL", raising=False)
        app.config["REDIS_URL"] = "redis://127.0.0.1:1/0"
        r_tel = tc.get("/admin/diagnostics/telemetry")
        assert r_tel.status_code == 200
        tel = r_tel.get_json()
        assert tel["ok"] is True
        assert tel["database"]["status"] == "UP"
        assert len(tel["database"]["top_tables"]) >= 1
        assert tel["redis"]["status"] == "DOWN"
        assert tel["sandbox"]["status"] == "DOWN"
        assert tel["socketio"]["status"] == "N/A"
        assert tel["process"]["version"] == (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()


def test_wave2_playwright_1920_light_and_dark():
    sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
    from werkzeug.serving import make_server

    app, ids = _build_wave2_app()
    with app.test_client() as tc:
        with tc.session_transaction() as sess:
            sess["_user_id"] = str(ids["creator_id"])
            sess["_fresh"] = True
        tc.get("/admin/tariffs")
        cookie = tc.get_cookie("session")

    srv = make_server("127.0.0.1", 0, app, threaded=True)
    port = srv.server_port
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    shot_dir = Path(os.environ.get("ADMIN_QA_SHOT_DIR", "")) if os.environ.get("ADMIN_QA_SHOT_DIR") else None
    if shot_dir:
        shot_dir.mkdir(parents=True, exist_ok=True)

    sections = [
        ("01_tariffs", "/admin/tariffs"),
        ("02_promocodes", "/admin/promocodes"),
        ("03_audit", "/admin/audit?source=db"),
        ("04_diagnostics", "/admin/diagnostics"),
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
                    page.wait_for_timeout(350)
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
                    # 1) Tariffs: sort, table bulk bar, subscriptions smart filters + inspector
                    page.goto(f"http://127.0.0.1:{port}/admin/tariffs", wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(200)
                    page.select_option("#plans-sort-select", "price_desc")
                    page.click("#view-btn-table")
                    page.wait_for_timeout(150)
                    page.locator("#plans-table-body .adm-check-input").first.click(force=True)
                    page.wait_for_timeout(120)
                    assert page.evaluate("() => document.getElementById('plans-bulk-bar').classList.contains('is-visible')") is True
                    if shot_dir:
                        page.screenshot(path=str(shot_dir / "01_tariffs_table_bulk.png"), full_page=False)

                    page.click("#tab-btn-subs")
                    page.wait_for_timeout(150)
                    page.locator("#subs-table tbody tr").first.click()
                    page.wait_for_timeout(200)
                    assert page.evaluate("() => !document.getElementById('sub-inspector').hidden") is True
                    if shot_dir:
                        page.screenshot(path=str(shot_dir / "01_tariffs_subs_inspector.png"), full_page=False)

                    # 2) Promocodes: click row -> inspector opens with real PromoCodeUsage
                    page.goto(f"http://127.0.0.1:{port}/admin/promocodes", wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(200)
                    page.locator("tr:has-text('WAVE2USED')").first.click()
                    page.wait_for_timeout(250)
                    assert page.evaluate("() => !document.getElementById('promo-inspector-view').hidden") is True
                    assert "w2_student" in page.evaluate("() => document.getElementById('promo-inspector-view').innerText")
                    if shot_dir:
                        page.screenshot(path=str(shot_dir / "02_promocodes_inspector.png"), full_page=False)

                    # 3) Audit: diff tab + Live Tail toggle
                    page.goto(f"http://127.0.0.1:{port}/admin/audit?source=db", wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(220)
                    page.locator("#audit-table tbody tr:has-text('subscription_quick_adjust')").first.click()
                    page.wait_for_timeout(150)
                    aud_insp = page.evaluate("() => document.getElementById('aud-body').innerText")
                    assert "lessons_remaining" in aud_insp
                    page.click("#audit-live-btn")
                    page.wait_for_timeout(220)
                    assert page.evaluate("() => document.getElementById('audit-live-btn').classList.contains('is-on')") is True
                    page.click("#audit-live-btn")
                    if shot_dir:
                        page.screenshot(path=str(shot_dir / "03_audit_diff.png"), full_page=False)

                    # 4) Diagnostics: telemetry auto-loaded, top-6 bars rendered, switch tab
                    page.goto(f"http://127.0.0.1:{port}/admin/diagnostics", wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(400)
                    assert page.locator(".diag-bar-row").count() >= 1
                    page.click("button.diag-term-tab[data-tab='simple']")
                    page.wait_for_timeout(250)
                    assert "status" in page.evaluate("() => document.getElementById('diag-output').textContent")
                    if shot_dir:
                        page.screenshot(path=str(shot_dir / "04_diagnostics_simple_tab.png"), full_page=False)

                ctx.close()
            browser.close()
    finally:
        srv.shutdown()

    assert not failures, "Wave 2 Playwright failures:\n" + "\n".join(failures)
