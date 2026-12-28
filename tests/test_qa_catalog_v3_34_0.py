"""Tests for QA Platform Stage 3A (v3.34.0):
- Git-versioned YAML catalog validation (>= 260 real cases, real url_map routes)
- Idempotent catalog sync & safe archiving of legacy stubs (FK-safe for BugReports)
- Creator BLOCK queue (Release Gate count, filter pills, prompt export, resolve -> retest)
- Module Health Heatmap & smart run scopes (smoke_p0, modules, problematic)
- Exact sandbox_profile switch in HUD switch-role API
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from app import create_app
from core.db_models import BugReport, QATestRun, QATestRunResult, TestCase, User, db
from app.qa.catalog_sync import sync_qa_catalog
from app.qa.platform_service import (
    build_fix_prompt_markdown,
    collect_active_blocks,
    compute_module_heatmap,
    create_test_run,
    serialize_test_case,
)
from app.qa.schema import ensure_qa_v333_schema

ROOT = Path(__file__).resolve().parents[1]


def _make_app(tmp_path, monkeypatch, *, sandbox: bool = True):
    db_file = tmp_path / "qa_v334.sqlite"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("SECRET_KEY", "test-secret-v334")
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("SANDBOX_MODE", "1" if sandbox else "0")
    monkeypatch.setenv("SKIP_DB_INIT", "1")
    app = create_app()
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False
    app.config["SANDBOX_MODE"] = sandbox
    with app.app_context():
        db.create_all()
        ensure_qa_v333_schema(force=True)
    return app


def _make_user(username: str, role: str) -> User:
    u = User(
        username=username,
        email=f"{username}@test.local",
        password_hash="x",
        role=role,
        is_active=True,
    )
    if hasattr(u, "full_name"):
        u.full_name = username
    db.session.add(u)
    db.session.commit()
    return u


def _login(client, user_id: int):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def test_catalog_yaml_strict_validation(tmp_path, monkeypatch):
    from scripts.validate_qa_catalog import validate_catalog

    app = _make_app(tmp_path, monkeypatch, sandbox=True)
    res = validate_catalog(app=app, min_cases=260)
    assert res["ok"], f"Catalog errors: {res['errors'][:15]}"
    assert res["total"] >= 260
    assert len(res["modules"]) == 10


def test_catalog_sync_idempotent_and_archives_legacy_without_breaking_bugs(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox=True)
    with app.app_context():
        legacy = TestCase(title="Старая заглушка #33", area="Генератор", status="ACTIVE")
        db.session.add(legacy)
        db.session.flush()
        br = BugReport(
            title="Баг привязанный к старому кейсу",
            test_case_id=legacy.id,
            severity="HIGH",
            status="NEW",
        )
        db.session.add(br)
        db.session.commit()
        legacy_id, br_id = legacy.id, br.id

        r1 = sync_qa_catalog(archive_legacy=True)
        assert r1["created"] >= 260
        assert r1["archived"] == 1
        assert r1["active_total"] == r1["total_yaml"]

        # Legacy row MUST still exist with FK intact!
        assert db.session.get(TestCase, legacy_id).is_archived is True
        assert db.session.get(BugReport, br_id).test_case_id == legacy_id

        # Second sync is strictly idempotent (zero duplicates created)
        r2 = sync_qa_catalog(archive_legacy=True)
        assert r2["created"] == 0
        assert r2["active_total"] == r1["active_total"]

        # Smart run scopes
        smoke = create_test_run(scope="smoke_p0")
        assert len(smoke.results) > 0
        assert all(rr.test_case.priority == "P0" for rr in smoke.results)

        mod_name = "Авторизация и онбординг"
        mod_run = create_test_run(scope="modules", modules=[mod_name], priorities=["P0"])
        assert len(mod_run.results) > 0
        assert all(rr.test_case.area == mod_name and rr.test_case.priority == "P0" for rr in mod_run.results)

        # Verify rich serialized fields
        sample = serialize_test_case(smoke.results[0].test_case)
        assert sample["code"]
        assert sample["preconditions"]
        assert sample["how_to_mark"]
        assert len(sample["steps"]) >= 3
        assert sample["steps"][0]["expected_result"]


def test_creator_block_queue_prompt_resolve_and_heatmap(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox=True)
    with app.app_context():
        creator = _make_user("creator_u", "creator")
        admin = _make_user("admin_u", "admin")
        sb3 = _make_user("sb_student_3", "student")
        sync_qa_catalog(archive_legacy=True)
        run = create_test_run(title="Релиз v3.34.0 QA", scope="smoke_p0", created_by_id=creator.id)
        first_tc = run.results[0].test_case
        rr = run.results[0]
        rr.verdict = "BLOCKED"
        rr.step_index = 2
        rr.step_label = "Шаг 2: Нажать сохранить"
        rr.reason = "Не открывается пикер уроков из-за 500"
        rr.evidence_screenshot = "data:image/png;base64,iVBORw0KGgo="
        rr.tested_by_id = admin.id
        br = BugReport(title="Ошибка сохранения урока", test_case_id=first_tc.id, test_run_id=run.id, severity="CRITICAL", status="NEW")
        db.session.add(br)
        db.session.commit()
        rr_id, br_id = rr.id, br.id
        creator_id, admin_id = creator.id, admin.id

        # Heatmap marks module with block/fail cleanly
        active_tcs = [serialize_test_case(t) for t in TestCase.query.filter_by(is_archived=False).all()]
        hm = compute_module_heatmap(active_tcs, [{"results": [{"test_case_id": first_tc.id, "verdict": "BLOCKED"}]}])
        mod_tile = next(x for x in hm if x["module"] == first_tc.area)
        assert mod_tile["blocked"] >= 1
        assert mod_tile["health"] in {"amber", "red"}

    client = app.test_client()
    # Creator sees BLOCK counter, filter pills, BLOCK row, heatmap & tester guide button
    _login(client, creator_id)
    resp = client.get("/qa")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "Блоков: 1" in html
    assert "Все (Баги + Блоки)" in html
    assert "Не открывается пикер уроков из-за 500" in html
    assert "Снять блок / На ретест" in html
    assert "Как тестировать?" in html
    assert "Здоровье модулей" in html
    assert "Синхронизировать каталог из git" in html

    # Prompt export includes both bugs AND blocks in separate clear section
    pr = client.post("/api/qa/bugs/prompt", json={"ids": [br_id], "block_ids": [rr_id]})
    assert pr.status_code == 200
    pd = pr.get_json()
    assert pd["success"] and pd["bug_count"] == 1 and pd["block_count"] == 1
    assert "Блокирующие препятствия (BLOCK)" in pd["markdown"]
    assert "Не открывается пикер уроков из-за 500" in pd["markdown"]

    # Admin CANNOT resolve a BLOCK (403)
    _login(client, admin_id)
    deny = client.post(f"/api/qa/blocks/{rr_id}/resolve", json={"fix_note": "nope"})
    assert deny.status_code == 403

    # Creator resolves BLOCK -> leaves active BLOCK queue
    _login(client, creator_id)
    ok = client.post(f"/api/qa/blocks/{rr_id}/resolve", json={"fix_note": "Исправили 500 в пикере"})
    assert ok.status_code == 200
    with app.app_context():
        assert collect_active_blocks() == []

    # Exact sandbox_profile switching in HUD
    sw = client.post("/api/qa/hud/switch-role", json={"username": "sb_student_3", "next": "/dashboard"})
    assert sw.status_code == 200
    assert sw.get_json()["username"] == "sb_student_3"


def test_js_syntax_clean():
    for rel in ("static/js/qa-blackbox.js", "static/js/qa-hud.js", "static/js/qa-xray.js"):
        res = subprocess.run(["node", "--check", str(ROOT / rel)], capture_output=True, text=True)
        assert res.returncode == 0, f"Syntax error in {rel}: {res.stderr}"
