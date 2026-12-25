"""Mobile E2E tests for v3.25.0 (viewport 390x844, is_mobile=True, has_touch=True):
- Impersonation banner positioned at top (zero overlap with Bottom Nav)
- 5-slot Bottom Nav + Bottom Sheet "Меню" with 100% sidebar sections & "Тестовый профиль"
- Mobile responsive /storage, /library master-detail, and full-screen PDF.js viewer with "Инфо" drawer
- Student dashboard hero button "Открыть теорию" stays centered inside its pill
"""
from __future__ import annotations

import io
import os
import re
import threading
import time
from pathlib import Path

import pytest
from werkzeug.serving import make_server

from tests.test_student_storage_and_selects import _make_app, _make_minimal_pdf, _make_minimal_png, _login

ROOT = Path(__file__).resolve().parent.parent
SHOT_DIR = Path("/home/eohada/.gemini/antigravity/brain/76f94624-eeea-4183-99a1-f5151aa64963/scratch")


def test_mobile_nav_assets_have_zero_emojis_and_native_dialogs():
    for rel in (
        "static/css/mobile-nav-v325.css",
        "templates/sandbox/components/_impersonation_banner.html",
    ):
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert not re.search(r"[\U0001F300-\U0001FAFF\u274C\u2705]", src), f"Raw emoji in {rel}"
        assert not re.search(r"\b(?:window\.)?(?:alert|confirm|prompt)\s*\(", src), f"Native dialog in {rel}"


def test_playwright_mobile_390x844_creator_and_impersonated_student(tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    from app.models import Student, User, db

    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    app = _make_app(tmp_path, db_uri=f"sqlite:///{tmp_path / 'mob.db'}")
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
        db.session.commit()
        creator_uid = creator.id
        qa_uid = qa_s.id

    with app.test_client() as client:
        _login(client, qa_uid)
        assert client.post(
            "/storage/api/upload",
            data={"file": (io.BytesIO(_make_minimal_pdf()), "Памятка_ЕГЭ_6.pdf"), "note": "Повторить к уроку"},
            content_type="multipart/form-data",
        ).status_code == 201
        assert client.post(
            "/storage/api/upload",
            data={"file": (io.BytesIO(_make_minimal_png()), "схема.png"), "note": "Картинка"},
            content_type="multipart/form-data",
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

            # ===== 1) Impersonated student on /dashboard =====
            ctx.add_cookies(_cookie({"_user_id": str(qa_uid), "_fresh": True, "impersonator_id": creator_uid}))
            page.goto(f"{base_url}/dashboard", wait_until="networkidle")

            # Assert banner & bottom nav do NOT overlap
            banner = page.locator("#impersonation-banner")
            nav = page.locator("#dashboard-mobile-nav")
            assert banner.is_visible() and nav.is_visible()
            b_box = banner.bounding_box()
            n_box = nav.bounding_box()
            assert b_box and n_box and not _boxes_overlap(b_box, n_box), f"Overlap! banner={b_box}, nav={n_box}"

            # Assert "Открыть теорию" text stays inside button left boundary
            theory_btn = page.locator(".student-dashboard-actions a", has_text="Открыть теорию").first
            if theory_btn.count() > 0:
                clipped = theory_btn.evaluate("""el => {
                    const r = el.getBoundingClientRect();
                    const range = document.createRange();
                    range.selectNodeContents(el);
                    const tr = range.getBoundingClientRect();
                    return { leftDiff: tr.left - r.left, scrollOverflow: el.scrollWidth - el.clientWidth };
                }""")
                assert clipped["leftDiff"] >= -1.5, f"Theory button text clips left: {clipped}"

            page.screenshot(path=str(SHOT_DIR / "v3250_1_mobile_student_home_imp.png"))

            # Tap "Меню" to confirm all student sections appear
            page.locator("#mobile-profile-tab-btn").tap()
            page.wait_for_selector("#boo-mobile-more-sheet:not([hidden])", timeout=5000)
            sheet_txt = page.locator("#boo-mobile-more-sheet").inner_text()
            for label in ("Теория", "Аналитика", "Программа", "Профиль"):
                assert label in sheet_txt, f"Missing '{label}' in student mobile sheet"
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)

            # Tap "Хранилище" in bottom nav -> navigates cleanly to /storage
            page.locator("#dashboard-mobile-nav a", has_text="Хранилище").tap()
            page.wait_for_url("**/storage", timeout=10000)
            page.wait_for_selector(".bst-card", timeout=10000)
            sw = page.evaluate("() => document.documentElement.scrollWidth")
            assert sw <= 394, f"Horizontal overflow on mobile /storage: scrollWidth={sw}"
            page.screenshot(path=str(SHOT_DIR / "v3250_3_mobile_storage.png"))

            # Tap PDF -> full-screen PDF.js viewer (info panel hidden by default, opens on "Инфо")
            page.locator(".bst-card", has_text="Памятка_ЕГЭ_6.pdf").tap()
            page.wait_for_selector("#boo-file-lightbox .bst-pdf-page-wrap canvas", timeout=15000)
            assert not page.locator("#boo-file-lightbox .bst-lb-side").is_visible()
            page.wait_for_timeout(300)
            page.screenshot(path=str(SHOT_DIR / "v3250_4_mobile_pdfjs.png"))
            page.locator("#bst-lb-info-toggle").tap()
            assert page.locator("#boo-file-lightbox .bst-lb-side").is_visible()
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)

            # ===== 2) Creator on /dashboard & /library =====
            ctx.clear_cookies()
            ctx.add_cookies(_cookie({"_user_id": str(creator_uid), "_fresh": True}))
            page.goto(f"{base_url}/dashboard", wait_until="networkidle")
            sw_c = page.evaluate("() => document.documentElement.scrollWidth")
            assert sw_c <= 394, f"Horizontal overflow on creator mobile dashboard: {sw_c}"

            page.locator("#mobile-profile-tab-btn").tap()
            page.wait_for_selector("#boo-mobile-more-sheet:not([hidden])", timeout=5000)
            c_sheet_txt = page.locator("#boo-mobile-more-sheet").inner_text()
            for label in ("Файлы", "Банк задач", "Теория", "Аналитика", "Админ-панель", "Тестовый профиль"):
                assert label in c_sheet_txt, f"Missing '{label}' in creator mobile sheet"
            page.screenshot(path=str(SHOT_DIR / "v3250_2_mobile_creator_more_sheet.png"))

            # Tap "Тестовый профиль" -> opens unified impersonation modal
            page.locator("#boo-mobile-more-sheet button", has_text="Тестовый профиль").tap()
            page.wait_for_selector("#impersonation-modal:not(.hidden)", timeout=5000)
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)

            # Mobile /library master-detail
            page.goto(f"{base_url}/library?tab=students", wait_until="networkidle")
            page.wait_for_selector(".lib-st-item", timeout=10000)
            assert not page.locator(".lib-st-workspace").evaluate("el => el.classList.contains('is-student-open')")
            page.locator(".lib-st-item", has_text="Вика Кухальская").tap()
            page.wait_for_selector("#bst-back-to-roster", timeout=10000)
            assert page.locator("#bst-back-to-roster").is_visible()
            sw_lib = page.evaluate("() => document.documentElement.scrollWidth")
            assert sw_lib <= 394, f"Horizontal overflow on mobile /library: {sw_lib}"

            browser.close()
    finally:
        server.shutdown()

    assert not page_errors, f"Page errors: {page_errors}"
    assert not console_errors, f"Console errors: {console_errors}"
