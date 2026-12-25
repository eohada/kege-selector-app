"""Mobile E2E tests for v3.26.1 (Apple Files + Craft + Linear Mobile polish):
- Root tab /storage has NO back arrow "<" and NO duplicate magnifier in App Bar
- NO floating Android FAB; compact "+ Добавить" pill opens Action Sheet
- Default mobile /storage view is iOS Grouped List + 2-col Folders tile grid
- Zero horizontal overflow on 390x844 and 375x667, visible input >= 16px
"""
from __future__ import annotations

import io
import re
import threading
import time
from pathlib import Path

import pytest
from werkzeug.serving import make_server

from tests.test_student_storage_and_selects import _make_app, _make_minimal_pdf, _make_minimal_png, _login

ROOT = Path(__file__).resolve().parent.parent
SHOT_DIR = Path("/home/eohada/.gemini/antigravity/brain/76f94624-eeea-4183-99a1-f5151aa64963/scratch")


def test_mobile_shell_assets_have_zero_emojis_and_native_dialogs():
    for rel in (
        "static/css/mobile-app-shell.css",
        "static/js/mobile-app-shell.js",
        "static/css/mobile-nav-v325.css",
        "templates/sandbox/components/_impersonation_banner.html",
    ):
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert not re.search(r"[\U0001F300-\U0001FAFF\u274C\u2705]", src), f"Raw emoji in {rel}"
        assert not re.search(r"\b(?:window\.)?(?:alert|confirm|prompt)\s*\(", src), f"Native dialog in {rel}"


def test_playwright_mobile_app_shell_wave1_390_and_375(tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    from app.models import Enrollment, Student, User, db

    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    app = _make_app(tmp_path, db_uri=f"sqlite:///{tmp_path / 'mob_v3261.db'}")
    app.config["SESSION_COOKIE_SECURE"] = False

    with app.app_context():
        db.create_all()
        creator = User(username="creator", email="c@mob.local", password_hash="x", role="creator", is_active=True)
        real_s = User(username="vika_k", email="v@mob.local", password_hash="x", role="student", is_active=True, telegram_chat_id=101)
        qa_s = User(username="qa_pool_student_1", email="q@mob.local", password_hash="x", role="student", is_active=True, is_qa_pool=True)
        db.session.add_all([creator, real_s, qa_s])
        db.session.flush()
        db.session.add_all([
            Student(user_id=real_s.id, name="Вика Кухальская", is_active=True),
            Student(user_id=qa_s.id, name="qa_pool_student_1", is_active=True),
        ])
        db.session.add(Enrollment(student_id=qa_s.id, tutor_id=creator.id, subject="informatics", status="active"))
        db.session.commit()
        creator_uid = creator.id
        qa_uid = qa_s.id

    with app.test_client() as client:
        # Teacher sends a PDF to qa_pool_student_1 so "От учителя" filter is populated
        _login(client, creator_uid)
        assert client.post(
            "/storage/api/upload",
            data={"student_user_id": str(qa_uid), "file": (io.BytesIO(_make_minimal_pdf()), "Памятка_ЕГЭ_6_разбор.pdf"), "note": "Повторить", "notify_telegram": "0"},
            content_type="multipart/form-data",
        ).status_code == 201
        _login(client, qa_uid)
        assert client.post(
            "/storage/api/upload",
            data={"file": (io.BytesIO(_make_minimal_png()), "схема_графа_задачи_24.png"), "note": "Картинка"},
            content_type="multipart/form-data",
        ).status_code == 201
        assert client.post(
            "/storage/api/notes",
            json={"title": "Формулы комбинаторики", "content": "P(n) = n!"},
        ).status_code == 201

    server = make_server("127.0.0.1", 0, app)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    time.sleep(0.2)
    base_url = f"http://127.0.0.1:{port}"
    page_errors = []
    console_errors = []

    def _cookie(payload: dict):
        s = app.session_interface.get_signing_serializer(app)
        token = s.dumps(payload)
        return [{"name": app.config.get("SESSION_COOKIE_NAME", "session"), "value": token, "domain": "127.0.0.1", "path": "/"}]

    def _boxes_overlap(a: dict, b: dict) -> bool:
        return not (
            a["x"] + a["width"] <= b["x"] + 1
            or b["x"] + b["width"] <= a["x"] + 1
            or a["y"] + a["height"] <= b["y"] + 1
            or b["y"] + b["height"] <= a["y"] + 1
        )

    try:
        with pw.sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            page = ctx.new_page()
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

            # 1) Student /dashboard (with impersonation bar)
            ctx.add_cookies(_cookie({"_user_id": str(qa_uid), "_fresh": True, "impersonator_id": creator_uid}))
            page.goto(f"{base_url}/dashboard", wait_until="networkidle")
            assert not _boxes_overlap(page.locator("#impersonation-banner").bounding_box(), page.locator("#dashboard-mobile-nav").bounding_box())
            assert page.evaluate("() => document.documentElement.scrollWidth") <= 391
            page.screenshot(path=str(SHOT_DIR / "v3261_4_student_home.png"))

            # 2) Student /storage (root tab: NO back arrow, NO duplicate magnifier, NO FAB, iOS Grouped List default!)
            page.goto(f"{base_url}/storage", wait_until="networkidle")
            page.wait_for_selector(".bst-ios-group .bst-ios-row", timeout=10000)

            assert page.locator(".boo-mbar-back").count() == 0, "Root tab /storage must NOT show back arrow!"
            assert page.locator("#boo-mbar-search-btn").count() == 0, "Pages with local search must hide App Bar magnifier!"
            assert page.locator(".bst-mob-fab").count() == 0, "Android FAB must be removed!"
            assert page.locator("#bst-mob-add-btn").is_visible(), "Header '+ Добавить' pill must be visible!"
            assert page.locator(".bst-mob-folder-tile").count() >= 2, "Folders 2-col tile section must be visible!"
            assert "Памятка_ЕГЭ_6_разбор.pdf" in page.locator(".bst-ios-group").inner_text()
            assert page.locator("#bst-search").evaluate("el => parseFloat(getComputedStyle(el).fontSize)") >= 16
            assert page.evaluate("() => document.documentElement.scrollWidth") <= 391
            page.screenshot(path=str(SHOT_DIR / "v3261_1_storage_all.png"))

            # Filter "От учителя"
            page.locator(".bst-nav-btn", has_text="От учителя").tap()
            page.wait_for_timeout(150)
            assert page.locator(".bst-ios-row").count() == 1
            assert page.locator(".bst-ios-teacher-dot").count() == 0, "Don't duplicate 'От учителя' badge inside teacher filter!"
            page.screenshot(path=str(SHOT_DIR / "v3261_2_storage_teacher.png"))

            # Open "+ Добавить" Action Sheet
            page.locator("#bst-mob-add-btn").tap()
            page.wait_for_selector(".boo-action-sheet", timeout=5000)
            assert "Загрузить файл" in page.locator(".boo-action-sheet").inner_text()
            page.screenshot(path=str(SHOT_DIR / "v3261_3_storage_add_sheet.png"))
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)

            # Check PDF.js viewer opens full-screen
            page.locator(".bst-ios-row", has_text="Памятка_ЕГЭ_6_разбор.pdf").tap()
            page.wait_for_selector("#boo-file-lightbox .bst-pdf-page-wrap canvas", timeout=15000)
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)

            # 375x667 iPhone SE overflow check
            page.set_viewport_size({"width": 375, "height": 667})
            page.wait_for_timeout(150)
            assert page.evaluate("() => document.documentElement.scrollWidth") <= 376

            # 3) Creator /dashboard
            page.set_viewport_size({"width": 390, "height": 844})
            ctx.clear_cookies()
            ctx.add_cookies(_cookie({"_user_id": str(creator_uid), "_fresh": True}))
            page.goto(f"{base_url}/dashboard", wait_until="networkidle")
            assert page.evaluate("() => document.documentElement.scrollWidth") <= 391
            page.screenshot(path=str(SHOT_DIR / "v3261_5_creator_home.png"))

            browser.close()
    finally:
        server.shutdown()

    assert not page_errors, f"Page errors: {page_errors}"
    assert not console_errors, f"Console errors: {console_errors}"
