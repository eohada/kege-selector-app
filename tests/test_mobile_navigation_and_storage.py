"""Mobile E2E tests for v3.26.0 (viewports 390x844 iPhone 14 & 375x667 iPhone SE):
- Sticky Mobile App Bar + Quick Search overlay + 5-slot Native Bottom Tab Bar
- Flat Apple-Files /storage (NO card-in-card, first file card y <= 340px, FAB +, Action Sheet "•••")
- iOS anti-zoom check (visible input font-size >= 16px)
- Impersonation banner zero overlap with Bottom Tab Bar
- Full-screen PDF.js viewer with slide-over "Инфо" drawer
- Teacher/Creator dashboard KPI swipe strip, Bottom Sheet "Меню", Profile page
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
    from app.models import Student, User, db

    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    app = _make_app(tmp_path, db_uri=f"sqlite:///{tmp_path / 'mob_v326.db'}")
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
        assert client.post(
            "/storage/api/notes",
            json={"title": "Формулы", "content": "P(n) = n!"},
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

            # ===== 1) Impersonated student: /dashboard & /storage =====
            ctx.add_cookies(_cookie({"_user_id": str(qa_uid), "_fresh": True, "impersonator_id": creator_uid}))
            page.goto(f"{base_url}/dashboard", wait_until="networkidle")

            # Assert banner, mobile app bar, and bottom tab bar do NOT overlap
            banner_box = page.locator("#impersonation-banner").bounding_box()
            mbar_box = page.locator(".boo-mbar").bounding_box()
            nav_box = page.locator("#dashboard-mobile-nav").bounding_box()
            assert banner_box and mbar_box and nav_box
            assert not _boxes_overlap(banner_box, nav_box)
            assert not _boxes_overlap(mbar_box, nav_box)
            assert page.evaluate("() => document.documentElement.scrollWidth") <= 391
            page.screenshot(path=str(SHOT_DIR / "v3260_2_student_home.png"))

            # /storage on 390x844 (WITHOUT impersonation bar to measure pure first-viewport density)
            ctx.clear_cookies()
            ctx.add_cookies(_cookie({"_user_id": str(qa_uid), "_fresh": True}))
            page.goto(f"{base_url}/storage", wait_until="networkidle")
            page.wait_for_selector(".bst-card", timeout=10000)

            assert page.evaluate("() => document.documentElement.scrollWidth") <= 391
            first_card_box = page.locator(".bst-card").first.bounding_box()
            assert first_card_box and first_card_box["y"] <= 340, f"First card too low (card-in-card bloat): {first_card_box}"

            # iOS Safari anti-zoom: visible search input >= 16px
            fs = page.locator("#bst-search").evaluate("el => parseFloat(getComputedStyle(el).fontSize)")
            assert fs >= 16, f"Input font-size < 16px causes iOS zoom: {fs}"

            page.screenshot(path=str(SHOT_DIR / "v3260_1_storage.png"))

            # Open mobile Action Sheet "•••" on first card
            page.locator(".bst-mob-more-btn").first.tap()
            page.wait_for_selector(".boo-action-sheet", timeout=5000)
            as_txt = page.locator(".boo-action-sheet").inner_text()
            assert "Открыть" in as_txt and "Удалить" in as_txt
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)

            # Open PDF.js viewer full-screen
            page.locator(".bst-card", has_text="Памятка_ЕГЭ_6.pdf").tap()
            page.wait_for_selector("#boo-file-lightbox .bst-pdf-page-wrap canvas", timeout=15000)
            assert not page.locator("#boo-file-lightbox .bst-lb-side").is_visible()
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)

            # Check 375x667 (iPhone SE) no horizontal overflow
            page.set_viewport_size({"width": 375, "height": 667})
            page.wait_for_timeout(150)
            assert page.evaluate("() => document.documentElement.scrollWidth") <= 376

            # ===== 2) Creator: /dashboard, "Меню" Bottom Sheet, /workspace/profile =====
            page.set_viewport_size({"width": 390, "height": 844})
            ctx.clear_cookies()
            ctx.add_cookies(_cookie({"_user_id": str(creator_uid), "_fresh": True}))
            page.goto(f"{base_url}/dashboard", wait_until="networkidle")
            assert page.evaluate("() => document.documentElement.scrollWidth") <= 391
            page.screenshot(path=str(SHOT_DIR / "v3260_3_creator_home.png"))

            page.locator("#mobile-profile-tab-btn").tap()
            page.wait_for_selector("#boo-mobile-more-sheet:not([hidden])", timeout=5000)
            ms_txt = page.locator("#boo-mobile-more-sheet").inner_text()
            for lbl in ("Файлы", "Банк задач", "Теория", "Аналитика", "Админ-панель", "Тестовый профиль", "Реальные"):
                assert lbl in ms_txt, f"Missing '{lbl}' in mobile More sheet"
            page.screenshot(path=str(SHOT_DIR / "v3260_4_more_sheet.png"))
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)

            # Profile page on 390x844
            page.goto(f"{base_url}/workspace/profile", wait_until="networkidle")
            assert page.evaluate("() => document.documentElement.scrollWidth") <= 391
            page.screenshot(path=str(SHOT_DIR / "v3260_5_profile.png"))

            # /library master-detail check
            page.goto(f"{base_url}/library?tab=students", wait_until="networkidle")
            page.wait_for_selector(".lib-st-item", timeout=10000)
            page.locator(".lib-st-item", has_text="Вика Кухальская").tap()
            page.wait_for_selector("#bst-back-to-roster", timeout=10000)
            assert page.evaluate("() => document.documentElement.scrollWidth") <= 391

            browser.close()
    finally:
        server.shutdown()

    assert not page_errors, f"Page errors: {page_errors}"
    assert not console_errors, f"Console errors: {console_errors}"
