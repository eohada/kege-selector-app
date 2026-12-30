"""Tests for v3.42.0: separate 'admins' patchnotes audience & selective role dispatch."""
from __future__ import annotations

import pytest

from app import create_app
from app.models import TelegramDelivery, User, UserProfile, db
from app.qa.sandbox_mode import list_sandbox_tg_messages
from app.telegram.release_updates import (
    ReleaseUpdateProposal,
    create_proposal,
    dispatch_proposal_audiences,
    get_audience_counts,
    get_effective_sent_audiences,
    sanitize_telegram_html,
)
from tests.helpers.prod_parity import (
    apply_prod_feature_flags_app,
    apply_prod_feature_flags_env,
)


def _make_app(tmp_path, monkeypatch, *, sandbox: bool = False):
    apply_prod_feature_flags_env(monkeypatch)
    db_file = tmp_path / ("pn_v342_sb.sqlite" if sandbox else "pn_v342.sqlite")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("SECRET_KEY", "test-secret-v342")
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("SANDBOX_MODE", "1" if sandbox else "0")
    monkeypatch.setenv("SKIP_DB_INIT", "1")
    app = create_app()
    apply_prod_feature_flags_app(app)
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False
    app.config["SANDBOX_MODE"] = sandbox
    with app.app_context():
        db.create_all()
    return app


def _make_user(
    username: str,
    role: str,
    *,
    chat_id: int | None = None,
    is_active: bool = True,
    notif_enabled: bool = True,
) -> User:
    u = User(
        username=username,
        email=f"{username}@example.test",
        password_hash="x",
        role=role,
        is_active=is_active,
    )
    db.session.add(u)
    db.session.flush()
    p = UserProfile(
        user_id=u.id,
        telegram_chat_id=chat_id,
        telegram_notifications_enabled=notif_enabled,
    )
    db.session.add(p)
    db.session.commit()
    return u


def _login_as(client, user_id: int):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def _deliveries_by_user(proposal_id: int) -> dict[int, list[TelegramDelivery]]:
    rows = TelegramDelivery.query.filter(
        TelegramDelivery.dedupe_key.like(f"release_update:{proposal_id}:%")
    ).all()
    out: dict[int, list[TelegramDelivery]] = {}
    for r in rows:
        out.setdefault(r.user_id, []).append(r)
    return out


def test_selective_dispatch_and_followup_no_dupes(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox=False)
    with app.app_context():
        creator = _make_user("creator", "creator", chat_id=1001)
        chief = _make_user("chief_admin", "chief_admin", chat_id=1002)
        adm = _make_user("active_admin", "admin", chat_id=1003)
        banned_adm = _make_user("banned_admin", "admin", chat_id=1004, is_active=False)
        student = _make_user("stud1", "student", chat_id=2001)
        tutor = _make_user("tutor1", "tutor", chat_id=3001)
        parent = _make_user("parent1", "parent", chat_id=4001)
        _make_user("designer1", "designer", chat_id=5001)
        _make_user("muted_stud", "student", chat_id=2002, notif_enabled=False)

        counts = get_audience_counts()
        assert counts == {"students": 1, "tutors": 1, "parents": 1, "admins": 2}

        p = create_proposal(
            version="3.42.0",
            title="Тест выборочной рассылки",
            text_students="<b>ДЛЯ УЧЕНИКОВ</b> живые обновления",
            text_teachers="<b>ДЛЯ ПРЕПОДАВАТЕЛЕЙ</b> расписание 24 часа",
            text_parents="<b>ДЛЯ РОДИТЕЛЕЙ</b> кабинет семьи",
            text_admins="<b>ДЛЯ АДМИНОВ</b> QA-бот и пульт",
            git_sha="deadbeef",
            send_card=False,
        )
        assert p.status == "draft"
        assert p.sent_count == 0

        # Backward compatibility check for legacy proposal without text_admins/sent_audiences
        legacy = ReleaseUpdateProposal(
            version="3.31.1",
            title="Legacy release",
            text_students="Plain text for students",
            text_teachers="Plain text for teachers",
            status="sent",
            audience="students",
            sent_count=1,
        )
        db.session.add(legacy)
        db.session.commit()
        assert get_effective_sent_audiences(legacy) == ["students"]

        # Select ONLY students + admins
        res = dispatch_proposal_audiences(p.id, ["students", "admins"])
        assert res["ok"] is True
        assert res["sent_count"] == 3  # stud1 + chief_admin + active_admin
        assert res["dispatched_audiences"] == ["students", "admins"]
        assert res["sent_audiences"] == ["students", "admins"]

        by_user = _deliveries_by_user(p.id)
        assert set(by_user.keys()) == {student.id, chief.id, adm.id}
        assert banned_adm.id not in by_user
        assert tutor.id not in by_user
        assert parent.id not in by_user
        assert creator.id not in by_user

        # Verify each role received STRICTLY its own version
        st_text = by_user[student.id][0].payload["text"]
        assert "<b>ДЛЯ УЧЕНИКОВ</b>" in st_text
        assert "ДЛЯ АДМИНОВ" not in st_text
        assert "ДЛЯ ПРЕПОДАВАТЕЛЕЙ" not in st_text

        for uid in (chief.id, adm.id):
            ad_text = by_user[uid][0].payload["text"]
            assert "<b>ДЛЯ АДМИНОВ</b>" in ad_text
            assert "ДЛЯ УЧЕНИКОВ" not in ad_text

        # Follow-up dispatch strictly to tutors -> zero duplicates for students/admins
        res2 = dispatch_proposal_audiences(p.id, ["tutors", "students"])
        assert res2["ok"] is True
        assert res2["sent_count"] == 1
        assert res2["dispatched_audiences"] == ["tutors"]
        assert res2["skipped_audiences"] == ["students"]
        assert res2["sent_audiences"] == ["students", "tutors", "admins"]

        by_user2 = _deliveries_by_user(p.id)
        assert set(by_user2.keys()) == {student.id, chief.id, adm.id, tutor.id}
        assert len(by_user2[student.id]) == 1
        assert len(by_user2[chief.id]) == 1
        assert len(by_user2[adm.id]) == 1
        assert "<b>ДЛЯ ПРЕПОДАВАТЕЛЕЙ</b>" in by_user2[tutor.id][0].payload["text"]
        assert parent.id not in by_user2

        # Re-sending already sent audience is rejected safely
        res3 = dispatch_proposal_audiences(p.id, ["admins"])
        assert res3["ok"] is False
        assert res3["status_code"] == 409


def test_empty_text_validation_and_html_sanitizer(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox=False)
    with app.app_context():
        _make_user("adm", "admin", chat_id=9001)
        p = create_proposal(
            version="3.42.0",
            title="Пустой текст админам",
            text_students="Текст ученикам",
            text_teachers="Текст учителям",
            text_parents="",
            text_admins="",
            send_card=False,
        )
        res = dispatch_proposal_audiences(p.id, ["admins"])
        assert res["ok"] is False
        assert res["status_code"] == 400
        assert res.get("error_code") == "empty_text_for_audience"
        assert TelegramDelivery.query.count() == 0

        cleaned = sanitize_telegram_html('<b>ok</b> <script>alert(1)</script> <a href="https://boostudy.ru">site</a>')
        assert "<b>ok</b>" in cleaned
        assert "<script>" not in cleaned
        assert "&lt;script&gt;" in cleaned
        assert '<a href="https://boostudy.ru">site</a>' in cleaned


def test_rbac_admin_routes_and_sandbox_intercept(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox=True)
    with app.app_context():
        creator = _make_user("creator", "creator", chat_id=101)
        adm = _make_user("admin1", "admin", chat_id=102)
        stud = _make_user("stud1", "student", chat_id=103)
        p = create_proposal(
            version="3.42.0",
            title="Sandbox test",
            text_students="<b>Привет ученикам</b>",
            text_teachers="<b>Привет учителям</b>",
            text_parents="<b>Привет родителям</b>",
            text_admins="<b>Привет админам</b>",
            send_card=False,
        )
        pid = p.id
        adm_id = adm.id
        stud_id = stud.id
        creator_id = creator.id

    client = app.test_client()

    # admin & student forbidden from sending/editing
    _login_as(client, adm_id)
    assert client.post(f"/admin/telegram-links/releases/{pid}/send", json={"audiences": ["admins"]}).status_code == 403
    assert client.patch(f"/admin/telegram-links/releases/{pid}", json={"text_admins": "hack"}).status_code == 403

    _login_as(client, stud_id)
    assert client.post(f"/admin/telegram-links/releases/{pid}/send", json={"audiences": ["students"]}).status_code == 403

    # creator can edit & send in SANDBOX_MODE -> intercepted into sandbox_tg_outbox
    _login_as(client, creator_id)
    page = client.get("/admin/telegram-links")
    assert page.status_code == 200
    html_text = page.get_data(as_text=True)
    assert "Администраторы" in html_text
    assert "Как в Telegram" in html_text

    r_edit = client.patch(f"/admin/telegram-links/releases/{pid}", json={"text_admins": "<b>Обновлённый текст админов</b>"})
    assert r_edit.status_code == 200
    assert r_edit.get_json()["proposal"]["text_admins"] == "<b>Обновлённый текст админов</b>"

    r_send = client.post(f"/admin/telegram-links/releases/{pid}/send", json={"audiences": ["students", "admins"]})
    assert r_send.status_code == 200
    payload = r_send.get_json()
    assert payload["ok"] is True
    assert payload["sent_audiences"] == ["students", "admins"]
    assert payload["sent_count"] == 2

    with app.app_context():
        from app.qa.sandbox_mode import _MEM_TG_OUTBOX
        sb_msgs = list_sandbox_tg_messages(limit=20)
        all_msgs = sb_msgs if sb_msgs else list(_MEM_TG_OUTBOX)
        texts = [m["text"] for m in all_msgs]
        assert any("Привет ученикам" in t for t in texts)
        assert any("Обновлённый текст админов" in t for t in texts)
        assert not any("Привет учителям" in t for t in texts)
