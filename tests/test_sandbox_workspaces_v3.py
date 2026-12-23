import datetime as dt
from types import SimpleNamespace

import pytest

from app import create_app, db
from app.models import User, TelegramDelivery
from app.sandbox.models import SandboxWorkspace, SandboxWorkspaceFolder
from app.sandbox.workspace_reminders import (
    format_lesson_option,
    is_demo_or_test_lesson,
    process_sandbox_workspace_reminders,
)


def _make_app():
    app = create_app()
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False
    return app


def test_is_demo_or_test_lesson_filters_demo_and_copies():
    real_lesson = SimpleNamespace(
        lesson_id=10,
        topic="Тригонометрия",
        subject="Информатика",
        student=SimpleNamespace(
            name="Алиса",
            is_demo=False,
            is_test=False,
            user=SimpleNamespace(is_demo_user=False, is_test_user=False, role="student", username="alice"),
        ),
    )
    copy_lesson = SimpleNamespace(
        lesson_id=11,
        topic="Урок 1 (Копия)",
        subject="Информатика",
        student=real_lesson.student,
    )
    demo_lesson = SimpleNamespace(
        lesson_id=12,
        topic="Введение",
        subject="Информатика",
        student=SimpleNamespace(
            name="Демо Ученик",
            is_demo=False,
            is_test=False,
            user=SimpleNamespace(is_demo_user=True, is_test_user=False, role="student", username="demo_1"),
        ),
    )
    assert is_demo_or_test_lesson(real_lesson) is False
    assert is_demo_or_test_lesson(copy_lesson) is True
    assert is_demo_or_test_lesson(demo_lesson) is True


def test_format_lesson_option_uses_asia_tomsk_timezone():
    # 09:00 UTC == 16:00 Asia/Tomsk (UTC+7)
    lesson = SimpleNamespace(
        lesson_id=42,
        topic="Задание 27",
        subject="Информатика",
        lesson_date=dt.datetime(2026, 12, 24, 9, 0, tzinfo=dt.timezone.utc),
        student=SimpleNamespace(name="Иван Петров", subject="Информатика", user=None),
    )
    opt = format_lesson_option(lesson, "Asia/Tomsk")
    assert opt["label"] == "Иван Петров · Информатика · 24 дек, 16:00 — Задание 27"
    assert "иван петров" in opt["search_text"]
    assert "информатика" in opt["search_text"]
    assert "задание 27" in opt["search_text"]


def test_workspace_folders_and_reminder_dedupe():
    app = _make_app()
    with app.app_context():
        db.create_all()
        user = User(username="ws_teacher_test", email="ws_teacher@test.local", role="teacher")
        user.set_password("secret")
        db.session.add(user)
        db.session.commit()

        # Empty folder lifecycle
        folder = SandboxWorkspaceFolder(owner_user_id=user.id, name="ЕГЭ 2027", color="emerald")
        db.session.add(folder)
        db.session.commit()
        assert SandboxWorkspaceFolder.query.filter_by(owner_user_id=user.id, name="ЕГЭ 2027").first() is not None

        # Due reminder workspace
        due_iso = "2026-12-23T10:00:00Z"
        ws = SandboxWorkspace(
            owner_user_id=user.id,
            name="Разбор 27",
            document_state={
                "pages": [{"id": "p1", "title": "Стр 1", "objects": []}],
                "workspace_meta": {
                    "folder": "ЕГЭ 2027",
                    "color": "emerald",
                    "is_pinned": True,
                    "is_template": False,
                    "reminder_text": "Повторить префиксные суммы",
                    "reminder_due_at": due_iso,
                },
            },
            document_version=1,
        )
        db.session.add(ws)
        db.session.commit()

        now = dt.datetime(2026, 12, 23, 12, 0, tzinfo=dt.timezone.utc)
        res1 = process_sandbox_workspace_reminders(now_utc=now, limit=10)
        assert res1["enqueued"] == 1
        assert res1["errors"] == 0

        deliveries = TelegramDelivery.query.filter_by(user_id=user.id).all()
        assert len(deliveries) == 1
        assert deliveries[0].dedupe_key == f"sandbox_workspace_reminder:{ws.id}:{due_iso}"
        assert "Разбор 27" in deliveries[0].payload["text"]

        # Repeat run must NOT duplicate
        res2 = process_sandbox_workspace_reminders(now_utc=now, limit=10)
        assert res2["enqueued"] == 0
        assert TelegramDelivery.query.filter_by(user_id=user.id).count() == 1
