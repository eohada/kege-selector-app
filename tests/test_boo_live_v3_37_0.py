"""Tests for BooStudy Live Stage 1 (v3.37.0): realtime bus, /live RBAC, schedule & balance events."""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.live_infra

from app import create_app
from app.lessons.lifecycle import transition_lesson_status
from app.realtime import (
    build_safe_lesson_payload,
    enqueue_live_event,
    mint_live_token,
    publish_live_event,
    targets_for_lesson,
    verify_live_token,
)
from app.realtime.auth import compute_allowed_rooms
from core.db_models import FamilyTie, Lesson, Student, User, db


def _make_app(tmp_path, monkeypatch, *, sandbox_mode: bool = False, env: str = "production"):
    db_file = tmp_path / f"boo_live_{'sb' if sandbox_mode else 'prod'}.sqlite"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("SECRET_KEY", "test-secret-boo-live-v337")
    monkeypatch.setenv("CROSS_ENV_LOGIN_SECRET", "shared-hmac-secret-v337")
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("SANDBOX_MODE", "0")
    monkeypatch.setenv("ENVIRONMENT", "local")
    monkeypatch.setenv("APP_ENV_MODE", "local")
    monkeypatch.setenv("SKIP_DB_INIT", "1")
    app = create_app()
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False
    app.config["LIVE_CAPTURE_EVENTS"] = True
    app.config["_LIVE_CAPTURED_EVENTS"] = []
    app.config["CROSS_ENV_LOGIN_SECRET"] = "shared-hmac-secret-v337"
    # Apply target env after create_app() so startup guards stay happy with SQLite
    monkeypatch.setenv("SANDBOX_MODE", "1" if sandbox_mode else "0")
    monkeypatch.setenv("ENVIRONMENT", env)
    monkeypatch.setenv("APP_ENV_MODE", "sandbox" if sandbox_mode else "production")
    app.config["SANDBOX_MODE"] = sandbox_mode
    app.config["ENVIRONMENT"] = env
    app.config["APP_ENV_MODE"] = "sandbox" if sandbox_mode else "production"
    with app.app_context():
        db.create_all()
    return app


def _make_user(username: str, role: str, *, email: str | None = None) -> User:
    u = User(
        username=username,
        role=role,
        email=email or f"{username}@boostudy.test",
        full_name=username.replace("_", " ").title(),
        is_active=True,
    )
    u.set_password("StrongPass123!")
    db.session.add(u)
    db.session.flush()
    return u


def _make_student(user: User, *, name: str = "Ученик Тест", mentor_id: int | None = None, balance: int = 5) -> Student:
    s = Student(
        user_id=user.id,
        name=name,
        mentor_id=mentor_id,
        lessons_balance=balance,
    )
    db.session.add(s)
    db.session.flush()
    return s


def _login(client, user: User, extra_session: dict | None = None):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user.id)
        sess["_fresh"] = True
        if extra_session:
            for k, v in extra_session.items():
                sess[k] = v


def _seed_graph():
    teacher = _make_user("teacher_live", "tutor")
    student_user = _make_user("student_live", "student")
    parent_user = _make_user("parent_live", "parent")
    stranger = _make_user("stranger_live", "student")
    creator = _make_user("creator_live", "creator")
    student = _make_student(student_user, name="Иван Петров", mentor_id=teacher.id, balance=4)
    tie = FamilyTie(parent_id=parent_user.id, student_id=student_user.id, is_confirmed=True)
    db.session.add(tie)
    db.session.commit()
    return {
        "teacher": teacher,
        "student_user": student_user,
        "parent_user": parent_user,
        "stranger": stranger,
        "creator": creator,
        "student": student,
    }


def test_envelope_env_isolation_and_fail_open(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox_mode=False, env="production")
    with app.app_context():
        env_evt = publish_live_event(
            "schedule.lesson_created",
            entity={"kind": "lesson", "id": 77},
            payload={"lesson_id": 77, "topic": "Графы"},
            rooms=["user:10", "sandbox:user:99"],  # sandbox room MUST be blocked!
            actor_id=5,
        )
        assert env_evt is not None
        assert env_evt["env"] == "prod"
        assert env_evt["type"] == "schedule.lesson_created"
        assert env_evt["actor_id"] == 5
        assert env_evt["entity"] == {"kind": "lesson", "id": 77}
        assert env_evt["ts"].endswith("Z")
        captured = app.config["_LIVE_CAPTURED_EVENTS"]
        assert len(captured) == 1
        assert captured[0]["rooms"] == ["prod:user:10"]

        # Fail-open when Redis throws
        app.config["LIVE_FORCE_REDIS"] = True
        app.config["LIVE_REDIS_URL"] = "redis://127.0.0.1:6399/0"
        broken_redis = MagicMock()
        broken_redis.publish.side_effect = ConnectionError("redis down")
        with patch("app.realtime.events._get_redis_publisher", return_value=broken_redis):
            res = publish_live_event(
                "balance.updated",
                entity={"kind": "student_balance", "id": 1},
                payload={"after": 3},
                rooms=["user:10"],
            )
            assert res is not None  # never raises


def test_enqueue_after_commit_and_drop_on_rollback(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch)
    with app.app_context():
        # Rollback MUST drop queued events (inside an active transaction)
        _ = _make_user("rollback_check", "student")
        enqueue_live_event(
            "schedule.lesson_created",
            entity={"kind": "lesson", "id": 1},
            payload={"topic": "Откат"},
            rooms=["user:1"],
        )
        db.session.rollback()
        assert app.config["_LIVE_CAPTURED_EVENTS"] == []

        # Commit MUST flush queued events
        u = _make_user("commit_check", "student")
        enqueue_live_event(
            "schedule.lesson_created",
            entity={"kind": "lesson", "id": 2},
            payload={"topic": "Успех"},
            rooms=[f"user:{u.id}"],
            actor_id=u.id,
        )
        assert app.config["_LIVE_CAPTURED_EVENTS"] == []
        db.session.commit()
        assert len(app.config["_LIVE_CAPTURED_EVENTS"]) == 1
        assert app.config["_LIVE_CAPTURED_EVENTS"][0]["envelope"]["payload"]["topic"] == "Успех"


def test_targets_and_safe_lesson_payload(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch)
    with app.app_context():
        g = _seed_graph()
        lesson = Lesson(
            student_id=g["student"].student_id,
            teacher_id=g["teacher"].id,
            topic="Динамическое программирование",
            lesson_date=datetime.now(timezone.utc) + timedelta(days=1),
            duration=60,
            status="planned",
            notes="СЕКРЕТНАЯ ЗАМЕТКА ПРЕПОДА",
            studio_scenario="СЕКРЕТНЫЙ ПЛАН",
            homework_result_notes="СЕКРЕТНАЯ ОЦЕНКА",
        )
        db.session.add(lesson)
        db.session.commit()

        rooms = targets_for_lesson(lesson)
        assert f"user:{g['teacher'].id}" in rooms
        assert f"user:{g['student_user'].id}" in rooms
        assert f"user:{g['parent_user'].id}" in rooms
        assert f"family_of:{g['student_user'].id}" in rooms
        assert "role:creator" in rooms
        assert f"user:{g['stranger'].id}" not in rooms

        student_payload = build_safe_lesson_payload(lesson, audience="student")
        assert "notes" not in student_payload
        assert "studio_scenario" not in student_payload
        assert "homework_result_notes" not in student_payload
        assert "СЕКРЕТНАЯ" not in str(student_payload)
        assert student_payload["topic"] == "Динамическое программирование"

        teacher_payload = build_safe_lesson_payload(lesson, audience="teacher")
        assert teacher_payload["has_notes"] is True
        assert "СЕКРЕТНАЯ" not in str(teacher_payload)


def test_live_token_hmac_impersonation_and_env_isolation(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox_mode=True, env="sandbox")
    with app.app_context():
        g = _seed_graph()
        token = mint_live_token(
            g["parent_user"],
            session_obj={"impersonator_id": g["creator"].id, "is_impersonating": True},
            env="sandbox",
            ttl_seconds=120,
        )
        claims = verify_live_token(token, expected_env="sandbox")
        assert claims is not None
        assert claims["env"] == "sandbox"
        assert claims["uid"] == g["parent_user"].id
        assert claims["imp"] == g["creator"].id
        assert g["student_user"].id in claims["fids"]

        # Must reject cross-env token
        assert verify_live_token(token, expected_env="prod") is None
        # Must reject tampered signature
        assert verify_live_token(token[:-2] + "XX", expected_env="sandbox") is None
        # Must reject expired token
        assert verify_live_token(token, expected_env="sandbox", now=int(time.time()) + 9999) is None

        rooms = compute_allowed_rooms(claims)
        assert f"sandbox:user:{g['parent_user'].id}" in rooms
        assert f"sandbox:family_of:{g['student_user'].id}" in rooms
        assert not any(r.startswith("prod:") for r in rooms)


def test_live_namespace_auth_and_manual_subscribe_blocked(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox_mode=False, env="production")
    with app.app_context():
        g = _seed_graph()
        valid_token = mint_live_token(g["student_user"], env="prod")
        wrong_env_token = mint_live_token(g["student_user"], env="sandbox")

        # Valid connect
        sio_client = app.socketio.test_client(app, namespace="/live", auth={"token": valid_token})
        assert sio_client.is_connected("/live")
        received = sio_client.get_received("/live")
        ready_msgs = [m for m in received if m["name"] == "live:ready"]
        assert len(ready_msgs) == 1
        assert ready_msgs[0]["args"][0]["user_id"] == g["student_user"].id
        assert ready_msgs[0]["args"][0]["env"] == "prod"

        # Ping / pong
        sio_client.emit("live:ping", {"ts": 12345}, namespace="/live")
        pongs = [m for m in sio_client.get_received("/live") if m["name"] == "live:pong"]
        assert len(pongs) == 1
        assert pongs[0]["args"][0]["echo"] == 12345

        # Attempt to manually join another user's room MUST be blocked
        sio_client.emit("join", {"room": f"prod:user:{g['teacher'].id}"}, namespace="/live")
        errs = [m for m in sio_client.get_received("/live") if m["name"] == "live:error"]
        assert len(errs) == 1
        assert errs[0]["args"][0]["code"] == "forbidden"
        sio_client.disconnect(namespace="/live")

        # Forged token rejected
        bad_client = app.socketio.test_client(app, namespace="/live", auth={"token": "forged.token"})
        assert not bad_client.is_connected("/live")

        # Origin/Host prod with sandbox token rejected
        cross_client = app.socketio.test_client(
            app,
            namespace="/live",
            auth={"token": wrong_env_token},
            headers={"Host": "boostudy.ru", "Origin": "https://boostudy.ru"},
        )
        assert not cross_client.is_connected("/live")


def test_http_endpoints_and_schedule_balance_events(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox_mode=False, env="production")
    with app.app_context():
        g = _seed_graph()
        client = app.test_client()

        # Public status
        st = client.get("/api/live/status")
        assert st.status_code == 200
        assert st.get_json()["protocol"] == 1
        assert st.get_json()["env"] == "prod"

        # Anonymous cannot mint token
        assert client.get("/api/live/token").status_code in (302, 401)

        # Authenticated teacher token (with impersonation metadata)
        _login(client, g["teacher"], {"impersonator_id": g["creator"].id, "is_impersonating": True})
        tok_resp = client.get("/api/live/token")
        assert tok_resp.status_code == 200
        assert "no-store" in tok_resp.headers.get("Cache-Control", "")
        tok_data = tok_resp.get_json()
        assert tok_data["is_impersonating"] is True
        assert tok_data["impersonator_id"] == g["creator"].id

        # Create lesson -> emits schedule.lesson_created
        app.config["_LIVE_CAPTURED_EVENTS"].clear()
        when_dt = (datetime.now(timezone.utc) + timedelta(days=2)).strftime("%Y-%m-%d")
        with patch("app.telegram.delivery.enqueue_delivery", return_value=None):
            cr = client.post(
                "/api/schedule/create_lesson",
                json={
                    "student_id": g["student"].student_id,
                    "date": when_dt,
                    "time": "15:00",
                    "duration": 60,
                    "topic": "Рекурсия Live",
                    "notes": "ПРИВАТНО",
                    "ignore_availability": True,
                },
            )
        assert cr.status_code == 200, cr.get_data(as_text=True)
        lesson_id = cr.get_json()["lesson_id"]
        types = [e["envelope"]["type"] for e in app.config["_LIVE_CAPTURED_EVENTS"]]
        assert "schedule.lesson_created" in types
        created_evt = next(e for e in app.config["_LIVE_CAPTURED_EVENTS"] if e["envelope"]["type"] == "schedule.lesson_created")
        assert "ПРИВАТНО" not in str(created_evt["envelope"]["payload"])
        assert f"prod:user:{g['student_user'].id}" in created_evt["rooms"]
        assert f"prod:user:{g['parent_user'].id}" in created_evt["rooms"]

        # GET /api/schedule/lesson/<id> RBAC
        stranger_client = app.test_client()
        _login(stranger_client, g["stranger"])
        assert stranger_client.get(f"/api/schedule/lesson/{lesson_id}").status_code == 403

        student_client = app.test_client()
        _login(student_client, g["student_user"])
        s_resp = student_client.get(f"/api/schedule/lesson/{lesson_id}")
        assert s_resp.status_code == 200
        assert "ПРИВАТНО" not in s_resp.get_data(as_text=True)

        parent_client = app.test_client()
        _login(parent_client, g["parent_user"])
        p_resp = parent_client.get(f"/api/schedule/lesson/{lesson_id}")
        assert p_resp.status_code == 200
        assert "ПРИВАТНО" not in p_resp.get_data(as_text=True)

        # Status transition -> completed + balance deduction
        app.config["_LIVE_CAPTURED_EVENTS"].clear()
        lesson_obj = Lesson.query.get(lesson_id)
        transition_lesson_status(
            lesson_obj,
            "completed",
            source="test_suite",
            reason="Урок успешно проведён",
            actor_user_id=g["teacher"].id,
            conducted_confirmation_reason="Подтверждаю проведение тестового урока",
        )
        db.session.commit()
        types_after = [e["envelope"]["type"] for e in app.config["_LIVE_CAPTURED_EVENTS"]]
        assert "schedule.lesson_status_changed" in types_after
        assert "balance.updated" in types_after

        # Manual balance update -> balance.updated
        app.config["_LIVE_CAPTURED_EVENTS"].clear()
        bal_resp = client.post(
            f"/student/{g['student'].student_id}/balance",
            data={"lessons_balance": "9"},
        )
        assert bal_resp.status_code in (200, 302)
        bal_evts = [e for e in app.config["_LIVE_CAPTURED_EVENTS"] if e["envelope"]["type"] == "balance.updated"]
        assert len(bal_evts) == 1
        assert bal_evts[0]["envelope"]["payload"]["after"] == 9

        # Reschedule & delete events on a fresh planned lesson
        lesson2 = Lesson(
            student_id=g["student"].student_id,
            teacher_id=g["teacher"].id,
            topic="Перенос и удаление",
            lesson_date=datetime.now(timezone.utc) + timedelta(days=3),
            duration=60,
            status="planned",
        )
        db.session.add(lesson2)
        db.session.commit()
        l2_id = lesson2.lesson_id

        app.config["_LIVE_CAPTURED_EVENTS"].clear()
        new_date_str = (datetime.now(timezone.utc) + timedelta(days=4)).strftime("%Y-%m-%d")
        rs = client.post(f"/api/schedule/lesson/{l2_id}/reschedule", json={"lesson_date": new_date_str, "lesson_time": "17:00"})
        assert rs.status_code == 200, rs.get_data(as_text=True)
        assert any(e["envelope"]["type"] == "schedule.lesson_updated" for e in app.config["_LIVE_CAPTURED_EVENTS"])

        app.config["_LIVE_CAPTURED_EVENTS"].clear()
        dl = client.post(f"/schedule/api/lesson/{l2_id}/delete")
        assert dl.status_code == 200, dl.get_data(as_text=True)
        assert any(e["envelope"]["type"] == "schedule.lesson_deleted" for e in app.config["_LIVE_CAPTURED_EVENTS"])


def test_client_assets_clean_and_wired():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    js = (root / "static/js/boo-live.js").read_text(encoding="utf-8")
    css = (root / "static/css/boo-live.css").read_text(encoding="utf-8")

    for forbidden in ("alert(", "confirm(", "prompt("):
        assert forbidden not in js, f"Native dialog {forbidden} forbidden in boo-live.js"

    assert "prefers-reduced-motion" in css
    assert ".boo-live-enter" in css
    assert ".boo-live-pulse" in css
    assert ".boo-live-exit" in css
    assert ".boo-btn-busy" in css
    assert "BroadcastChannel" in js

    for tpl in (
        "templates/sandbox/layout_dashboard.html",
        "templates/sandbox/layout_parent.html",
        "templates/admin/layout_admin_v2.html",
        "templates/sandbox/layout_tester.html",
    ):
        txt = (root / tpl).read_text(encoding="utf-8")
        assert "boo-live.css" in txt, f"boo-live.css missing in {tpl}"
        assert "_boo_live_assets.html" in txt, f"_boo_live_assets.html missing in {tpl}"
