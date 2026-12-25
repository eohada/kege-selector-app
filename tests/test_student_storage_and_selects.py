"""Tests for v3.23.0: unified Alt+I (no Dev Role Switcher), BooSelect portal, Student Mini-Storage & TG notify."""
from __future__ import annotations

import io
import os
import re
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _make_app(tmp_path: Path | None = None):
    from app import create_app

    app = create_app()
    app.config.update(
        TESTING=True,
        WTF_CSRF_ENABLED=False,
        SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
    )
    if tmp_path is not None:
        app.root_path = str(tmp_path / "app")
        os.makedirs(app.root_path, exist_ok=True)
    return app


def _login(client, user_id: int):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def test_dev_role_switcher_removed():
    tpl = (ROOT / "templates" / "sandbox" / "components" / "dev_switcher.html").read_text(encoding="utf-8")
    assert "Dev Role Switcher" not in tpl
    assert "BooStudy Dev Tool" not in tpl
    assert "Пользователи не найдены" not in tpl
    assert "_impersonation_modal.html" in tpl


def test_storage_crud_security_inline_xss_and_telegram_notify(tmp_path):
    from app.models import Enrollment, MaterialAsset, Student, User, db
    from app.telegram.notification_templates import render_telegram_notification

    app = _make_app(tmp_path)
    with app.app_context():
        db.create_all()
        teacher = User(username="tutor_st", email="t@st.local", password_hash="x", role="tutor", is_active=True)
        stud1 = User(username="stud_1", email="s1@st.local", password_hash="x", role="student", is_active=True)
        stud2 = User(username="stud_2", email="s2@st.local", password_hash="x", role="student", is_active=True)
        db.session.add_all([teacher, stud1, stud2])
        db.session.flush()

        s1 = Student(user_id=stud1.id, name="Вика", is_active=True)
        s2 = Student(user_id=stud2.id, name="Игорь", is_active=True)
        db.session.add_all([s1, s2])
        db.session.add(Enrollment(student_id=stud1.id, tutor_id=teacher.id, subject="informatics", status="active"))
        db.session.commit()

        # Verify Telegram template renders cleanly
        text, btn = render_telegram_notification(
            user_id=stud1.id,
            kind="storage_file_shared",
            title="Новый файл",
            body="",
            link_url="/storage",
            meta={
                "sender_name": "Олег",
                "file_name": "ege6.pdf",
                "folder_name": "От преподавателя",
                "note": "Повтори до пятницы",
            },
        )
        assert "Новый файл в вашем хранилище" in text
        assert "ege6.pdf" in text
        assert "Повтори до пятницы" in text
        assert btn is not None

        with app.test_client() as client:
            # 1) Student creates folder, renames it, creates note, uploads PDF + SVG + PY
            _login(client, stud1.id)
            r_state = client.get("/storage/api/state")
            assert r_state.status_code == 200
            assert len(r_state.get_json()["folders"]) == 2

            r_fld = client.post("/storage/api/folders", json={"name": "ЕГЭ №6", "color": "amber"})
            assert r_fld.status_code == 201
            fld_id = r_fld.get_json()["folder"]["id"]

            r_pdf = client.post(
                "/storage/api/upload",
                data={"file": (io.BytesIO(b"%PDF-1.4\n%test"), "notes.pdf"), "folder_id": fld_id},
                content_type="multipart/form-data",
            )
            assert r_pdf.status_code == 201
            pdf_asset_id = r_pdf.get_json()["item"]["asset_id"]
            pdf_item_id = r_pdf.get_json()["item"]["id"]

            r_svg = client.post(
                "/storage/api/upload",
                data={"file": (io.BytesIO(b"<svg><script>alert(1)</script></svg>"), "evil.svg"), "folder_id": fld_id},
                content_type="multipart/form-data",
            )
            assert r_svg.status_code == 201
            svg_asset_id = r_svg.get_json()["item"]["asset_id"]

            r_py = client.post(
                "/storage/api/upload",
                data={"file": (io.BytesIO(b"print(42)\n"), "solve.py"), "folder_id": fld_id},
                content_type="multipart/form-data",
            )
            assert r_py.status_code == 201
            py_asset_id = r_py.get_json()["item"]["asset_id"]

            # Inline preview allowed for PDF, forced attachment + nosniff for SVG (XSS protection!)
            rp_pdf = client.get(f"/files/library/{pdf_asset_id}?inline=1")
            assert rp_pdf.status_code == 200
            assert "inline" in (rp_pdf.headers.get("Content-Disposition") or "")
            assert rp_pdf.headers.get("X-Content-Type-Options") == "nosniff"

            rp_svg = client.get(f"/files/library/{svg_asset_id}?inline=1")
            assert rp_svg.status_code == 200
            assert "attachment" in (rp_svg.headers.get("Content-Disposition") or "")
            assert rp_svg.headers.get("X-Content-Type-Options") == "nosniff"

            # Text preview for .py works
            rp_py = client.get(f"/storage/api/file/{py_asset_id}/text-preview")
            assert rp_py.status_code == 200
            assert "print(42)" in rp_py.get_json()["content"]

            # Deleting folder keeps files intact (moved to root)
            assert client.delete(f"/storage/api/folders/{fld_id}").status_code == 200
            st_after = client.get("/storage/api/state").get_json()
            assert any(it["id"] == pdf_item_id and it["folder_id"] == "" for it in st_after["items"])

            # Text note CRUD
            r_note = client.post("/storage/api/notes", json={"title": "Памятка", "content": "for i in range(10):"})
            assert r_note.status_code == 201
            nid = r_note.get_json()["item"]["id"]
            assert client.patch(f"/storage/api/notes/{nid}", json={"content": "updated"}).status_code == 200

            # 2) Security isolation: another student gets 403 on stud1's storage and files
            _login(client, stud2.id)
            assert client.get(f"/storage/api/state?student_user_id={stud1.id}").status_code == 403
            assert client.get(f"/files/library/{pdf_asset_id}?inline=1").status_code == 403
            assert client.get(f"/storage/api/file/{py_asset_id}/text-preview").status_code == 403
            assert client.delete(f"/storage/api/items/{pdf_item_id}", json={"student_user_id": stud1.id}).status_code == 403
            assert client.get("/storage/api/teacher/students").status_code == 403

            # 3) Teacher uploads file to stud1 -> triggers Telegram notification
            _login(client, teacher.id)
            r_ts = client.get("/storage/api/teacher/students")
            assert r_ts.status_code == 200
            assert any(x["student_user_id"] == stud1.id for x in r_ts.get_json()["students"])

            with patch("app.notifications.service.notify_user") as mock_notify:
                r_tup = client.post(
                    "/storage/api/upload",
                    data={
                        "student_user_id": str(stud1.id),
                        "file": (io.BytesIO(b"%PDF-1.4\n"), "teacher_guide.pdf"),
                        "note": "Разбор урока",
                        "notify_telegram": "1",
                    },
                    content_type="multipart/form-data",
                )
                assert r_tup.status_code == 201
                assert mock_notify.called
                assert mock_notify.call_args.kwargs["kind"] == "storage_file_shared"
                assert mock_notify.call_args.kwargs["user_id"] == stud1.id

                # Share existing asset to stud1
                shared_asset = db.session.get(MaterialAsset, r_tup.get_json()["item"]["asset_id"])
                r_share = client.post(
                    "/storage/api/share",
                    json={"asset_id": shared_asset.asset_id, "student_user_ids": [stud1.id], "note": "Ещё раз"},
                )
                assert r_share.status_code == 200
                assert stud1.id in r_share.get_json()["shared_to"]


def test_zero_raw_emojis_in_storage_and_select_assets():
    for rel in (
        "static/js/boo-select.js",
        "static/css/boo-select.css",
        "static/js/student-storage.js",
        "templates/sandbox/student_storage.html",
    ):
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert not re.search(r"[\U0001F300-\U0001FAFF\u274C\u2705]", src), f"Raw emoji in {rel}"
        assert not re.search(r"\b(?:window\.)?(?:alert|confirm|prompt)\s*\(", src), f"Native dialog in {rel}"


def test_playwright_boo_select_portal_storage_and_impersonation_1920():
    pw = pytest.importorskip("playwright.sync_api")
    bs_css = (ROOT / "static" / "css" / "boo-select.css").read_text(encoding="utf-8")
    bs_js = (ROOT / "static" / "js" / "boo-select.js").read_text(encoding="utf-8")
    st_js = (ROOT / "static" / "js" / "student-storage.js").read_text(encoding="utf-8")

    shot_dir = Path("/home/eohada/.gemini/antigravity/brain/76f94624-eeea-4183-99a1-f5151aa64963/scratch")
    shot_dir.mkdir(parents=True, exist_ok=True)

    page_errors = []
    console_errors = []
    with pw.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1920, "height": 1080})
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

        page.set_content(f"""<!doctype html>
        <html lang="ru"><head><meta charset="utf-8"><meta name="csrf-token" content="tok">
        <style>
          body{{margin:0;padding:28px;font-family:Inter,ui-sans-serif,system-ui,sans-serif;background:#f1f5f9;color:#0f172a}}
          {bs_css}
        </style></head>
        <body>
          <div style="display:flex;align-items:center;gap:12px;margin-bottom:20px">
            <h1 style="margin:0;font-size:22px">Моё хранилище</h1>
            <select id="dyn-test-placeholder" style="display:none"><option value="a">A</option></select>
          </div>
          <div id="storage-root"></div>
          <div id="dynamic-slot" style="margin-top:20px"></div>
        </body></html>""")

        page.evaluate("""() => {
            window.__changeEvents = [];
            window.fetch = async (url) => {
                if (url.includes('/storage/api/state')) {
                    return { ok: true, json: async () => ({
                        success: true,
                        student_user_id: 66,
                        student_name: 'Тест: Ученик #1',
                        folders: [
                            { id: 'fld_teacher', name: 'От преподавателя', color: 'indigo', icon: 'ph-chalkboard-teacher', count: 1 },
                            { id: 'fld_notes', name: 'Мои заметки', color: 'emerald', icon: 'ph-note-pencil', count: 1 },
                            { id: 'fld_ege6', name: 'ЕГЭ №6 Черепаха', color: 'amber', icon: 'ph-folder', count: 1 },
                        ],
                        items: [
                            { id: 'i1', kind: 'file', asset_id: 10, folder_id: 'fld_teacher', display_name: 'Шпаргалка ЕГЭ №6.pdf', file_name: 'ege6.pdf', ext: 'pdf', note: 'Повтори перед уроком', formatted_size: '245.1 КБ', source: 'teacher', pinned: true, added_at: '2026-12-26T00:00:00Z', can_inline: true, can_text_preview: false, preview_url: 'about:blank', download_url: '#dl1' },
                            { id: 'i2', kind: 'file', asset_id: 11, folder_id: 'fld_ege6', display_name: 'turtle_solution.py', file_name: 'turtle_solution.py', ext: 'py', note: 'Мой рабочий скрипт', formatted_size: '1.4 КБ', source: 'student', pinned: false, added_at: '2026-12-25T21:00:00Z', can_inline: true, can_text_preview: true, text_preview_url: '/storage/api/file/11/text-preview', download_url: '#dl2' },
                            { id: 'n1', kind: 'note', asset_id: null, folder_id: 'fld_notes', display_name: 'Конспект по циклам', title: 'Конспект по циклам', content: 'for i in range(n): ...', note: 'for i in range(n): ...', ext: 'note', formatted_size: '24 Б', source: 'student', pinned: false, added_at: '2026-12-25T19:00:00Z' },
                        ],
                        counts: { all: 3, teacher: 1, student: 2, pinned: 1, notes: 1 },
                    }) };
                }
                if (url.includes('/text-preview')) {
                    return { ok: true, json: async () => ({ success: true, content: 'from turtle import *\\nfor i in range(4):\\n    fd(100)\\n    rt(90)\\n' }) };
                }
                return { ok: true, json: async () => ({ success: true }) };
            };
        }""")
        page.add_script_tag(content=bs_js)
        page.add_script_tag(content=st_js)
        page.evaluate("() => window.BooStudentStorage.mount(document.getElementById('storage-root'), { studentUserId: 66, isTeacherView: false })")
        page.wait_for_selector(".bst-card", timeout=3000)

        # Verify BooSelect upgraded the dynamically rendered #bst-sort select!
        page.wait_for_selector("#storage-root .boo-select-trigger", timeout=3000)
        page.click("#storage-root .boo-select-trigger")
        page.wait_for_selector("body > .boo-select-menu", timeout=2000)
        assert page.locator("body > .boo-select-menu .boo-select-option").count() == 3
        page.screenshot(path=str(shot_dir / "v3230_1_storage_booselect.png"))

        # Select option "По названию" and verify native hidden select changed
        page.locator("body > .boo-select-menu .boo-select-option", has_text="По названию").click()
        assert page.evaluate("() => document.getElementById('bst-sort').value") == "name"

        # Open text/code preview lightbox
        page.locator(".bst-card", has_text="turtle_solution.py").click()
        page.wait_for_selector("#boo-file-lightbox", timeout=2000)
        page.wait_for_timeout(120)
        assert "from turtle import *" in page.locator("#bst-lb-code").text_content()
        page.screenshot(path=str(shot_dir / "v3230_2_lightbox_code.png"))

        browser.close()
    assert page_errors == [], page_errors
    assert console_errors == [], console_errors
