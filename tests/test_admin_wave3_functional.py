from __future__ import annotations

import os
import py_compile
import re
import subprocess
import threading
import uuid
from pathlib import Path

import pytest
from jinja2 import Environment

REPO_ROOT = Path(__file__).resolve().parent.parent


def _build_wave3_app():
    from app import create_app
    from app.models import AuditLog, User, UserRole, db
    from core.db_models import (
        AiLabKnowledgeEntry,
        AiLabKnowledgeSource,
        AiLabPromptVersion,
        TaskReview,
        Tasks,
        Tester,
        Topic,
        task_topics,
    )

    app = create_app()
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False
    app.config["SESSION_COOKIE_SECURE"] = False
    app.config["AI_LAB_ENABLED"] = "false"

    with app.app_context():
        db.create_all()
        creator = User(username="w3_creator", email="w3c@boostudy.ru", password_hash="x", role="creator", is_active=True)
        student = User(username="w3_student", email="w3s@boostudy.ru", password_hash="x", role="student", is_active=True)
        db.session.add_all([creator, student])
        db.session.flush()
        for u in (creator, student):
            db.session.add(UserRole(user_id=u.id, role=u.role))

        t1 = Tasks(task_number=16, content_html="<p>Условие <b>рекурсии</b> F(n) = F(n-1) + 2</p>", answer="42", is_active=True)
        t2 = Tasks(task_number=24, content_html="<p>Текстовый файл содержит <code>ABC</code></p>", answer="15", is_active=True)
        t3 = Tasks(task_number=5, content_html="<p>Автомат строит двоичную запись числа N</p>", answer="7", is_active=True)
        db.session.add_all([t1, t2, t3])
        db.session.flush()

        db.session.add(TaskReview(task_id=t1.task_id, status="ok", notes="Проверено вручную", reviewer_user_id=creator.id))
        db.session.add(TaskReview(task_id=t2.task_id, status="fix", notes="Поправить форматирование", reviewer_user_id=creator.id))

        top_a = Topic(name="Рекурсия", description="Алгоритмы с рекурсивным вызовом")
        top_b = Topic(name="Рекурсия (дубль)", description="Дублирующая тема для слияния")
        top_empty = Topic(name="Пустая тема", description="Пока без задач")
        db.session.add_all([top_a, top_b, top_empty])
        db.session.flush()

        # Shared task t1 in both topics to test deduping on merge, plus unique t2 in top_b
        db.session.execute(task_topics.insert().values(task_id=t1.task_id, topic_id=top_a.topic_id))
        db.session.execute(task_topics.insert().values(task_id=t1.task_id, topic_id=top_b.topic_id))
        db.session.execute(task_topics.insert().values(task_id=t2.task_id, topic_id=top_b.topic_id))

        sim1 = Tester(
            tester_id=str(uuid.uuid4()),
            name="QA-Bot-Alpha",
            ip_address="127.0.0.1",
            session_id="sess-alpha",
            user_agent="BooStudyQA/1.0",
            is_active=True,
        )
        sim2 = Tester(
            tester_id=str(uuid.uuid4()),
            name="QA-Bot-Beta",
            ip_address="10.0.0.5",
            user_agent="BooStudyQA/2.0",
            is_active=False,
        )
        db.session.add_all([sim1, sim2])
        db.session.flush()
        db.session.add(AuditLog(tester_id=sim1.tester_id, action="qa_ping", entity="Tester", status="SUCCESS", ip_address="127.0.0.1"))
        db.session.add(AiLabPromptVersion(version_no=1, prompt_name="hw_eval", content="Тестовая инструкция"))
        db.session.add(AiLabKnowledgeSource(
            source_key="fipi-test",
            edition="2026",
            title="ФИПИ тест",
            publisher="ФИПИ",
            url="https://example.org",
        ))
        db.session.add(AiLabKnowledgeEntry(stable_key="entry-python-basics", entry_kind="concept"))

        db.session.commit()

        return app, {
            "creator_id": creator.id,
            "student_id": student.id,
            "t1_id": t1.task_id,
            "t2_id": t2.task_id,
            "t3_id": t3.task_id,
            "top_a_id": top_a.topic_id,
            "top_b_id": top_b.topic_id,
            "top_empty_id": top_empty.topic_id,
            "sim1_id": sim1.tester_id,
            "sim2_id": sim2.tester_id,
        }


def test_wave3_syntax_and_static_hygiene():
    py_compile.compile(str(REPO_ROOT / "app" / "admin" / "wave3_api.py"), doraise=True)
    py_compile.compile(str(REPO_ROOT / "app" / "admin" / "routes.py"), doraise=True)

    templates = [
        REPO_ROOT / "templates" / "sandbox" / "admin" / "topics.html",
        REPO_ROOT / "templates" / "sandbox" / "admin" / "task_formator.html",
        REPO_ROOT / "templates" / "sandbox" / "admin" / "tester_entities.html",
        REPO_ROOT / "templates" / "sandbox" / "ai_lab.html",
    ]
    env = Environment()
    for tpl in templates:
        src = tpl.read_text(encoding="utf-8")
        env.parse(src)
        # No native browser dialogs
        bad_dialogs = re.findall(r"(?<!AdminV2\.)\b(?:alert|confirm|prompt)\s*\(", src)
        assert not bad_dialogs, f"Native dialog in {tpl.name}: {bad_dialogs}"
        # Check inline <script> parses cleanly in browser-like vm.Script (no Jinja inside JS check for non-dynamic scripts)
        scripts = re.findall(r"<script[^>]*>([\s\S]*?)</script>", src)
        for idx, js in enumerate(scripts):
            if "{{" in js or "{%" in js:
                continue
            proc = subprocess.run(
                ["node", "-e", "const vm = require('vm'); let s=''; process.stdin.on('data',d=>s+=d).on('end',()=>new vm.Script(s));"],
                input=js,
                text=True,
                capture_output=True,
            )
            assert proc.returncode == 0, f"JS syntax error in {tpl.name} script #{idx}: {proc.stderr}"


def test_wave3_rbac_student_blocked():
    app, ids = _build_wave3_app()
    with app.test_client() as tc:
        with tc.session_transaction() as sess:
            sess["_user_id"] = str(ids["student_id"])
            sess["_fresh"] = True

        assert tc.get(f"/admin/topics/{ids['top_a_id']}/tasks").status_code in (302, 403)
        assert tc.get("/admin/topics/search-tasks?q=ABC").status_code in (302, 403)
        assert tc.post(f"/admin/topics/{ids['top_a_id']}/tasks/link", json={"task_id": ids["t3_id"]}).status_code in (302, 403)
        assert tc.post(f"/admin/topics/{ids['top_a_id']}/tasks/unlink", json={"task_id": ids["t1_id"]}).status_code in (302, 403)
        assert tc.post("/admin/topics/merge", json={"source_topic_id": ids["top_b_id"], "target_topic_id": ids["top_a_id"]}).status_code in (302, 403)
        assert tc.post("/admin/topics/bulk-delete", json={"topic_ids": [ids["top_empty_id"]]}).status_code in (302, 403)
        assert tc.get("/admin/topics/export.csv").status_code in (302, 403)

        assert tc.get(f"/admin/tester-entities/{ids['sim1_id']}/details").status_code in (302, 403)
        assert tc.post(f"/admin/tester-entities/{ids['sim1_id']}/update", json={"name": "hack"}).status_code in (302, 403)
        assert tc.post(f"/admin/tester-entities/{ids['sim1_id']}/duplicate").status_code in (302, 403)
        assert tc.post(f"/admin/tester-entities/{ids['sim1_id']}/toggle").status_code in (302, 403)
        assert tc.get("/admin/tester-entities/export.csv").status_code in (302, 403)

        assert tc.get("/admin/ai-lab/status").status_code in (302, 403)
        assert tc.get("/admin/ai-lab/preview?kind=prompt").status_code in (302, 403)


def test_wave3_backend_crud_security_and_423_guard(monkeypatch):
    from app.models import AuditLog, db
    from core.db_models import TaskReview, Tester, Topic

    secret_val = "SUPER_SECRET_DO_NOT_LEAK_12345"
    monkeypatch.setenv("GIGACHAT_AUTH_KEY", secret_val)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-openai-99999")

    app, ids = _build_wave3_app()
    with app.test_client() as tc:
        with tc.session_transaction() as sess:
            sess["_user_id"] = str(ids["creator_id"])
            sess["_fresh"] = True

        # --- TOPICS ---
        r = tc.get(f"/admin/topics/{ids['top_a_id']}/tasks")
        assert r.status_code == 200
        js = r.get_json()
        assert js["ok"] is True and js["topic"]["tasks_count"] == 1
        assert js["tasks"][0]["task_id"] == ids["t1_id"]

        r = tc.get(f"/admin/topics/search-tasks?q=двоичную&exclude_topic_id={ids['top_a_id']}")
        assert r.status_code == 200
        found = r.get_json()["tasks"]
        assert any(t["task_id"] == ids["t3_id"] and not t["already_linked"] for t in found)

        r = tc.post(f"/admin/topics/{ids['top_a_id']}/tasks/link", json={"task_id": ids["t3_id"]})
        assert r.status_code == 200 and r.get_json()["tasks_count"] == 2

        r = tc.post(f"/admin/topics/{ids['top_a_id']}/tasks/unlink", json={"task_id": ids["t3_id"]})
        assert r.status_code == 200 and r.get_json()["tasks_count"] == 1

        # Merge top_b (t1, t2) -> top_a (t1): expects t1 deduped, t2 moved -> total 2, top_b deleted!
        from unittest.mock import patch
        with patch("app.admin.wave3_api.audit_logger.log") as mock_log:
            r = tc.post("/admin/topics/merge", json={"source_topic_id": ids["top_b_id"], "target_topic_id": ids["top_a_id"]})
            assert r.status_code == 200
            mjs = r.get_json()
            assert mjs["moved_count"] == 1 and mjs["deduped_count"] == 1 and mjs["target_tasks_count"] == 2
            assert any(call.kwargs.get("action") == "topics_merge" and call.kwargs.get("entity_id") == ids["top_a_id"] for call in mock_log.call_args_list)
        with app.app_context():
            assert db.session.get(Topic, ids["top_b_id"]) is None

        r = tc.post("/admin/topics/bulk-delete", json={"topic_ids": [ids["top_empty_id"]]})
        assert r.status_code == 200 and ids["top_empty_id"] in r.get_json()["deleted_ids"]

        rcsv = tc.get("/admin/topics/export.csv")
        assert rcsv.status_code == 200 and rcsv.get_data(as_text=True).startswith("\ufeff")

        # --- TASK FORMATOR ---
        import json as _json
        html_tf = tc.get("/admin/task-formator").get_data(as_text=True)
        assert _json.dumps("Проверено вручную").strip('"') in html_tf or "Проверено вручную" in html_tf
        assert "needs_fix" in html_tf  # normalized from 'fix'
        r = tc.post("/admin/task-formator/status", json={"task_id": ids["t3_id"], "status": "needs_fix", "notes": "Нужна картинка"})
        assert r.status_code == 200 and r.get_json()["notes"] == "Нужна картинка"
        with app.app_context():
            rev = TaskReview.query.filter_by(task_id=ids["t3_id"]).first()
            assert rev.status == "needs_fix" and rev.notes == "Нужна картинка"

        # --- TESTER ENTITIES ---
        r = tc.get(f"/admin/tester-entities/{ids['sim1_id']}/details")
        assert r.status_code == 200
        djs = r.get_json()
        assert djs["entity"]["name"] == "QA-Bot-Alpha" and djs["entity"]["logs_count"] == 1
        assert len(djs["audit_logs"]) == 1

        r = tc.post(f"/admin/tester-entities/{ids['sim1_id']}/update", json={"name": "QA-Bot-Alpha-Renamed", "ip_address": "192.168.1.10", "is_active": True})
        assert r.status_code == 200 and r.get_json()["entity"]["name"] == "QA-Bot-Alpha-Renamed"

        r = tc.post(f"/admin/tester-entities/{ids['sim1_id']}/duplicate")
        assert r.status_code == 200
        dup_id = r.get_json()["entity"]["tester_id"]
        assert "(копия)" in r.get_json()["entity"]["name"]

        r = tc.post(f"/admin/tester-entities/{dup_id}/toggle", json={"is_active": False})
        assert r.status_code == 200 and r.get_json()["is_active"] is False
        with app.app_context():
            assert db.session.get(Tester, dup_id).is_active is False

        tcsv = tc.get("/admin/tester-entities/export.csv")
        assert tcsv.status_code == 200 and tcsv.get_data(as_text=True).startswith("\ufeff")

        # --- AI LAB STATUS & 423 LOCK ---
        r = tc.get("/admin/ai-lab/status?probe=1")
        assert r.status_code == 200
        raw = r.get_data(as_text=True)
        assert secret_val not in raw and "sk-secret-openai-99999" not in raw
        ajs = r.get_json()
        assert ajs["ai_lab_enabled"] is False
        assert ajs["lock_mode"] == "locked_423"
        assert ajs["env_providers"]["gigachat_auth_key"] == "configured"
        assert ajs["env_providers"]["openai_api_key"] == "configured"
        assert ajs["probe"]["status"] == "locked_423"

        # Verify server-side HTTP 423 guard is NOT weakened!
        r_diag = tc.post("/admin/ai-lab/api/diagnostics", json={})
        assert r_diag.status_code == 423

        r_prev = tc.get("/admin/ai-lab/preview?kind=prompt&id=1")
        assert r_prev.status_code == 200 and "content" in r_prev.get_json()


@pytest.mark.live_infra
def test_wave3_playwright_1920_light_and_dark():
    sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
    from werkzeug.serving import make_server

    app, ids = _build_wave3_app()
    with app.test_client() as tc:
        with tc.session_transaction() as sess:
            sess["_user_id"] = str(ids["creator_id"])
            sess["_fresh"] = True
        tc.get("/admin/topics")
        cookie = tc.get_cookie("session")

    srv = make_server("127.0.0.1", 0, app, threaded=True)
    port = srv.server_port
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    shot_dir = Path(os.environ.get("ADMIN_QA_SHOT_DIR", "")) if os.environ.get("ADMIN_QA_SHOT_DIR") else None
    if shot_dir:
        shot_dir.mkdir(parents=True, exist_ok=True)

    sections = [
        ("01_topics", "/admin/topics"),
        ("02_task_formator", "/admin/task-formator"),
        ("03_tester_entities", "/admin/tester-entities"),
        ("04_ai_lab", "/admin/ai-lab"),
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
                    # 1) Topics: click card -> opens inspector + search tasks
                    page.goto(f"http://127.0.0.1:{port}/admin/topics", wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(200)
                    page.locator(".adm-topic-card").first.click()
                    page.wait_for_timeout(280)
                    assert page.evaluate("() => !document.getElementById('topic-inspector').hidden") is True
                    page.fill("#ti-search-q", "ABC")
                    page.click("button:has-text('Найти')")
                    page.wait_for_timeout(250)
                    assert "ABC" in page.evaluate("() => document.getElementById('ti-search-results').innerText")
                    if shot_dir:
                        page.screenshot(path=str(shot_dir / "01_topics_inspector.png"), full_page=False)

                    # 2) Task Formator: J/K navigation + live Markdown preview tab
                    page.goto(f"http://127.0.0.1:{port}/admin/task-formator", wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(200)
                    page.keyboard.press("j")
                    page.wait_for_timeout(150)
                    first_id = page.evaluate("() => document.getElementById('tf-editor-title').textContent")
                    page.keyboard.press("j")
                    page.wait_for_timeout(150)
                    second_id = page.evaluate("() => document.getElementById('tf-editor-title').textContent")
                    assert first_id != second_id and "Задача #" in first_id
                    page.click("#tf-tab-preview")
                    page.wait_for_timeout(120)
                    assert page.evaluate("() => !document.getElementById('tf-pane-preview').hidden") is True
                    if shot_dir:
                        page.screenshot(path=str(shot_dir / "02_task_formator_preview.png"), full_page=False)

                    # 3) Tester Entities: table view + edit drawer + inspector
                    page.goto(f"http://127.0.0.1:{port}/admin/tester-entities", wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(200)
                    page.click("#sim-view-table-btn")
                    page.wait_for_timeout(120)
                    assert page.evaluate("() => !document.getElementById('sim-table-wrap').hidden") is True
                    page.locator("#sim-table tbody tr").first.click()
                    page.wait_for_timeout(250)
                    assert page.evaluate("() => !document.getElementById('sim-inspector').hidden") is True
                    if shot_dir:
                        page.screenshot(path=str(shot_dir / "03_tester_entities_table_insp.png"), full_page=False)
                    page.click("#si-edit-btn")
                    page.wait_for_timeout(180)
                    assert page.evaluate("() => document.getElementById('edit-tester-drawer').classList.contains('is-open')") is True
                    page.keyboard.press("Escape")

                    # 4) AI Lab: live status auto-loaded + search filter + preview drawer on instructions
                    page.goto(f"http://127.0.0.1:{port}/admin/ai-lab", wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(350)
                    assert "locked_423" in page.evaluate("() => document.getElementById('ail-status-console').textContent")
                    page.fill("#ail-search-input", "Rubric Builder")
                    page.wait_for_timeout(100)
                    vis = page.evaluate("() => Array.from(document.querySelectorAll('.ail-filter-item')).filter(el => !el.hidden).length")
                    assert vis == 1

                ctx.close()
            browser.close()
    finally:
        srv.shutdown()

    assert not failures, "Wave 3 Playwright failures:\n" + "\n".join(failures)
