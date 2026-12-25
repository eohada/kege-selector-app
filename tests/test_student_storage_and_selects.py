"""Tests for v3.24.0: unified Alt+I, BooSelect, Student Mini-Storage, PDF.js light viewer,
strict teacher student filtering, and QA Bug Report button contrast.
"""
from __future__ import annotations

import io
import os
import re
import threading
import time
import zlib
import struct
from pathlib import Path
from unittest.mock import patch

import pytest
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parent.parent
SHOT_DIR = Path("/home/eohada/.gemini/antigravity/brain/76f94624-eeea-4183-99a1-f5151aa64963/scratch")


def _make_app(tmp_path: Path | None = None, db_uri: str = "sqlite:///:memory:"):
    from app import create_app

    prev_db = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = db_uri
    try:
        app = create_app()
    finally:
        if prev_db is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = prev_db
    app.config.update(
        TESTING=True,
        WTF_CSRF_ENABLED=False,
        SQLALCHEMY_DATABASE_URI=db_uri,
    )
    if tmp_path is not None:
        app.root_path = str(tmp_path / "app")
        # Keep static & template folders pointing to the real repo worktree
        app.template_folder = str(ROOT / "templates")
        app.static_folder = str(ROOT / "static")
        os.makedirs(app.root_path, exist_ok=True)
    return app


def _login(client, user_id: int):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def _make_minimal_pdf() -> bytes:
    """Create a valid 1-page PDF renderable by PDF.js."""
    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        b"5 0 obj\n<< /Length 73 >>\nstream\nBT /F1 24 Tf 72 700 Td (BooStudy EGE #6 Reference PDF) Tj ET\nendstream\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def _make_minimal_png(width: int = 240, height: int = 140) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            raw.extend((79 + (x % 80), 70 + (y % 90), 229))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b"")


def test_dev_role_switcher_removed():
    tpl = (ROOT / "templates" / "sandbox" / "components" / "dev_switcher.html").read_text(encoding="utf-8")
    assert "Dev Role Switcher" not in tpl
    assert "BooStudy Dev Tool" not in tpl
    assert "Пользователи не найдены" not in tpl
    assert "_impersonation_modal.html" in tpl


def test_library_script_tag_closed_and_qa_button_contrast():
    lib = (ROOT / "templates" / "main" / "library.html").read_text(encoding="utf-8")
    assert "</script>\n<script src=\"{{ url_for('static', filename='js/student-storage.js') }}" in lib
    qa = (ROOT / "templates" / "sandbox" / "components" / "_qa_widget.html").read_text(encoding="utf-8")
    assert "background:#e11d48 !important" in qa
    assert "btn-3d" not in qa.split("QA Bug Report")[0].split("<button")[-1]


def test_storage_crud_security_inline_xss_and_telegram_notify(tmp_path):
    from app.models import Enrollment, MaterialAsset, Student, User, db
    from app.telegram.notification_templates import render_telegram_notification

    app = _make_app(tmp_path)
    app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{tmp_path / 'pw.db'}"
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

        text, btn = render_telegram_notification(
            user_id=stud1.id,
            kind="storage_file_shared",
            title="Новый файл",
            body="",
            link_url="/storage",
            meta={
                "sender_name": "Олег",
                "file_name": "ege6.pdf",
                "folder_name": "Памятки и формулы",
                "note": "Повтори до пятницы",
            },
        )
        assert "Новый материал в вашем хранилище" in text
        assert "Папка: <i>Памятки и формулы</i>" in text
        assert "Комментарий: Повтори до пятницы" in text
        # Verify HTML escaping (<>&) and omission of "Папка: Все файлы"
        text_esc, _ = render_telegram_notification(
            user_id=stud1.id,
            kind="storage_file_shared",
            title="Новый материал",
            body="",
            link_url="/storage",
            meta={
                "sender_name": "",
                "file_name": "A & B <test>.pdf",
                "folder_name": "Все файлы",
                "note": "Check <x> & y",
            },
        )
        assert "A &amp; B &lt;test&gt;.pdf" in text_esc
        assert "Check &lt;x&gt; &amp; y" in text_esc
        assert "Папка:" not in text_esc
        assert "ege6.pdf" in text
        assert "Повтори до пятницы" in text
        assert btn is not None

        with app.test_client() as client:
            _login(client, stud1.id)
            r_state = client.get("/storage/api/state")
            assert r_state.status_code == 200
            folders = r_state.get_json()["folders"]
            assert len(folders) == 2
            assert all(f["name"] != "От преподавателя" for f in folders)

            r_fld = client.post("/storage/api/folders", json={"name": "ЕГЭ №6", "color": "amber"})
            assert r_fld.status_code == 201
            fld_id = r_fld.get_json()["folder"]["id"]

            r_pdf = client.post(
                "/storage/api/upload",
                data={"file": (io.BytesIO(_make_minimal_pdf()), "notes.pdf"), "folder_id": fld_id},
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

            rp_pdf = client.get(f"/files/library/{pdf_asset_id}?inline=1")
            assert rp_pdf.status_code == 200
            assert "inline" in (rp_pdf.headers.get("Content-Disposition") or "")
            assert rp_pdf.headers.get("X-Content-Type-Options") == "nosniff"

            rp_svg = client.get(f"/files/library/{svg_asset_id}?inline=1")
            assert rp_svg.status_code == 200
            assert "attachment" in (rp_svg.headers.get("Content-Disposition") or "")
            assert rp_svg.headers.get("X-Content-Type-Options") == "nosniff"

            rp_py = client.get(f"/storage/api/file/{py_asset_id}/text-preview")
            assert rp_py.status_code == 200
            assert "print(42)" in rp_py.get_json()["content"]

            assert client.delete(f"/storage/api/folders/{fld_id}").status_code == 200
            st_after = client.get("/storage/api/state").get_json()
            assert any(it["id"] == pdf_item_id and it["folder_id"] == "" for it in st_after["items"])

            r_note = client.post("/storage/api/notes", json={"title": "Памятка", "content": "for i in range(10):"})
            assert r_note.status_code == 201
            nid = r_note.get_json()["item"]["id"]
            assert client.patch(f"/storage/api/notes/{nid}", json={"content": "updated"}).status_code == 200

            _login(client, stud2.id)
            assert client.get(f"/storage/api/state?student_user_id={stud1.id}").status_code == 403
            assert client.get(f"/files/library/{pdf_asset_id}?inline=1").status_code == 403
            assert client.get(f"/storage/api/file/{py_asset_id}/text-preview").status_code == 403
            assert client.delete(f"/storage/api/items/{pdf_item_id}", json={"student_user_id": stud1.id}).status_code == 403
            assert client.get("/storage/api/teacher/students").status_code == 403

            _login(client, teacher.id)
            r_ts = client.get("/storage/api/teacher/students")
            assert r_ts.status_code == 200
            students = r_ts.get_json()["students"]
            assert any(x["student_user_id"] == stud1.id and x["files_count"] == 3 and x["notes_count"] == 1 for x in students)

            with patch("app.notifications.service.notify_user") as mock_notify:
                r_tup = client.post(
                    "/storage/api/upload",
                    data={
                        "student_user_id": str(stud1.id),
                        "file": (io.BytesIO(_make_minimal_pdf()), "teacher_guide.pdf"),
                        "note": "Разбор урока",
                        "notify_telegram": "1",
                    },
                    content_type="multipart/form-data",
                )
                assert r_tup.status_code == 201
                assert mock_notify.called
                assert mock_notify.call_args.kwargs["kind"] == "storage_file_shared"
                assert mock_notify.call_args.kwargs["user_id"] == stud1.id

                shared_asset = db.session.get(MaterialAsset, r_tup.get_json()["item"]["asset_id"])
                r_share = client.post(
                    "/storage/api/share",
                    json={"asset_id": shared_asset.asset_id, "student_user_ids": [stud1.id], "note": "Ещё раз"},
                )
                assert r_share.status_code == 200
                assert stud1.id in r_share.get_json()["shared_to"]


def test_storage_real_telegram_delivery_and_freshness_no_mocks(tmp_path):
    """End-to-end check without mocking app.notifications.service:
    POST /storage/api/upload (notify_telegram='true') and POST /storage/api/share
    must create real UserNotification + TelegramDelivery rows that pass freshness validation.
    """
    from app.models import (
        Enrollment,
        MaterialAsset,
        Student,
        TelegramDelivery,
        User,
        UserNotification,
        UserProfile,
        db,
    )
    from app.telegram.delivery import validate_delivery_freshness

    app = _make_app(tmp_path)
    with app.app_context():
        db.create_all()
        teacher = User(username="tutor_tg", email="ttg@st.local", password_hash="x", role="tutor", is_active=True)
        stud = User(username="vika_tg", email="vtg@st.local", password_hash="x", role="student", is_active=True)
        db.session.add_all([teacher, stud])
        db.session.flush()
        db.session.add(UserProfile(user_id=stud.id, telegram_chat_id=99887766))
        db.session.add(Student(user_id=stud.id, name="Вика Кухальская", is_active=True))
        db.session.add(Enrollment(student_id=stud.id, tutor_id=teacher.id, subject="informatics", status="active"))
        db.session.commit()

        with app.test_client() as client:
            _login(client, teacher.id)
            r_up = client.post(
                "/storage/api/upload",
                data={
                    "student_user_id": str(stud.id),
                    "file": (io.BytesIO(_make_minimal_pdf()), "Памятка_№27.pdf"),
                    "note": "К разбору на уроке",
                    "notify_telegram": "true",
                },
                content_type="multipart/form-data",
            )
            assert r_up.status_code == 201
            asset_id = r_up.get_json()["item"]["asset_id"]

            notifs = UserNotification.query.filter_by(user_id=stud.id, kind="storage_file_shared").all()
            assert len(notifs) == 1
            assert "Памятка_№27.pdf" in (notifs[0].body or "")

            deliveries = TelegramDelivery.query.filter_by(user_id=stud.id, kind="storage_file_shared").all()
            assert len(deliveries) == 1
            d = deliveries[0]
            ok, reason = validate_delivery_freshness(d)
            assert ok is True, f"Freshness rejected: {reason}"
            payload = d.payload or {}
            msg_text = str(payload.get("text") or "")
            assert "Памятка_№27.pdf" in msg_text
            assert "tutor_tg" not in msg_text, "Must NOT leak raw login username in Telegram message!"
            assert "Папка: Все файлы" not in msg_text, "Must NOT show 'Папка: Все файлы' for root upload!"
            assert "Папка: Корень" not in msg_text, "Must NOT show 'Папка: Корень' for root upload!"
            assert "Комментарий: К разбору на уроке" in msg_text
            assert "📎 <b>Новый материал в вашем хранилище</b>" in msg_text
            assert "/storage" in str(payload.get("reply_markup") or "")
            from datetime import datetime, timezone
            now_utc = datetime.now(timezone.utc)
            next_at = d.next_attempt_at
            if next_at.tzinfo is None:
                next_at = next_at.replace(tzinfo=timezone.utc)
            assert next_at <= now_utc, f"storage_file_shared must be dispatched immediately, got {next_at} > {now_utc}"

            # Share a separate teacher-owned asset -> creates second delivery
            a2 = MaterialAsset(
                owner_user_id=teacher.id,
                title="Шпаргалка.pdf",
                file_name="shpargalka.pdf",
                file_url="/files/library/0",
                storage_path="x",
                is_active=True,
            )
            db.session.add(a2)
            db.session.commit()
            r_share = client.post(
                "/storage/api/share",
                json={"asset_id": a2.asset_id, "student_user_ids": [stud.id], "note": "Справочник", "notify_telegram": True},
            )
            assert r_share.status_code == 200
            deliveries_after = TelegramDelivery.query.filter_by(user_id=stud.id, kind="storage_file_shared").all()
            assert len(deliveries_after) == 2
            assert any("Шпаргалка.pdf" in str((x.payload or {}).get("text") or "") for x in deliveries_after)


def test_teacher_students_filtering_excludes_blocked_pending_creator_and_qa(tmp_path):
    from app.models import Student, User, db
    from app.storage.service import list_teacher_students_with_storage

    app = _make_app(tmp_path)
    app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{tmp_path / 'pw.db'}"
    with app.app_context():
        db.create_all()
        creator = User(username="creator", email="c@st.local", password_hash="x", role="creator", is_active=True)
        real_ok = User(username="vika_k", email="vika@st.local", password_hash="x", role="student", is_active=True, telegram_chat_id=100500)
        blocked = User(username="blocked_s", email="b@st.local", password_hash="x", role="student", is_active=False)
        pending = User(username="pending_s", email="p@st.local", password_hash="x", role="student", is_active=True, custom_status="__pending_approval__")
        qa_pool = User(username="qa_pool_student_1", email="qa1@st.local", password_hash="x", role="student", is_active=True, is_qa_pool=True)
        demo_u = User(username="demo_student", email="d@st.local", password_hash="x", role="student", is_active=True, is_demo_user=True)
        board_qa = User(username="board_tester", email="bq@st.local", password_hash="x", role="student", is_active=True)
        db.session.add_all([creator, real_ok, blocked, pending, qa_pool, demo_u, board_qa])
        db.session.flush()

        db.session.add_all([
            Student(user_id=creator.id, name="Creator", is_active=True),
            Student(user_id=real_ok.id, name="Вика Кухальская", is_active=True),
            Student(user_id=blocked.id, name="Заблокированный", is_active=True),
            Student(user_id=pending.id, name="Заявка", is_active=True),
            Student(user_id=qa_pool.id, name="qa_pool_student_1", is_active=True),
            Student(user_id=demo_u.id, name="Demo Student", is_active=True),
            Student(user_id=board_qa.id, name="QA Board Student", is_active=True),
        ])
        db.session.commit()

        # Upload a file as qa_pool_student_1 and verify exact count = 1 in 'qa' mode
        with app.test_client() as client:
            _login(client, qa_pool.id)
            r = client.post(
                "/storage/api/upload",
                data={"file": (io.BytesIO(_make_minimal_pdf()), "file.pdf")},
                content_type="multipart/form-data",
            )
            assert r.status_code == 201

        real_list = list_teacher_students_with_storage(creator, explicit_mode="real")
        assert [x["username"] for x in real_list] == ["vika_k"]
        assert real_list[0]["tg_linked"] is True

        qa_list = list_teacher_students_with_storage(creator, explicit_mode="qa")
        qa_map = {x["username"]: x for x in qa_list}
        assert "qa_pool_student_1" in qa_map
        assert "demo_student" in qa_map
        assert "board_tester" in qa_map
        assert "vika_k" not in qa_map
        assert "creator" not in qa_map
        assert "blocked_s" not in qa_map
        assert "pending_s" not in qa_map
        assert qa_map["qa_pool_student_1"]["files_count"] == 1

        all_list = list_teacher_students_with_storage(creator, explicit_mode="all")
        # Real students always sorted first
        assert all_list[0]["username"] == "vika_k"
        assert all_list[0]["is_qa"] is False
        assert all(x["username"] not in {"creator", "blocked_s", "pending_s"} for x in all_list)


def test_zero_raw_emojis_in_storage_and_select_assets():
    for rel in (
        "static/js/boo-select.js",
        "static/css/boo-select.css",
        "static/css/student-storage.css",
        "static/js/student-storage.js",
        "templates/sandbox/student_storage.html",
    ):
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert not re.search(r"[\U0001F300-\U0001FAFF\u274C\u2705]", src), f"Raw emoji in {rel}"
        assert not re.search(r"\b(?:window\.)?(?:alert|confirm|prompt)\s*\(", src), f"Native dialog in {rel}"


def test_playwright_storage_pdfjs_and_library_teacher_1920(tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    from app.models import Student, User, db

    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    app = _make_app(tmp_path, db_uri=f"sqlite:///{tmp_path / 'pw.db'}")
    app.config["SESSION_COOKIE_SECURE"] = False
    with app.app_context():
        db.create_all()
        creator = User(username="creator", email="c@pw.local", password_hash="x", role="creator", is_active=True)
        real_s = User(username="vika_k", email="v@pw.local", password_hash="x", role="student", is_active=True, telegram_chat_id=777)
        qa_s = User(username="qa_pool_student_1", email="q@pw.local", password_hash="x", role="student", is_active=True, is_qa_pool=True)
        db.session.add_all([creator, real_s, qa_s])
        db.session.flush()
        db.session.add_all([
            Student(user_id=real_s.id, name="Вика Кухальская", is_active=True),
            Student(user_id=qa_s.id, name="qa_pool_student_1", is_active=True),
        ])
        db.session.commit()
        real_uid = real_s.id
        creator_uid = creator.id

    with app.test_client() as client:
        _login(client, real_uid)
        assert client.post(
            "/storage/api/upload",
            data={"file": (io.BytesIO(_make_minimal_pdf()), "Памятка_ЕГЭ_6.pdf"), "note": "Повторить алгоритм черепахи"},
            content_type="multipart/form-data",
        ).status_code == 201
        assert client.post(
            "/storage/api/upload",
            data={"file": (io.BytesIO(_make_minimal_png()), "схема_графа.png"), "note": "Визуализация дерева"},
            content_type="multipart/form-data",
        ).status_code == 201
        assert client.post(
            "/storage/api/upload",
            data={"file": (io.BytesIO(b"def solve(n):\n    return n * 2\n\nprint(solve(21))\n"), "solution_6.py"), "note": "Рабочее решение"},
            content_type="multipart/form-data",
        ).status_code == 201
        assert client.post(
            "/storage/api/notes",
            json={"title": "Формулы комбинаторики", "content": "Количество перестановок P(n) = n!\nРазмещения A(n, k) = n! / (n - k)!"},
        ).status_code == 201

    server = make_server("127.0.0.1", 0, app)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    # Wait briefly for server ready
    time.sleep(0.2)
    base_url = f"http://127.0.0.1:{port}"
    page_errors = []
    console_errors = []

    try:
        # Serialize real Flask session cookies for both users
        def _cookies_for(uid: int):
            from itsdangerous import URLSafeTimedSerializer
            s = app.session_interface.get_signing_serializer(app)
            token = s.dumps({"_user_id": str(uid), "_fresh": True})
            return [{"name": app.config.get("SESSION_COOKIE_NAME", "session"), "value": token, "domain": "127.0.0.1", "path": "/"}]

        with pw.sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1920, "height": 1080})
            page = ctx.new_page()
            page_errors = []
            console_errors = []
            mjs_requests = []
            pdfjs_mimes = {}
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
            page.on("request", lambda req: mjs_requests.append(req.url) if ".mjs" in req.url else None)
            page.on("response", lambda resp: pdfjs_mimes.setdefault(resp.url.split("/")[-1], resp.headers.get("content-type", "")) if "/vendor/pdfjs/" in resp.url else None)

            # 1) Student /storage
            ctx.add_cookies(_cookies_for(real_uid))
            page.goto(f"{base_url}/storage", wait_until="networkidle")
            page.wait_for_selector(".bst-card", timeout=10000)

            # Ensure no duplicate "От преподавателя" in My Folders
            folder_names = page.locator(".bst-folder-row .bst-nav-main span").all_text_contents()
            assert all(n.strip().lower() != "от преподавателя" for n in folder_names), f"Duplicate folder found: {folder_names}"

            page.screenshot(path=str(SHOT_DIR / "v3240_1_storage_student.png"))

            # 2) Open PDF inside light PDF.js viewer (NO dark Chrome iframe!)
            page.locator(".bst-card", has_text="Памятка_ЕГЭ_6.pdf").click()
            page.wait_for_selector("#boo-file-lightbox .bst-pdf-page-wrap canvas", timeout=15000)
            assert page.locator("#boo-file-lightbox iframe").count() == 0, "Dark Chrome PDF iframe must not exist!"
            assert page.locator("#boo-file-lightbox .bst-lb-side").is_visible()
            page.wait_for_timeout(400)
            page.screenshot(path=str(SHOT_DIR / "v3240_2_pdfjs_light_viewer.png"))
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)

            # 3) Teacher /library?tab=students
            ctx.clear_cookies()
            ctx.add_cookies(_cookies_for(creator_uid))
            page.goto(f"{base_url}/library?tab=students", wait_until="networkidle")
            page.wait_for_selector(".lib-st-item", timeout=10000)
            roster_text = page.locator("#lib-st-list").inner_text()
            assert "Вика Кухальская" in roster_text
            assert "qa_pool_student_1" not in roster_text, "QA student leaked into real mode!"

            # Click student and assert right panel takes >= 65% width and shows real file
            page.locator(".lib-st-item", has_text="Вика Кухальская").click()
            page.wait_for_selector("#lib-st-storage-root .bst-card", timeout=10000)
            ws_box = page.locator(".lib-st-workspace").bounding_box()
            pane_box = page.locator(".lib-st-pane").bounding_box()
            assert ws_box and pane_box and pane_box["width"] >= ws_box["width"] * 0.65, (
                f"Right pane collapsed: pane={pane_box}, ws={ws_box}"
            )
            assert "Выберите ученика слева" not in page.locator("#lib-st-storage-root").inner_text()
            assert "Памятка_ЕГЭ_6.pdf" in page.locator("#lib-st-storage-root").inner_text()

            page.screenshot(path=str(SHOT_DIR / "v3240_3_library_teacher_storages.png"))

            # 4) Verify QA Bug Report button contrast if rendered
            qa_btn = page.locator("#qa-widget-trigger-btn button")
            if qa_btn.count() > 0:
                bg_color = qa_btn.evaluate("el => getComputedStyle(el).backgroundColor")
                assert bg_color == "rgb(225, 29, 72)", f"QA button background washed out: {bg_color}"
            page.screenshot(path=str(SHOT_DIR / "v3240_4_library_search_qa.png"))

            browser.close()
    finally:
        server.shutdown()

    assert not mjs_requests, f"Unexpected .mjs requests: {mjs_requests}"
    assert "javascript" in pdfjs_mimes.get("pdf.min.js", "").lower(), f"Bad MIME for pdf.min.js: {pdfjs_mimes}"
    assert "javascript" in pdfjs_mimes.get("pdf.worker.min.js", "").lower(), f"Bad MIME for pdf.worker.min.js: {pdfjs_mimes}"
    assert not page_errors, f"Page errors: {page_errors}"
    assert not console_errors, f"Console errors: {console_errors}"
