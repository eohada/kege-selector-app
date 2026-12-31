"""Mobile Wave 2 E2E tests (v3.27.0) for 390x844 and 375x667:
- Student: /submissions, /schedule, /theory
- Creator/Teacher: /assignments, /schedule, /teacher/students, /library (Materials + Student Storages)
Checks: zero horizontal overflow, no duplicate App Bar magnifier on pages with local search,
visible inputs >= 16px, zero black #111827 active chips, zero console/page/HTTP>=400 errors.
"""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.live_infra
from werkzeug.serving import make_server

from tests.test_student_storage_and_selects import _make_app

ROOT = Path(__file__).resolve().parent.parent
SHOT_DIR = Path("/home/eohada/.gemini/antigravity/brain/76f94624-eeea-4183-99a1-f5151aa64963/scratch/w2_after")


def test_mobile_wave2_css_has_zero_emojis_and_desktop_isolation():
    src = (ROOT / "static/css/mobile-wave2.css").read_text(encoding="utf-8")
    assert "@media (max-width: 1023px)" in src
    assert not re.search(r"[\U0001F300-\U0001FAFF\u274C\u2705]", src), "Raw emoji in mobile-wave2.css"
    assert "#111827" not in src, "No heavy black #111827 pills allowed in mobile-wave2.css"


def test_playwright_mobile_wave2_390_and_375(tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    from app.models import Enrollment, Student, User, db

    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    app = _make_app(tmp_path, db_uri=f"sqlite:///{tmp_path / 'mob_w2.db'}")
    app.config["SESSION_COOKIE_SECURE"] = False

    with app.app_context():
        db.create_all()
        creator = User(username="creator", email="c@w2.local", password_hash="x", role="creator", is_active=True)
        real_s = User(username="vika_k", email="v@w2.local", password_hash="x", role="student", is_active=True, telegram_chat_id=101)
        qa_s = User(username="qa_pool_student_1", email="q@w2.local", password_hash="x", role="student", is_active=True, is_qa_pool=True)
        db.session.add_all([creator, real_s, qa_s])
        db.session.flush()
        db.session.add_all([
            Student(user_id=real_s.id, name="Вика Кухальская", is_active=True),
            Student(user_id=qa_s.id, name="qa_pool_student_1", is_active=True),
        ])
        db.session.add(Enrollment(student_id=real_s.id, tutor_id=creator.id, subject="informatics", status="active"))
        db.session.add(Enrollment(student_id=qa_s.id, tutor_id=creator.id, subject="informatics", status="active"))
        db.session.commit()
        creator_uid = creator.id
        qa_uid = qa_s.id

    server = make_server("127.0.0.1", 0, app)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    time.sleep(0.2)
    base_url = f"http://127.0.0.1:{port}"
    page_errors: list[str] = []
    console_errors: list[str] = []
    bad_responses: list[str] = []

    def _cookie(payload: dict):
        s = app.session_interface.get_signing_serializer(app)
        token = s.dumps(payload)
        return [{"name": app.config.get("SESSION_COOKIE_NAME", "session"), "value": token, "domain": "127.0.0.1", "path": "/"}]

    def _assert_clean(page, label: str, max_w: int = 391, expect_no_mbar_search: bool = False):
        sw = page.evaluate("() => document.documentElement.scrollWidth")
        assert sw <= max_w, f"{label}: horizontal overflow scrollWidth={sw} > {max_w}"
        if expect_no_mbar_search:
            assert page.locator("#boo-mbar-search-btn").count() == 0, f"{label}: duplicate App Bar magnifier!"
        bad_inps = page.evaluate(
            """() => [...document.querySelectorAll('input:not([type=checkbox]):not([type=radio]):not([type=range]):not([type=hidden]), textarea')]
                .filter(e => e.offsetParent !== null && parseFloat(getComputedStyle(e).fontSize) < 15.9)
                .map(e => ({id: e.id, ph: e.placeholder || '', fs: getComputedStyle(e).fontSize}))"""
        )
        assert not bad_inps, f"{label}: inputs < 16px: {bad_inps}"

    try:
        with pw.sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            page = ctx.new_page()
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
            page.on("response", lambda r: bad_responses.append(f"{r.status} {r.url}") if r.status >= 400 and "/favicon" not in r.url else None)

            # ===== Student =====
            ctx.add_cookies(_cookie({"_user_id": str(qa_uid), "_fresh": True}))

            page.goto(f"{base_url}/submissions", wait_until="networkidle")
            _assert_clean(page, "st_submissions", expect_no_mbar_search=True)
            page.screenshot(path=str(SHOT_DIR / "1_st_submissions.png"))

            page.goto(f"{base_url}/schedule", wait_until="networkidle")
            _assert_clean(page, "st_schedule")
            page.screenshot(path=str(SHOT_DIR / "2_st_schedule.png"))

            page.goto(f"{base_url}/theory", wait_until="networkidle")
            _assert_clean(page, "st_theory", expect_no_mbar_search=True)
            page.screenshot(path=str(SHOT_DIR / "5_st_theory.png"))

            # ===== Creator / Teacher =====
            ctx.clear_cookies()
            ctx.add_cookies(_cookie({"_user_id": str(creator_uid), "_fresh": True}))

            page.goto(f"{base_url}/assignments", wait_until="networkidle")
            _assert_clean(page, "tr_assignments", expect_no_mbar_search=True)
            page.screenshot(path=str(SHOT_DIR / "2_tr_assignments.png"))

            page.goto(f"{base_url}/schedule", wait_until="networkidle")
            _assert_clean(page, "tr_schedule")
            # Switch to Day view interactively if present
            day_btn = page.locator("#tc-btn-view-day, #teacher-timespace [data-view='day']")
            if day_btn.count() > 0:
                day_btn.first.tap()
                page.wait_for_timeout(200)
                _assert_clean(page, "tr_schedule_day")
            page.screenshot(path=str(SHOT_DIR / "3_tr_schedule.png"))

            page.goto(f"{base_url}/teacher/students", wait_until="networkidle")
            _assert_clean(page, "tr_students", expect_no_mbar_search=True)
            page.screenshot(path=str(SHOT_DIR / "4_tr_students.png"))

            page.goto(f"{base_url}/library", wait_until="networkidle")
            _assert_clean(page, "tr_library", expect_no_mbar_search=True)
            page.screenshot(path=str(SHOT_DIR / "6_tr_library_materials.png"))

            # Interactive switch to Student Storages tab inside /library
            page.locator("#tab-student_storages").tap()
            page.wait_for_timeout(300)
            _assert_clean(page, "tr_library_storages", expect_no_mbar_search=True)
            page.screenshot(path=str(SHOT_DIR / "7_tr_library_storages.png"))

            # 375x667 iPhone SE overflow check
            page.set_viewport_size({"width": 375, "height": 667})
            for label, url in [
                ("se_assignments", "/assignments"),
                ("se_schedule", "/schedule"),
                ("se_students", "/teacher/students"),
                ("se_library", "/library"),
            ]:
                page.goto(f"{base_url}{url}", wait_until="networkidle")
                _assert_clean(page, label, max_w=376)

            browser.close()
    finally:
        server.shutdown()

    assert not page_errors, f"Page errors: {page_errors}"
    assert not console_errors, f"Console errors: {console_errors}"
    assert not bad_responses, f"HTTP >= 400 responses: {bad_responses}"
