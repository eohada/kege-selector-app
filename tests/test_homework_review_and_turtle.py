"""Tests for v3.17.0: Homework Review status strip, Python turtle prelude & viewport, /admin/users avatar 404 fix."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _make_app():
    from app import create_app

    app = create_app()
    app.config.update(
        TESTING=True,
        WTF_CSRF_ENABLED=False,
        SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
    )
    return app


def test_turtle_prelude_size_and_rewrite():
    from app.sandbox.turtle_prelude import has_turtle_usage, prepare_turtle_code

    sample = "from turtle import *\ntracer(0)\nfd(50)\nrt(90)\nfd(30)\ndone()\n"
    assert has_turtle_usage(sample) is True
    assert has_turtle_usage("print('hello')") is False

    exec_code, used = prepare_turtle_code(sample)
    assert used is True
    assert "from turtle import" not in exec_code
    assert len(exec_code.encode("utf-8")) <= 24_000


def _run_in_real_python_runner(source: str, tmp_path: Path) -> dict:
    """Execute code inside the exact PYTHON_RUNNER restricted safe_builtins engine."""
    import subprocess
    import sys

    from app.sandbox.python_runner import PYTHON_RUNNER

    tmp_path.mkdir(parents=True, exist_ok=True)
    runner_script = tmp_path / "_run_sandbox.py"
    runner_script.write_text(PYTHON_RUNNER, encoding="utf-8")
    work_dir = tmp_path / "work"
    work_dir.mkdir(exist_ok=True)
    proc = subprocess.run(
        [sys.executable, str(runner_script)],
        input=json.dumps({"code": source, "input": "", "readonly_files": []}, ensure_ascii=False),
        text=True,
        capture_output=True,
        cwd=str(work_dir),
        timeout=15,
    )
    created_files = []
    for p in sorted(work_dir.iterdir()):
        if p.is_file() and not p.name.startswith("."):
            created_files.append({
                "name": p.name,
                "content_b64": base64.b64encode(p.read_bytes()).decode("ascii"),
            })
    return {
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "returncode": proc.returncode,
        "turtle_b64": None,
        "created_files": created_files,
    }


def test_turtle_prelude_runs_in_python_runner_10k_dots_and_alias(tmp_path):
    from app.sandbox.turtle_prelude import (
        TURTLE_DATA_FILENAME,
        extract_turtle_payload,
        prepare_turtle_code,
    )

    code_star = """from turtle import *
tracer(0)
begin_fill()
for _ in range(4):
    fd(100)
    rt(90)
end_fill()
circle(20, 180)
circle(-15, 90)
up()
for a in range(-50, 50):
    for b in range(-50, 50):
        goto(a * 10, b * 10)
        dot(4, 'red')
Screen()
done()
"""
    exec_code, used = prepare_turtle_code(code_star)
    assert used is True
    assert len(exec_code.encode("utf-8")) <= 24_000

    res = _run_in_real_python_runner(exec_code, tmp_path / "case1")
    assert res["stderr"] == "", f"Unexpected stderr: {res['stderr']}"

    extracted = extract_turtle_payload(res, used_prelude=used)
    assert extracted["stdout"].strip() == ""
    assert all(f.get("name") != TURTLE_DATA_FILENAME for f in extracted["created_files"])

    td = extracted["turtle_data"]
    assert isinstance(td, dict)
    assert td["stats"]["dots"] == 10_000
    assert td["stats"]["polygons"] == 1
    assert td["stats"]["lines"] >= 4
    # First segment went fd(100) right along +X from (0,0) -> (100,0), then rt(90) -> down along -Y to (100,-100)
    assert td["lines"][0][:4] == [0, 0, 100, 0]
    assert td["lines"][1][:4] == [100, 0, 100, -100]

    # Test alias + Turtle() instance API
    code_alias = """import turtle as t
p = t.Turtle()
p.left(90)
p.forward(40)
p.dot(6, 'blue')
"""
    exec_alias, used_alias = prepare_turtle_code(code_alias)
    assert used_alias is True
    (tmp_path / "case2").mkdir(exist_ok=True)
    res_alias = _run_in_real_python_runner(exec_alias, tmp_path / "case2")
    assert res_alias["stderr"] == "", f"Unexpected stderr: {res_alias['stderr']}"
    ext_alias = extract_turtle_payload(res_alias, used_prelude=used_alias)
    assert ext_alias["turtle_data"] is not None
    assert ext_alias["turtle_data"]["stats"]["dots"] == 1
    # Heading 90 deg = +Y up
    assert ext_alias["turtle_data"]["lines"][0][:4] == [0, 0, 0, 40]


def test_detect_turtle_image_mime_svg_and_png():
    from app.sandbox.turtle_prelude import detect_turtle_image_mime

    svg_b64 = base64.b64encode(b'<svg xmlns="http://www.w3.org/2000/svg"></svg>').decode()
    png_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n").decode()
    assert detect_turtle_image_mime(svg_b64) == "image/svg+xml"
    assert detect_turtle_image_mime(png_b64) == "image/png"
    assert detect_turtle_image_mime(None) is None


def test_homework_status_strip_renders_honest_badges():
    app = _make_app()
    header_tpl = app.jinja_env.get_template("sandbox/partials/trainer_os/header.html")

    hw_ws = {
        "assignment_title": "Домашка ЕГЭ №6",
        "assignment_task_id": 101,
        "task_count": 6,
        "completed_task_count": 5,
        "return_url": "/submissions",
        "return_to_lesson": False,
        "can_review": True,
        "can_edit": False,
        "submission_can_submit": False,
        "submission_meta": {"is_returned": False, "returned_task_count": 0},
        "tasks_nav": [
            {"assignment_task_id": 101, "position": 1, "url": "#1", "nav_status": "correct", "score": 1, "max_score": 1, "is_reviewed": True},
            {"assignment_task_id": 102, "position": 2, "url": "#2", "nav_status": "wrong", "score": 0, "max_score": 1, "is_reviewed": True},
            {"assignment_task_id": 103, "position": 3, "url": "#3", "nav_status": "partial", "score": 1, "max_score": 2, "is_reviewed": True},
            {"assignment_task_id": 104, "position": 4, "url": "#4", "nav_status": "returned", "score": 0, "max_score": 1, "is_reviewed": True},
            {"assignment_task_id": 105, "position": 5, "url": "#5", "nav_status": "pending_review", "score": None, "max_score": 1, "is_reviewed": False},
            {"assignment_task_id": 106, "position": 6, "url": "#6", "nav_status": "unanswered", "score": None, "max_score": 1, "is_reviewed": False},
        ],
    }

    with app.test_request_context("/task-workspace/?context_type=submission_task&context_id=1"):
        html = header_tpl.render(
            homework_mode=True,
            review_mode=True,
            room_mode=True,
            sandbox_mode=False,
            homework_workspace=hw_ws,
            current_user=type("U", (), {"is_authenticated": True, "role": "creator", "is_creator": lambda self: True})(),
        )

    assert "Зачтено" not in html
    assert "is-status-correct" in html
    assert "is-status-wrong" in html
    assert "is-status-partial" in html
    assert "is-status-returned" in html
    assert "is-status-pending_review" in html
    assert "Дораб." in html
    assert "Пров." in html
    assert "1/1" in html
    assert "0/1" in html
    assert "1/2" in html
    assert 'id="hw-status-summary-bar"' in html
    assert 'id="hw-sum-correct">1<' in html
    assert 'id="hw-sum-wrong">2<' in html
    assert 'id="hw-sum-pending">2<' in html
    assert 'data-nav-status="wrong"' in html


def test_task_workspace_run_api_returns_turtle_data_and_strips_internal_file():
    from app.models import User, db

    app = _make_app()
    fake_turtle = {"bg": "white", "bbox": [0, 0, 50, 50], "palette": ["red"], "lines": [], "polygons": [], "dots": [[2, 0, 0, 0, 10, 10]], "texts": [], "stats": {"lines": 0, "dots": 2, "polygons": 0}}
    fake_b64 = base64.b64encode(json.dumps(fake_turtle).encode("utf-8")).decode()

    with app.app_context():
        db.create_all()
        user = User(username="hw_runner_t", email="hw@test.local", password_hash="x", role="creator", is_active=True)
        db.session.add(user)
        db.session.commit()
        user_id = user.id

        fake_ctx = type(
            "Ctx",
            (),
            {
                "student_user_id": user_id,
                "task_id": 42,
                "context_type": "submission_task",
                "context_id": 7,
                "assignment_task_id": 11,
                "submission_id": 7,
                "can_edit": False,
            },
        )()

        with app.test_client() as client:
            with client.session_transaction() as sess:
                sess["_user_id"] = str(user_id)
                sess["_fresh"] = True
            with (
                patch("app.task_workspace.routes.resolve_workspace_context", return_value=fake_ctx),
                patch("app.task_workspace.routes._collect_sandbox_files", return_value=([("data.txt", b"1 2 3", True)], [])),
                patch("app.task_workspace.routes.run_python_sandbox_detailed", return_value={
                    "stdout": "[turtle] Код выполнен. В программе нет видимых линий или точек.",
                    "stderr": "",
                    "turtle_b64": None,
                    "created_files": [{"name": "__bt_vec__.json", "content_b64": fake_b64}],
                }) as mock_runner,
            ):
                resp = client.post(
                    "/task-workspace/api/run",
                    json={
                        "context_type": "submission_task",
                        "context_id": 7,
                        "assignment_task_id": 11,
                        "code": "from turtle import *\ndot(4, 'red')\n",
                    },
                )
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["success"] is True
    assert data["turtle_data"]["stats"]["dots"] == 2
    assert data["created_files"] == []
    assert data["stdout"] == ""
    assert mock_runner.call_args.kwargs["task_files"] == [("data.txt", b"1 2 3", True)]


def test_admin_users_missing_avatar_falls_back_to_initials():
    from app.models import User, db

    app = _make_app()
    with app.app_context():
        db.create_all()
        admin = User(username="creator_t", email="c@test.local", password_hash="x", role="creator", is_active=True, avatar_url="/avatars/missing_999.jpg")
        student = User(username="stud_t", email="s@test.local", password_hash="x", role="student", is_active=True, avatar_url="/avatars/exists_1.png")
        db.session.add_all([admin, student])
        db.session.commit()
        admin_id, student_id = admin.id, student.id

        av_dir = Path(app.root_path) / "static" / "uploads" / "avatars"
        tmp_dir = Path("/tmp/test_boo_avatars_v317")
        tmp_dir.mkdir(parents=True, exist_ok=True)
        (tmp_dir / "exists_1.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        app.config["AVATAR_UPLOAD_ROOT"] = str(tmp_dir)

        with app.test_client() as client:
            with client.session_transaction() as sess:
                sess["_user_id"] = str(admin_id)
                sess["_fresh"] = True
            resp = client.get("/admin/users")

        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert "/avatars/missing_999.jpg" not in html
        assert "/avatars/exists_1.png" in html
        # Confirm DB field was NOT mutated
        assert db.session.get(User, admin_id).avatar_url == "/avatars/missing_999.jpg"
        assert db.session.get(User, student_id).avatar_url == "/avatars/exists_1.png"


def test_playwright_turtle_viewport_10k_dots_and_board_export():
    pw = pytest.importorskip("playwright.sync_api")
    js_path = ROOT / "static" / "js" / "trainer-os" / "turtle-viewport.js"
    js_src = js_path.read_text(encoding="utf-8")

    # Generate 10,000-dot payload (100x100 grid)
    coords = []
    for a in range(-50, 50):
        for b in range(-50, 50):
            coords.extend([a * 10, b * 10])
    payload = {
        "bg": "#ffffff",
        "bbox": [-510, -510, 500, 500],
        "palette": ["#dc2626", "#0f172a"],
        "lines": [[-400, -400, 400, -400, 2, 1], [400, -400, 400, 400, 2, 1], [400, 400, -400, 400, 2, 1], [-400, 400, -400, -400, 2, 1]],
        "polygons": [],
        "dots": [[2.0, 0, *coords]],
        "texts": [],
        "stats": {"lines": 4, "dots": 10000, "polygons": 0},
    }

    page_errors = []
    console_errors = []
    with pw.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

        page.set_content("<!doctype html><html><body><div id='slot' style='width:680px'></div></body></html>")
        page.evaluate(
            """() => {
                window.__boardCalls = [];
                window.BooCanvasOverlay = {
                    insertImageDataUrl(url, name) {
                        window.__boardCalls.push({ prefix: String(url).slice(0, 22), len: String(url).length, name });
                    }
                };
            }"""
        )
        page.add_script_tag(content=js_src)
        result = page.evaluate(
            """(data) => {
                const slot = document.getElementById('slot');
                const api = window.BooTurtleViewport.mount(slot, data);
                const canvas = api.canvas;
                const ctx = canvas.getContext('2d');
                const pixels = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
                let nonWhite = 0;
                for (let i = 0; i < pixels.length; i += 4) {
                    if (pixels[i] < 250 || pixels[i+1] < 250 || pixels[i+2] < 250) nonWhite++;
                }
                const pctBefore = api.getZoomPercent();
                api.setZoomFactor(2);
                const pctAfter = api.getZoomPercent();
                const statsText = slot.querySelector('.boo-tv-footer').textContent;
                slot.querySelector('[data-action="send-to-board"]').click();
                const toastText = slot.querySelector('.boo-tv-footer').textContent;
                return {
                    nonWhite,
                    pctBefore,
                    pctAfter,
                    statsText,
                    toastText,
                    boardCalls: window.__boardCalls,
                };
            }""",
            payload,
        )
        browser.close()

    assert page_errors == []
    assert console_errors == []
    assert result["nonWhite"] > 1000
    assert result["pctAfter"] > result["pctBefore"]
    assert "10000 точек" in result["statsText"]
    assert "Добавлено на доску" in result["toastText"]
    assert len(result["boardCalls"]) == 1
    assert result["boardCalls"][0]["prefix"] == "data:image/png;base64,"
    assert result["boardCalls"][0]["name"] == "turtle_ege6.png"
    assert result["boardCalls"][0]["len"] > 1000
