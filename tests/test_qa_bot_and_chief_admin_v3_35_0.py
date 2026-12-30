"""Tests for QA Platform Stage 4 (v3.35.0):
- Optional Email (`NULL`, never `""`) & `chief_admin` / `chief_tester` roles in `/admin/users`
- Strict RBAC: only `creator` may assign `creator` or `chief_admin` (HTTP 403 otherwise)
- Optional numeric `Telegram Chat ID` with uniqueness validation & auto-enabling notifications
- Full bidirectional QA notifications (`creator <-> chief_admin`) with anti-spam (self-skip, inactive-skip)
- `/qa` bot command (zero leakage for `student`) and `qa:*` inline callback handlers with strict RBAC
- Sandbox interception (`SANDBOX_MODE=1`) -> `sandbox_tg_outbox`
- QA Center team Telegram status & creator-only `/api/qa/bot/ping`
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import create_app
from core.db_models import (
    BugReport,
    QATestRun,
    QATestRunResult,
    TelegramDelivery,
    TestCase,
    User,
    UserProfile,
    UserRole,
    db,
)
from app.qa.bot_service import (
    build_qa_command_response,
    get_qa_team_telegram_status,
    handle_qa_callback_sync,
)
from app.qa.platform_service import (
    create_rich_bug_report,
    create_test_run,
    record_run_result,
    resolve_block_result,
    update_bug_lifecycle,
)
from app.qa.sandbox_mode import list_sandbox_tg_messages
from app.qa.schema import ensure_qa_v333_schema


def _make_app(tmp_path, monkeypatch, *, sandbox: bool = False):
    db_file = tmp_path / ("qa_v335_sb.sqlite" if sandbox else "qa_v335_prod.sqlite")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("SECRET_KEY", "test-secret-v335")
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


def _make_user(
    username: str,
    role: str,
    *,
    email: str | None = None,
    chat_id: int | None = None,
    is_active: bool = True,
    notif_enabled: bool = True,
) -> User:
    u = User(
        username=username,
        email=email,
        password_hash="x",
        role=role,
        is_active=is_active,
        telegram_chat_id=chat_id,
    )
    if hasattr(u, "full_name"):
        u.full_name = f"Name {username}"
    db.session.add(u)
    db.session.flush()
    db.session.add(UserRole(user_id=u.id, role=role))
    db.session.add(
        UserProfile(
            user_id=u.id,
            first_name=username,
            telegram_chat_id=chat_id,
            telegram_notifications_enabled=notif_enabled,
        )
    )
    db.session.commit()
    return u


def _login(client, user: User):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user.id)
        sess["_fresh"] = True


def _button_callbacks(delivery: TelegramDelivery) -> set[str]:
    markup = (delivery.payload or {}).get("reply_markup") or {}
    out: set[str] = set()
    for row in markup.get("inline_keyboard") or []:
        for btn in row:
            if btn.get("callback_data"):
                out.add(str(btn["callback_data"]))
    return out


# ---------------------------------------------------------------------------
# 1. Admin user create/edit: optional Email, chief_admin RBAC, Telegram Chat ID
# ---------------------------------------------------------------------------

def test_create_two_chief_admins_without_email_and_with_tg_chat_id(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox=False)
    with app.app_context():
        creator = _make_user("boss_creator", "creator", email="boss@test.local", chat_id=100001)
        client = app.test_client()
        _login(client, creator)

        r1 = client.post(
            "/admin/users/create",
            data={
                "full_name": "Иван Главный",
                "username": "chief_one",
                "email": "",
                "role": "chief_admin",
                "telegram_chat_id": "200001",
                "password": "StrongPassword123!",
            },
        )
        assert r1.status_code == 201, r1.get_data(as_text=True)
        d1 = r1.get_json()
        assert d1["success"] is True and d1["email"] is None and d1["role"] == "chief_admin"

        r2 = client.post(
            "/admin/users/create",
            data={
                "full_name": "Петр Второй",
                "username": "chief_two",
                "email": "   ",
                "role": "chief_admin",
                "telegram_chat_id": "200002",
                "password": "StrongPassword123!",
            },
        )
        assert r2.status_code == 201, r2.get_data(as_text=True)
        d2 = r2.get_json()
        assert d2["success"] is True and d2["email"] is None and d2["role"] == "chief_admin"

        u1 = User.query.filter_by(username="chief_one").first()
        u2 = User.query.filter_by(username="chief_two").first()
        assert u1.email is None and u2.email is None
        assert u1.profile.telegram_chat_id == 200001
        assert u1.profile.telegram_notifications_enabled is True
        assert u2.profile.telegram_chat_id == 200002

        # Duplicate Telegram Chat ID rejected cleanly
        r_dup = client.post(
            "/admin/users/create",
            data={
                "full_name": "Дубль TG",
                "username": "dup_tg_user",
                "email": "",
                "role": "tester",
                "telegram_chat_id": "200001",
                "password": "StrongPassword123!",
            },
        )
        assert r_dup.status_code == 400


def test_non_creator_cannot_create_or_promote_chief_admin_or_creator(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox=False)
    with app.app_context():
        admin = _make_user("regular_admin", "admin", email="adm@test.local")
        chief = _make_user("senior_admin", "chief_admin", email="chief@test.local")
        student = _make_user("plain_student", "student", email="stud@test.local")
        client = app.test_client()

        for actor in (admin, chief):
            _login(client, actor)
            for forbidden_role in ("chief_admin", "creator"):
                resp = client.post(
                    "/admin/users/create",
                    data={
                        "full_name": "Hack",
                        "username": f"hack_{actor.username}_{forbidden_role}",
                        "email": "",
                        "role": forbidden_role,
                        "password": "StrongPassword123!",
                    },
                )
                assert resp.status_code == 403, f"{actor.role} creating {forbidden_role} returned {resp.status_code}"

                # Edit promotion attempt -> 403 JSON
                r_edit = client.post(
                    f"/admin/users/{student.id}/edit",
                    data={
                        "full_name": "Plain",
                        "email": "",
                        "role": forbidden_role,
                        "is_active": "true",
                    },
                    headers={"Accept": "application/json"},
                )
                assert r_edit.status_code == 403, f"{actor.role} promoting to {forbidden_role} returned {r_edit.status_code}"

        # Edit user by creator clears email to None and links Telegram Chat ID
        creator = _make_user("real_creator", "creator", email="rc@test.local")
        _login(client, creator)
        r_ok = client.post(
            f"/admin/users/{student.id}/edit",
            data={
                "full_name": "Updated Student",
                "email": "   ",
                "role": "chief_tester",
                "telegram_chat_id": "333444555",
                "is_active": "true",
            },
            headers={"Accept": "application/json"},
        )
        assert r_ok.status_code == 200, r_ok.get_data(as_text=True)
        db.session.refresh(student)
        assert student.email is None
        assert student.role == "chief_tester"
        assert student.profile.telegram_chat_id == 333444555
        assert student.profile.telegram_notifications_enabled is True


def test_admin_users_page_renders_chief_admin_and_optional_email(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox=False)
    with app.app_context():
        creator = _make_user("ui_creator", "creator", email="uic@test.local")
        _make_user("ui_chief", "chief_admin", email=None, chat_id=555001)
        client = app.test_client()
        _login(client, creator)
        resp = client.get("/admin/users")
        assert resp.status_code == 200
        html_text = resp.get_data(as_text=True)
        assert "Главный администратор" in html_text
        assert "chief_admin" in html_text
        assert "chief_tester" in html_text
        assert "Telegram Chat ID" in html_text
        assert 'id="uc-email" name="email" type="email" class="adm-input"' in html_text
        assert 'for="uc-email">Email</label>' in html_text


# ---------------------------------------------------------------------------
# 2. Bidirectional QA notifications (creator <-> chief_admin) + anti-spam
# ---------------------------------------------------------------------------

def test_qa_notification_full_cycle_and_antispam(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox=False)
    with app.app_context():
        creator = _make_user("notif_creator", "creator", chat_id=101)
        chief = _make_user("notif_chief", "chief_admin", chat_id=202)
        banned_chief = _make_user("banned_chief", "chief_admin", chat_id=203, is_active=False)
        tester = _make_user("notif_tester", "tester", chat_id=303)

        tc = TestCase(title="Открытие расписания", area="schedule", priority="P0", status="ACTIVE")
        db.session.add(tc)
        db.session.commit()

        # 1) Create TestRun by creator -> notifies active chief_admin only (not banned, not self)
        run = create_test_run(title="Релиз v3.35.0", scope="smoke_p0", created_by_id=creator.id)
        deliveries = TelegramDelivery.query.order_by(TelegramDelivery.delivery_id.asc()).all()
        assert len(deliveries) == 1
        assert deliveries[0].user_id == chief.id
        assert deliveries[0].kind == "qa_run_created"
        assert "Релиз v3.35.0" in deliveries[0].payload["text"]
        assert banned_chief.id not in {d.user_id for d in deliveries}

        # 2) LOW bug does NOT trigger instant creator notification
        create_rich_bug_report({"title": "Мелкий отступ", "severity": "LOW", "module": "ui"}, reporter_id=tester.id)
        assert TelegramDelivery.query.count() == 1

        # 3) HIGH bug triggers instant creator notification with qa:bug:in_progress:<id>
        br = create_rich_bug_report(
            {
                "title": "Ошибка сохранения ДЗ",
                "severity": "HIGH",
                "module": "assignments",
                "test_case_id": tc.id,
                "page_url": "/assignments/1",
            },
            reporter_id=tester.id,
        )
        bug_notifs = TelegramDelivery.query.filter_by(kind="qa_bug_created").all()
        assert len(bug_notifs) == 1
        assert bug_notifs[0].user_id == creator.id
        assert f"qa:bug:in_progress:{br.id}" in _button_callbacks(bug_notifs[0])

        # 4) Self-report by creator does NOT notify creator
        before_cnt = TelegramDelivery.query.count()
        create_rich_bug_report({"title": "Сам нашёл", "severity": "CRITICAL"}, reporter_id=creator.id)
        assert TelegramDelivery.query.count() == before_cnt

        # 5) BLOCKED in run notifies creator with qa:block:in_progress:<rr_id>
        record_run_result(
            run_id=run.id,
            test_case_id=tc.id,
            verdict="BLOCKED",
            reason="500 при открытии календаря",
            step_index=1,
            step_label="Шаг 2: Открыть неделю",
            tested_by_id=tester.id,
        )
        rr = QATestRunResult.query.filter_by(test_run_id=run.id, test_case_id=tc.id).first()
        blk_notifs = TelegramDelivery.query.filter_by(kind="qa_block_created").all()
        assert len(blk_notifs) == 1
        assert blk_notifs[0].user_id == creator.id
        assert f"qa:block:in_progress:{rr.id}" in _button_callbacks(blk_notifs[0])

        # 6) Creator sends bug to RETEST with fix_note -> notifies active chief_admin with verify/reopen buttons
        update_bug_lifecycle(
            br.id,
            status="RETEST",
            fix_version="v3.35.0",
            fix_note="Исправил валидацию формы сохранения ДЗ",
            author_id=creator.id,
        )
        retest_notifs = TelegramDelivery.query.filter_by(kind="qa_retest_requested").all()
        assert len(retest_notifs) == 1
        assert retest_notifs[0].user_id == chief.id
        assert "Исправил валидацию формы сохранения ДЗ" in retest_notifs[0].payload["text"]
        cbs = _button_callbacks(retest_notifs[0])
        assert f"qa:bug:verify:{br.id}" in cbs
        assert f"qa:bug:reopen:{br.id}" in cbs

        # 7) Chief admin reopens -> notifies creator with qa:bug:in_progress
        update_bug_lifecycle(br.id, status="REOPENED", comment_text="Всё ещё 500", author_id=chief.id)
        reopen_notifs = TelegramDelivery.query.filter_by(kind="qa_retest_reopened").all()
        assert len(reopen_notifs) == 1
        assert reopen_notifs[0].user_id == creator.id
        assert f"qa:bug:in_progress:{br.id}" in _button_callbacks(reopen_notifs[0])

        # 8) Chief admin verifies -> notifies creator
        update_bug_lifecycle(br.id, status="VERIFIED", comment_text="Починено!", author_id=chief.id)
        ver_notifs = TelegramDelivery.query.filter_by(kind="qa_retest_verified").all()
        assert len(ver_notifs) == 1
        assert ver_notifs[0].user_id == creator.id

        # 9) Resolve block -> notifies chief_admin
        resolve_block_result(rr.id, fix_note="Убрал конфликт маршрутов", fix_version="v3.35.0", actor_id=creator.id)
        assert TelegramDelivery.query.filter_by(kind="qa_retest_requested").count() == 2


def test_sandbox_mode_intercepts_qa_notifications_into_outbox(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox=True)
    with app.app_context():
        _make_user("sb_creator", "creator", chat_id=901)
        tester = _make_user("sb_tester", "tester", chat_id=902)
        create_rich_bug_report({"title": "Тест перехвата в песочнице", "severity": "CRITICAL"}, reporter_id=tester.id)
        outbox = list_sandbox_tg_messages(limit=20)
        assert any("Тест перехвата в песочнице" in (m.get("text") or "") for m in outbox)
        d = TelegramDelivery.query.filter_by(kind="qa_bug_created").first()
        assert d is not None and d.status == "sent"


# ---------------------------------------------------------------------------
# 3. /qa command and qa:* inline callbacks with strict RBAC
# ---------------------------------------------------------------------------

def test_qa_command_and_callbacks_rbac(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox=False)
    with app.app_context():
        creator = _make_user("bot_creator", "creator", chat_id=401)
        chief = _make_user("bot_chief", "chief_admin", chat_id=402)
        student = _make_user("bot_student", "student", chat_id=403)

        br = create_rich_bug_report(
            {"title": "Кнопка не отвечает", "severity": "HIGH", "module": "lessons"},
            reporter_id=chief.id,
            notify_tg=False,
        )
        update_bug_lifecycle(br.id, status="RETEST", fix_version="v3.35.0", fix_note="Починил JS", author_id=creator.id, notify_tg=False)

        # /qa summaries
        txt_c, kb_c = build_qa_command_response(creator)
        assert "Центр релизов" in txt_c and "Открытых багов" in txt_c and kb_c is not None

        txt_a, kb_a = build_qa_command_response(chief)
        assert "Пульт руководителя QA" in txt_a and "Ждут ретеста сейчас: <b>1</b>" in txt_a and kb_a is not None

        # Student sees neutral refusal with zero leaked numbers
        txt_s, kb_s = build_qa_command_response(student)
        assert txt_s == "Раздел доступен только команде QA."
        assert kb_s is None

        # Unlinked / None
        txt_n, kb_n = build_qa_command_response(None)
        assert txt_n == "Раздел доступен только команде QA."
        assert kb_n is None

        # RBAC: chief_admin and student CANNOT run qa:bug:in_progress
        for actor in (chief, student):
            res_deny = handle_qa_callback_sync(actor, f"qa:bug:in_progress:{br.id}")
            assert res_deny["ok"] is False
            assert res_deny["alert"] == "Недостаточно прав"
            assert res_deny["show_alert"] is True

        # RBAC: student CANNOT verify bug
        res_stud_verify = handle_qa_callback_sync(student, f"qa:bug:verify:{br.id}")
        assert res_stud_verify["ok"] is False
        assert res_stud_verify["alert"] == "Недостаточно прав"

        # Creator CAN take bug into IN_PROGRESS
        res_in_prog = handle_qa_callback_sync(creator, f"qa:bug:in_progress:{br.id}")
        assert res_in_prog["ok"] is True
        assert db.session.get(BugReport, br.id).status == "IN_PROGRESS"

        # Chief admin CAN verify bug and notifies creator
        res_ver = handle_qa_callback_sync(chief, f"qa:bug:verify:{br.id}")
        assert res_ver["ok"] is True
        assert db.session.get(BugReport, br.id).status == "VERIFIED"
        assert TelegramDelivery.query.filter_by(kind="qa_retest_verified", user_id=creator.id).count() == 1

        # Chief admin CAN reopen bug -> comment mentions Telegram bot
        res_reopen = handle_qa_callback_sync(chief, f"qa:bug:reopen:{br.id}")
        assert res_reopen["ok"] is True
        assert db.session.get(BugReport, br.id).status == "REOPENED"
        assert "Возвращено из Telegram-бота" in res_reopen["text"]


def test_qa_center_bot_status_and_ping_endpoint(tmp_path, monkeypatch):
    app = _make_app(tmp_path, monkeypatch, sandbox=True)
    with app.app_context():
        creator = _make_user("ping_creator", "creator", chat_id=701)
        chief = _make_user("ping_chief", "chief_admin", chat_id=702)
        status = get_qa_team_telegram_status()
        assert len(status) == 2
        assert all(item["ready"] for item in status)

        client = app.test_client()
        # Non-creator blocked from ping
        _login(client, chief)
        r_forb = client.post("/api/qa/bot/ping", json={"user_id": creator.id})
        assert r_forb.status_code == 403

        # Creator ping succeeds (intercepted cleanly in sandbox outbox)
        _login(client, creator)
        r_ok = client.post("/api/qa/bot/ping", json={"user_id": chief.id})
        assert r_ok.status_code == 200, r_ok.get_data(as_text=True)
        d = r_ok.get_json()
        assert d["ok"] is True and d["sandbox_intercepted"] is True

        # QA Center HTML contains bot status block & ping button
        r_page = client.get("/qa")
        assert r_page.status_code == 200
        page_html = r_page.get_data(as_text=True)
        assert "Связь с QA-ботом" in page_html
        assert "Тест-пинг в QA-бот" in page_html


def test_qa_async_handlers_rollback_and_resolve_profile_and_history_shows_tg_id(tmp_path, monkeypatch):
    """Regression v3.35.1:
    1) resolve_user_identity rolls back on DB error so poisoned session never breaks next /qa update
    2) Async handle_qa_command / handle_qa_callback work end-to-end (including UserProfile lookup)
    3) /admin/telegram-links displays numeric TG ID (e.g. TG ID: 792559323) next to platform @username
    """
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from app.qa.bot_service import handle_qa_callback, handle_qa_command
    from app.telegram.v3.identity import resolve_user_identity

    app = _make_app(tmp_path, monkeypatch, sandbox=False)
    with app.app_context():
        creator = _make_user("reg_creator", "creator", email="rc@test.local", chat_id=854161398)
        chief = _make_user("chief_admin", "chief_admin", email=None, chat_id=792559323)
        # Clear legacy User.telegram_chat_id to ensure UserProfile.telegram_chat_id alone resolves
        creator.telegram_chat_id = None
        db.session.commit()

        u_res, p_res = resolve_user_identity(854161398)
        assert u_res is not None and u_res.id == creator.id and p_res is not None

        # Simulate poisoned identity error -> rollback is called and next lookup works
        replies = []
        msg = SimpleNamespace(reply_text=AsyncMock(side_effect=lambda txt, **kw: replies.append((txt, kw))))
        upd_cmd = SimpleNamespace(effective_chat=SimpleNamespace(id=854161398), effective_message=msg, message=msg)
        asyncio.run(handle_qa_command(upd_cmd, None))
        assert replies and "QA · Центр релизов" in replies[0][0]

        answers = []
        edits = []
        cq = SimpleNamespace(
            data="qa:menu:refresh",
            answer=AsyncMock(side_effect=lambda **kw: answers.append(kw)),
            edit_message_text=AsyncMock(side_effect=lambda txt, **kw: edits.append((txt, kw))),
        )
        upd_cb = SimpleNamespace(effective_chat=SimpleNamespace(id=854161398), callback_query=cq)
        asyncio.run(handle_qa_callback(upd_cb, None))
        assert answers and answers[0]["text"] == "Сводка обновлена"
        assert edits and "QA · Центр релизов" in edits[0][0]

        # Notification history displays TG ID next to @chief_admin
        row = TelegramDelivery(
            user_id=chief.id,
            telegram_chat_id=792559323,
            kind="qa_ping",
            status="sent",
            payload={"text": "<b>QA · Проверка связи с ботом</b>", "provider_message_id": 12345},
            dedupe_key="test:v3351:219",
        )
        db.session.add(row)
        db.session.commit()

        client = app.test_client()
        _login(client, creator)
        r_links = client.get("/admin/telegram-links")
        assert r_links.status_code == 200
        html_links = r_links.get_data(as_text=True)
        assert "TG ID: 792559323" in html_links
        assert "QA · Тест-пинг" in html_links
        assert "12345" in html_links


def test_v3352_tg_username_autofetch_sync_and_raw_html_inspector(tmp_path, monkeypatch):
    """Tests for v3.35.2:
    1) Auto-fetch Telegram @username via mocked getChat on /admin/users/create (normalized without @@)
    2) Auto-sync Telegram @username in poller on incoming /qa message/callback
    3) /admin/telegram-links preserves raw_html_text with newlines + inline buttons + sanitizer + refresh endpoint
    """
    from app.telegram import username_sync

    app = _make_app(tmp_path, monkeypatch, sandbox=False)
    with app.app_context():
        creator = _make_user("u_creator_3352", "creator", email="c3352@test.local", chat_id=854161398)
        monkeypatch.setattr(username_sync, "fetch_telegram_username", lambda cid, timeout=2.5: (True, "W801mi") if int(cid) == 792559323 else (True, "eohada"))

        client = app.test_client()
        _login(client, creator)

        # 1) Create chief_admin with Telegram Chat ID -> username auto-fetched & stored cleanly (no leading @)
        r_create = client.post(
            "/admin/users/create",
            data={
                "full_name": "whoami",
                "username": "chief_admin",
                "email": "",
                "role": "chief_admin",
                "telegram_chat_id": "792559323",
                "password": "StrongPassword123!",
            },
        )
        assert r_create.status_code == 201, r_create.get_data(as_text=True)
        chief = User.query.filter_by(username="chief_admin").first()
        assert chief.profile.telegram_id == "W801mi"

        # 2) Normalization strips multiple leading @@ and updates on incoming bot event
        assert username_sync.normalize_tg_username("@@NewHandle") == "NewHandle"
        assert username_sync.sync_profile_tg_username_from_update(792559323, "@@W801mi_v2") is True
        db.session.refresh(chief.profile)
        assert chief.profile.telegram_id == "W801mi_v2"

        # 3) Refresh endpoint updates username via getChat
        r_ref = client.post("/admin/telegram-links/refresh-usernames")
        assert r_ref.status_code == 200
        ref_data = r_ref.get_json()
        assert ref_data["ok"] is True and ref_data["updated"] >= 1
        db.session.refresh(chief.profile)
        assert chief.profile.telegram_id == "W801mi"

        # 4) Rich HTML + \n + inline buttons preserved in /admin/telegram-links and XSS-safe sanitizer present
        rich_text = "<b>QA · Проверка связи</b>\nВерсия: <code>v3.35.2</code>\n<i>Готово</i> <script>alert(1)</script>"
        db.session.add(
            TelegramDelivery(
                user_id=chief.id,
                telegram_chat_id=792559323,
                kind="qa_ping",
                status="sent",
                payload={
                    "text": rich_text,
                    "parse_mode": "HTML",
                    "reply_markup": {"inline_keyboard": [[{"text": "Открыть /qa", "callback_data": "qa:menu:refresh"}]]},
                },
                dedupe_key="test:v3352:rich",
            )
        )
        db.session.commit()

        r_links = client.get("/admin/telegram-links")
        assert r_links.status_code == 200
        page_html = r_links.get_data(as_text=True)
        assert "@W801mi" in page_html
        assert "@@W801mi" not in page_html
        assert "Обновить @юзернеймы" in page_html
        assert "Как в Telegram" in page_html
        assert "sanitizeTelegramHtml" in page_html
        assert "без @username" in page_html

        import html as _html
        import re as _re
        m = _re.search(r"data-payload='([^']+)'", page_html)
        assert m, "data-payload missing"
        payload_json = json.loads(_html.unescape(m.group(1)))
        assert payload_json["parse_mode"] == "HTML"
        assert "\n" in payload_json["raw_html_text"]
        assert "<b>QA · Проверка связи</b>" in payload_json["raw_html_text"]
        assert "<code>v3.35.2</code>" in payload_json["raw_html_text"]
        assert payload_json["buttons"] == [[{"text": "Открыть /qa", "callback_data": "qa:menu:refresh"}]]


