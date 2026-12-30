"""Tests for Light Ice-Cosmos Creator Edition profile (v3.36.1)."""
from __future__ import annotations

from datetime import date

import pytest

from app import create_app
from app.profile.creator_showcase import (
    CREATOR_ORIGIN_DATE,
    build_creator_showcase_context,
    get_creator_streak,
    normalize_telegram_handle,
    pluralize_ru_days,
)
from core.db_models import User, UserProfile, db


def _make_app(tmp_path, monkeypatch):
    db_file = tmp_path / "creator_cosmos_v3361.sqlite"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("SECRET_KEY", "test-secret-v3361")
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("SANDBOX_MODE", "0")
    monkeypatch.setenv("SKIP_DB_INIT", "1")
    app = create_app()
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False
    with app.app_context():
        db.create_all()
    return app


def _create_user(username: str, role: str, *, email: str, tg_link: str | None = None, tz: str = "Asia/Tomsk", full_name: str | None = None) -> User:
    user = User(
        username=username,
        role=role,
        email=email,
        full_name=full_name or username,
        telegram_link=tg_link,
        timezone_iana=tz,
        is_active=True,
    )
    user.set_password("StrongPass123!")
    db.session.add(user)
    db.session.flush()
    profile = UserProfile(
        user_id=user.id,
        timezone=tz,
        telegram_id=tg_link,
    )
    db.session.add(profile)
    db.session.commit()
    return user


def _login(client, user: User):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user.id)
        sess["_fresh"] = True
        sess["active_role"] = user.role


def test_dynamic_streak_calculation():
    assert CREATOR_ORIGIN_DATE == date(2025, 9, 1)

    s_day1 = get_creator_streak(today_local=date(2025, 9, 1))
    assert s_day1["days"] == 1
    assert s_day1["word"] == "день"

    s_dec30 = get_creator_streak(today_local=date(2026, 12, 30))
    assert s_dec30["days"] == 486
    assert s_dec30["word"] == "дней"
    assert s_dec30["since_label"] == "с 1 сентября 2025"

    s_dec31 = get_creator_streak(today_local=date(2026, 12, 31))
    assert s_dec31["days"] == 487
    assert s_dec31["days"] == s_dec30["days"] + 1

    assert pluralize_ru_days(1) == "день"
    assert pluralize_ru_days(2) == "дня"
    assert pluralize_ru_days(11) == "дней"
    assert pluralize_ru_days(21) == "день"
    assert pluralize_ru_days(486) == "дней"


def test_normalize_telegram_handle():
    assert normalize_telegram_handle("@@eohada") == "eohada"
    assert normalize_telegram_handle("@eohada") == "eohada"
    assert normalize_telegram_handle("https://t.me/eohada") == "eohada"
    assert normalize_telegram_handle("http://t.me/eohada/?start=1") == "eohada"
    assert normalize_telegram_handle("123456789") == ""
    assert normalize_telegram_handle("") == ""
    assert normalize_telegram_handle(None) == ""


def test_creator_profile_self_view(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch)
    with app.app_context():
        creator = _create_user(
            "eohada",
            "creator",
            email="creator@boostudy.ru",
            tg_link="@eohada",
            tz="Asia/Tomsk",
            full_name="Егор Охада",
        )
        creator_id = creator.id
        ctx = build_creator_showcase_context(creator, creator, now_date=date(2026, 12, 30), task_count=15385, app_version="3.36.2")
        assert ctx is not None
        assert ctx["level"] == 777
        assert ctx["streak"]["days"] == 486
        assert len(ctx["achievements"]) == 6
        assert ctx["tg_display"] == "@eohada"
        assert ctx["tasks_display"] == "15 385+"
        assert ctx["app_version"] == "3.36.2"

    client = app.test_client()
    with app.app_context():
        creator = db.session.get(User, creator_id)
        _login(client, creator)

    resp = client.get("/workspace/profile")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    assert "creator-cosmos.css" in html
    assert "creator-cosmos.js" in html
    assert "creator-cosmos-canvas" in html
    assert "Снег: Вкл" in html
    assert "777" in html
    assert "Архитектор Вселенной" in html
    assert "Редактировать" in html
    assert "Telegram и уведомления" in html
    assert "creator@boostudy.ru" in html
    assert "@eohada" in html
    assert "@@eohada" not in html

    # No Siberia mentions inside Creator showcase or achievement modal (ignore global TZ picker "Новосибирск")
    showcase_start = html.index('id="creator-cosmos-universe"')
    showcase_end = html.index("</main>", showcase_start)
    showcase_html = html[showcase_start:showcase_end]
    assert "cc-cosmic-mascot" not in showcase_html
    assert "сибир" not in showcase_html.lower()
    assert "Космическая подпись" not in html
    assert "Вечная Зима Сибири" not in html

    for title in (
        "Архитектор Миров",
        "Повелитель Кода",
        "Звёздный Мороз",
        "Хранитель Времени",
        "Творец Знаний",
        "Абсолют 777",
    ):
        assert title in html


@pytest.mark.parametrize("viewer_role", ["student", "tutor", "parent", "admin"])
def test_creator_profile_visitor_view(tmp_path, monkeypatch, viewer_role):
    app = _make_app(tmp_path, monkeypatch)
    with app.app_context():
        creator = _create_user(
            "eohada",
            "creator",
            email="creator@boostudy.ru",
            tg_link="@eohada",
            tz="Asia/Tomsk",
            full_name="Егор Охада",
        )
        viewer = _create_user(
            f"viewer_{viewer_role}",
            viewer_role,
            email=f"{viewer_role}@example.com",
            tz="Europe/Moscow",
        )
        creator_id = creator.id
        viewer_id = viewer.id

    client = app.test_client()
    with app.app_context():
        viewer = db.session.get(User, viewer_id)
        _login(client, viewer)

    for url in ("/profile/creator", "/profile/eohada", f"/workspace/profile/{creator_id}"):
        resp = client.get(url)
        assert resp.status_code == 200, f"Expected 200 for {viewer_role} on {url}, got {resp.status_code}"
        html = resp.get_data(as_text=True)

        assert "creator-cosmos.css" in html
        assert "creator-cosmos.js" in html
        assert "777" in html
        assert "Архитектор Вселенной" in html
        assert "Звёздный Мороз" in html
        assert "Абсолют 777" in html
        assert "@eohada" in html
        assert "@@eohada" not in html
        assert "сибир" not in html.lower()
        assert "Космическая подпись" not in html

        # Private / owner-only controls and email must NOT appear for visitors
        assert "creator@boostudy.ru" not in html
        assert "Редактировать" not in html
        assert "Telegram и уведомления" not in html
        assert "Отвязать" not in html
        assert 'id="profile-edit-modal"' not in html
        assert 'id="creator-cosmos-universe"' in html
        assert 'data-viewer-mode="visitor"' in html


def test_regular_student_profile_is_isolated(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch)
    with app.app_context():
        student = _create_user(
            "student_one",
            "student",
            email="student@example.com",
            tg_link="@@student_tg",
            tz="Europe/Moscow",
            full_name="Иван Ученик",
        )
        student_id = student.id
        assert build_creator_showcase_context(student, student) is None

    client = app.test_client()
    with app.app_context():
        student = db.session.get(User, student_id)
        _login(client, student)

    resp = client.get("/workspace/profile")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    assert "creator-cosmos.css" not in html
    assert "creator-cosmos.js" not in html
    assert "Архитектор Вселенной" not in html
    assert "creator-cosmos-universe" not in html
    assert "@student_tg" in html
    assert "@@student_tg" not in html
