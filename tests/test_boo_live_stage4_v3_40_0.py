"""Stage 4 (v3.40.0) tests: instant ban, role change, live Admin v2, live QA Center & global cleanup audit."""
from __future__ import annotations

import re
from pathlib import Path

from app import create_app
from app.qa.bot_service import handle_qa_callback_sync
from app.qa.platform_service import (
    create_rich_bug_report,
    create_test_run,
    record_run_result,
    resolve_block_result,
    update_bug_lifecycle,
)
from app.realtime.auth import compute_allowed_rooms
from core.db_models import Enrollment, Student, TestCase, User, db
from tests.helpers.prod_parity import (
    apply_prod_feature_flags_app,
    apply_prod_feature_flags_env,
)


def _make_app(tmp_path, monkeypatch, *, env_mode="prod"):
    apply_prod_feature_flags_env(monkeypatch)
    db_file = tmp_path / f"live_stage4_{env_mode}.sqlite"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("SECRET_KEY", "test-secret-stage4-v3400")
    monkeypatch.setenv("CROSS_ENV_LOGIN_SECRET", "shared-hmac-stage4-v3400")
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("SKIP_DB_INIT", "1")
    monkeypatch.setenv("SANDBOX_MODE", "0")
    monkeypatch.setenv("ENVIRONMENT", "local")
    monkeypatch.setenv("APP_ENV_MODE", "local")

    app = create_app()
    apply_prod_feature_flags_app(app)
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False
    app.config["LIVE_CAPTURE_EVENTS"] = True
    app.config["_LIVE_CAPTURED_EVENTS"] = []
    is_sandbox = env_mode == "sandbox"
    monkeypatch.setenv("SANDBOX_MODE", "1" if is_sandbox else "0")
    monkeypatch.setenv("ENVIRONMENT", env_mode)
    monkeypatch.setenv("APP_ENV_MODE", env_mode)
    app.config["SANDBOX_MODE"] = is_sandbox
    app.config["ENVIRONMENT"] = env_mode
    app.config["APP_ENV_MODE"] = env_mode
    with app.app_context():
        db.create_all()
    return app


def _login(client, user_id: int, session_version: int = 0):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True
        sess["session_version"] = session_version


def _seed(app):
    with app.app_context():
        creator = User(username="creator_s4", role="creator", email="c@s4.test", full_name="Creator", is_active=True)
        creator.set_password("StrongPass123!")
        chief_admin = User(username="chief_s4", role="chief_admin", email="ca@s4.test", full_name="Chief Admin", is_active=True)
        chief_admin.set_password("StrongPass123!")
        teacher = User(username="teacher_s4", role="tutor", email="t@s4.test", full_name="Teacher", is_active=True)
        teacher.set_password("StrongPass123!")
        student = User(username="student_s4", role="student", email="s@s4.test", full_name="Ученик Бана", is_active=True)
        student.set_password("StrongPass123!")
        bystander = User(username="bystander_s4", role="student", email="b@s4.test", full_name="Посторонний", is_active=True)
        bystander.set_password("StrongPass123!")
        pending = User(username="pending_s4", role="student", email="p@s4.test", full_name="Заявка", is_active=False, custom_status="__pending_approval__")
        pending.set_password("StrongPass123!")
        db.session.add_all([creator, chief_admin, teacher, student, bystander, pending])
        db.session.flush()

        st_row = Student(user_id=student.id, name="Ученик Бана", mentor_id=teacher.id, lessons_balance=5, is_active=True)
        enr = Enrollment(student_id=student.id, tutor_id=teacher.id, subject="inf", status="active")
        tc = TestCase(title="Smoke Login", description="Check login", area="auth", priority="P0", status="ACTIVE")
        db.session.add_all([st_row, enr, tc])
        db.session.commit()
        return {
            "creator_id": creator.id,
            "chief_admin_id": chief_admin.id,
            "teacher_id": teacher.id,
            "student_id": student.id,
            "bystander_id": bystander.id,
            "pending_id": pending.id,
            "tc_id": tc.id,
        }


def test_compute_allowed_rooms_includes_tester():
    rooms = compute_allowed_rooms({"env": "prod", "uid": 77, "role": "tester", "fids": []})
    assert "prod:user:77" in rooms
    assert "prod:role:tester" in rooms


def test_instant_ban_cascade_and_session_revocation(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, env_mode="prod")
    ids = _seed(app)

    admin_client = app.test_client()
    student_client = app.test_client()
    _login(admin_client, ids["creator_id"])
    _login(student_client, ids["student_id"], 0)

    # Ученик изначально имеет доступ
    app.config["_LIVE_CAPTURED_EVENTS"].clear()
    resp = admin_client.post(
        f"/admin/users/{ids['student_id']}/toggle-active",
        json={"is_active": False},
    )
    assert resp.status_code == 200
    assert resp.get_json()["is_active"] is False

    captured = app.config["_LIVE_CAPTURED_EVENTS"]
    force_events = [e for e in captured if e["envelope"]["type"] == "auth.force_logout"]
    ban_events = [e for e in captured if e["envelope"]["type"] == "admin.user_banned"]
    st_events = [e for e in captured if e["envelope"]["type"] == "student.deleted"]

    assert len(force_events) == 1
    assert force_events[0]["rooms"] == [f"prod:user:{ids['student_id']}"]
    assert f"prod:user:{ids['bystander_id']}" not in force_events[0]["rooms"]

    assert len(ban_events) == 1
    assert set(ban_events[0]["rooms"]) == {"prod:role:admin", "prod:role:chief_admin", "prod:role:creator"}

    assert len(st_events) == 1
    assert f"prod:user:{ids['teacher_id']}" in st_events[0]["rooms"]

    # Старая сессия ученика больше не работает (кнопка «Назад» не вернёт в кабинет)
    with app.app_context():
        u = db.session.get(User, ids["student_id"])
        assert u.is_active is False
        assert int(u.session_version or 0) >= 1
    r_dash = student_client.get("/dashboard", follow_redirects=False)
    assert r_dash.status_code in (301, 302)
    assert "/login" in (r_dash.headers.get("Location") or "")


def test_admin_mutations_emit_events_without_secret_leaks(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, env_mode="prod")
    ids = _seed(app)
    client = app.test_client()
    _login(client, ids["creator_id"])
    app.config["_LIVE_CAPTURED_EVENTS"].clear()

    # Create user
    r_create = client.post(
        "/admin/users/create",
        data={
            "full_name": "Новый Тест",
            "username": "new_live_u4",
            "email": "newu4@test.local",
            "role": "student",
            "password": "SuperSecretPassword999!",
        },
    )
    assert r_create.status_code in (200, 201)

    # Approve pending application
    r_app = client.post(f"/admin/users/pending/{ids['pending_id']}/approve")
    assert r_app.status_code == 200

    # Create promocode
    r_promo = client.post(
        "/admin/promocodes/create",
        data={"code": "LIVE4TEST", "discount_percent": "15"},
        follow_redirects=False,
    )
    assert r_promo.status_code in (200, 302)

    # Create tariff
    r_tar = client.post(
        "/admin/tariffs/create",
        data={"title": "Тариф Live 4", "price_rub": "5000", "period_days": "30", "lessons_count": "8", "is_active": "on"},
        follow_redirects=False,
    )
    assert r_tar.status_code in (200, 302)

    captured = app.config["_LIVE_CAPTURED_EVENTS"]
    types = [e["envelope"]["type"] for e in captured]
    assert "admin.user_created" in types
    assert "admin.application_updated" in types
    assert "admin.economy_updated" in types

    # Ни одно событие не содержит пароль
    raw_dump = str(captured)
    assert "SuperSecretPassword999!" not in raw_dump
    assert "password_hash" not in raw_dump


def test_qa_center_dual_env_and_telegram_bot_live_events(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, env_mode="prod")
    ids = _seed(app)

    with app.app_context():
        creator = db.session.get(User, ids["creator_id"])
        chief = db.session.get(User, ids["chief_admin_id"])
        app.config["_LIVE_CAPTURED_EVENTS"].clear()

        run = create_test_run(title="Release v3.40 Smoke", app_version="3.40.0", scope="all", created_by_id=creator.id, notify_tg=False)
        br = create_rich_bug_report(
            {"title": "Кнопка не жмётся", "severity": "CRITICAL", "test_run_id": run.id, "test_case_id": ids["tc_id"]},
            reporter_id=chief.id,
            notify_tg=False,
        )
        record_run_result(run_id=run.id, test_case_id=ids["tc_id"], verdict="BLOCKED", reason="500 error", tested_by_id=chief.id, notify_tg=False)
        update_bug_lifecycle(br.id, status="RETEST", fix_version="v3.40.0", fix_note="Исправлен обработчик", author_id=creator.id, notify_tg=False)

        # Telegram bot action: chief_admin verifies bug
        res_tg = handle_qa_callback_sync(chief, f"qa:bug:verify:{br.id}")
        assert res_tg["ok"] is True

        # Resolve block
        from core.db_models import QATestRunResult
        rr = QATestRunResult.query.filter_by(test_run_id=run.id, test_case_id=ids["tc_id"]).first()
        resolve_block_result(rr.id, fix_note="Фикс готов", actor_id=creator.id, notify_tg=False)

    captured = app.config["_LIVE_CAPTURED_EVENTS"]
    qa_events = [e for e in captured if e["envelope"]["type"].startswith("qa.")]
    types = {e["envelope"]["type"] for e in qa_events}
    envs = {e["envelope"]["env"] for e in qa_events}

    assert {"qa.run_created", "qa.bug_created", "qa.block_created", "qa.bug_updated", "qa.block_updated"}.issubset(types)
    # Критично для QA-bridge: из prod доставляется и в prod, и в sandbox строго для QA-комнат!
    assert envs == {"prod", "sandbox"}
    for ev in qa_events:
        for room in ev["rooms"]:
            assert ":role:" in room
            assert any(r in room for r in ("role:creator", "role:chief_admin", "role:admin", "role:chief_tester", "role:tester"))


def test_global_cleanup_canon_css_and_admin_reloads_and_sandbox_dialogs():
    root = Path(__file__).resolve().parents[1]

    # 1. 0 references to missing boostudy-interaction-canon.css
    for sub in ("templates", "static", "app"):
        for fp in (root / sub).rglob("*"):
            if fp.is_file() and fp.suffix in {".html", ".js", ".py", ".css"}:
                txt = fp.read_text(encoding="utf-8", errors="ignore")
                assert "boostudy-interaction-canon.css" not in txt, f"Broken canon CSS link in {fp}"

    # 2. 0 location.reload() inside active Admin v2 templates
    for fp in (root / "templates/sandbox/admin").rglob("*.html"):
        txt = fp.read_text(encoding="utf-8", errors="ignore")
        assert "location.reload(" not in txt, f"Leftover location.reload in {fp}"

    # 3. 0 native window.alert(/window.confirm(/window.prompt( in templates/sandbox/
    pat = re.compile(r"(?<![\w.$])(?:window\.)?(?:alert|confirm|prompt)\s*\(")
    for fp in (root / "templates/sandbox").rglob("*.html"):
        for lineno, line in enumerate(fp.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            s = line.strip()
            if s.startswith("//") or s.startswith("<!--") or s.startswith("*"):
                continue
            if pat.search(line):
                if re.search(r"(?:BooLive|BooNotify|AdminV2|AdminUI|Modal|Dialog|UI)\s*\.\s*(?:alert|confirm|prompt)", line, re.I):
                    continue
                raise AssertionError(f"Native dialog left in {fp}:{lineno}: {s[:120]}")
