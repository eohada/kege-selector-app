"""Tests for v3.19.0: release reactions, 1-5 ratings, comments, Command Center & Admin analytics."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest


def _make_app():
    from app import create_app

    app = create_app()
    app.config.update(
        TESTING=True,
        WTF_CSRF_ENABLED=False,
        SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
    )
    return app


def test_validator_requires_exact_feedback_cta():
    from app.telegram.release_updates import RELEASE_FEEDBACK_CTA, validate_release_copy

    good = (
        "Вышло обновление 3.19.0 на boostudy.ru\n\n"
        "- Добавили реакции к обновлениям\n"
        "- Добавили статистику оценок\n\n"
        f"{RELEASE_FEEDBACK_CTA}"
    )
    assert validate_release_copy(good, version="3.19.0") == []

    missing = "Вышло обновление 3.19.0 на boostudy.ru\n\n- Пункт один\n- Пункт два"
    assert any(RELEASE_FEEDBACK_CTA in e for e in validate_release_copy(missing, version="3.19.0"))

    distorted = f"Вышло обновление 3.19.0 на boostudy.ru\n\n- Пункт один\n- Пункт два\n\nОцените это обновление!"
    assert any(RELEASE_FEEDBACK_CTA in e for e in validate_release_copy(distorted, version="3.19.0"))

    no_blank = f"Вышло обновление 3.19.0 на boostudy.ru\n\n- Пункт один\n- Пункт два\n{RELEASE_FEEDBACK_CTA}"
    assert any("пустая строка" in e for e in validate_release_copy(no_blank, version="3.19.0"))


def test_keyboard_builder_two_rows_and_highlight():
    from app.telegram.release_feedback import build_release_feedback_keyboard

    kb = build_release_feedback_keyboard(27, selected_emoji="fire", selected_rating=5)
    rows = kb["inline_keyboard"]
    assert len(rows) == 2
    assert len(rows[0]) == 4
    assert len(rows[1]) == 5
    for row in rows:
        for btn in row:
            assert len(btn["callback_data"].encode("utf-8")) <= 64
    assert rows[0][2]["text"] == "✓ 🔥"
    assert rows[0][0]["text"] == "👍"
    assert rows[1][4]["text"] == "✓ 5"
    assert rows[1][0]["text"] == "1"


def test_reaction_rating_comment_skip_and_command_center():
    from app.models import User, UserProfile, db
    from app.telegram.release_feedback import (
        clear_awaiting_feedback,
        get_all_releases_feedback_summary,
        get_awaiting_feedback,
        get_release_feedback_stats,
        record_release_comment,
        record_release_reaction,
        set_awaiting_feedback,
    )
    from app.telegram.release_updates import ReleaseUpdateProposal
    from app.telegram.v3.screens.release_feedback import (
        handle_release_feedback_text,
        render_release_stats_detail,
        render_release_stats_list,
    )

    app = _make_app()
    with app.app_context():
        db.create_all()
        stud = User(username="kuhalskv", email="k@t.local", password_hash="x", role="student", is_active=True)
        tch = User(username="tutor1", email="t@t.local", password_hash="x", role="tutor", is_active=True)
        db.session.add_all([stud, tch])
        db.session.flush()
        db.session.add(UserProfile(user_id=stud.id, telegram_chat_id=974906383, first_name="Вика", last_name="К."))
        db.session.add(UserProfile(user_id=tch.id, telegram_chat_id=555555, first_name="Игорь", last_name="П."))
        prop = ReleaseUpdateProposal(
            version="3.17.0",
            title="Черепаха и статусы ДЗ",
            text_students="S",
            text_teachers="T",
            status="sent",
            sent_count=2,
        )
        db.session.add(prop)
        db.session.commit()
        pid = prop.id

        # 1. Tap fire -> prompt should be sent once
        r1 = record_release_reaction(pid, chat_id=974906383, emoji="fire", user=stud)
        assert r1["entry"]["emoji"] == "fire"
        assert r1["entry"]["rating"] is None
        assert r1["should_prompt"] is True
        set_awaiting_feedback(974906383, pid, "3.17.0")

        # 2. Tap 5 -> prompt MUST NOT duplicate
        r2 = record_release_reaction(pid, chat_id=974906383, rating=5, user=stud)
        assert r2["entry"]["emoji"] == "fire"
        assert r2["entry"]["rating"] == 5
        assert r2["should_prompt"] is False

        # 3. Change fire -> like -> rating 5 stays intact!
        r3 = record_release_reaction(pid, chat_id=974906383, emoji="like", user=stud)
        assert r3["entry"]["emoji"] == "like"
        assert r3["entry"]["rating"] == 5
        assert r3["should_prompt"] is False

        # 4. Save comment -> awaiting cleared
        r_cm = record_release_comment(pid, chat_id=974906383, comment_text="Черепаха супер!", user=stud)
        assert r_cm["entry"]["comment"] == "Черепаха супер!"
        assert get_awaiting_feedback(974906383) is None

        # 5. Teacher rates 4 and then sends /start -> awaiting cleared without saving comment
        record_release_reaction(pid, chat_id=555555, emoji="fire", rating=4, user=tch)
        set_awaiting_feedback(555555, pid, "3.17.0")
        fake_update = SimpleNamespace(
            effective_chat=SimpleNamespace(id=555555, type="private"),
            effective_message=SimpleNamespace(text="/start", reply_text=AsyncMock()),
            effective_user=None,
        )
        handled = asyncio.run(handle_release_feedback_text(fake_update, tch))
        assert handled is False
        assert get_awaiting_feedback(555555) is None
        clear_awaiting_feedback(555555)

        # 6. Summary & Command Center rendering
        summary = get_all_releases_feedback_summary()
        assert summary["totals"]["releases"] == 1
        assert summary["totals"]["total_reactions"] == 2
        assert summary["totals"]["total_ratings"] == 2
        assert summary["totals"]["avg_rating"] == 4.5
        assert summary["totals"]["total_comments"] == 1

        stats = get_release_feedback_stats(pid)
        assert stats["emoji_counts"]["like"] == 1
        assert stats["emoji_counts"]["fire"] == 1
        assert stats["rating_dist"]["5"] == 1
        assert stats["rating_dist"]["4"] == 1

        list_txt, list_kb = render_release_stats_list(page=0)
        assert "v3.17.0" in list_txt
        assert "4.5" in list_txt
        assert len(list_kb.inline_keyboard) >= 2

        det_txt, det_kb = render_release_stats_detail(pid, comments_page=0)
        assert "Черепаха супер!" in det_txt
        assert "4.50 / 5" in det_txt
        assert "5★" in det_txt
        assert len(det_kb.inline_keyboard) >= 1


def test_admin_release_feedback_api_rbac_csv_and_playwright():
    pw = pytest.importorskip("playwright.sync_api")
    from app.models import User, db
    from app.telegram.release_feedback import record_release_comment, record_release_reaction
    from app.telegram.release_updates import ReleaseUpdateProposal

    app = _make_app()
    with app.app_context():
        db.create_all()
        creator = User(username="creator_rf", email="c@rf.local", password_hash="x", role="creator", is_active=True)
        student = User(username="stud_rf", email="s@rf.local", password_hash="x", role="student", is_active=True)
        db.session.add_all([creator, student])
        db.session.flush()
        prop = ReleaseUpdateProposal(
            version="3.17.0",
            title="Интерактивная Черепаха",
            text_students="Студенческий текст",
            text_teachers="Учительский текст",
            status="sent",
            sent_count=1,
        )
        db.session.add(prop)
        db.session.commit()
        pid, creator_id, student_id = prop.id, creator.id, student.id

        record_release_reaction(pid, chat_id=12345, emoji="fire", rating=5, user=student)
        record_release_comment(pid, chat_id=12345, comment_text="Очень удобный масштаб!", user=student)

        with app.test_client() as client:
            # RBAC: student gets 403
            with client.session_transaction() as sess:
                sess["_user_id"] = str(student_id)
                sess["_fresh"] = True
            assert client.get(f"/admin/telegram-links/releases/{pid}/feedback").status_code == 403
            assert client.get(f"/admin/telegram-links/releases/{pid}/feedback.csv").status_code == 403

            # Admin gets 200 JSON + UTF-8 BOM CSV
            with client.session_transaction() as sess:
                sess["_user_id"] = str(creator_id)
                sess["_fresh"] = True
            rj = client.get(f"/admin/telegram-links/releases/{pid}/feedback")
            assert rj.status_code == 200
            payload = rj.get_json()
            assert payload["ok"] is True
            assert payload["rating_avg"] == 5.0
            assert payload["comment_count"] == 1
            assert payload["responses"][0]["comment"] == "Очень удобный масштаб!"

            rc = client.get(f"/admin/telegram-links/releases/{pid}/feedback.csv")
            assert rc.status_code == 200
            csv_bytes = rc.get_data()
            assert csv_bytes.startswith(b"\xef\xbb\xbf")
            assert "Очень удобный масштаб!" in csv_bytes.decode("utf-8-sig")

            page_html = client.get("/admin/telegram-links").get_data(as_text=True)

    # Playwright 1920x1080 light + dark check
    page_errors = []
    console_errors = []
    with pw.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1920, "height": 1080})
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

        # Stub the JSON feedback endpoint so Drawer renders live without external server
        page.route(
            f"**/admin/telegram-links/releases/{pid}/feedback",
            lambda route: route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(payload, ensure_ascii=False),
            ),
        )
        page.set_content(page_html, wait_until="domcontentloaded")
        # Provide minimal AdminV2 & fetch stub for about:blank Playwright render
        page.evaluate(
            """(mockData) => {
                if (!window.AdminV2) {
                    window.AdminV2 = {
                        openDrawer(id) { const el = document.getElementById(id); if (el) el.setAttribute('aria-hidden', 'false'); },
                        closeDrawer(id) { const el = document.getElementById(id); if (el) el.setAttribute('aria-hidden', 'true'); },
                        getCsrfToken() { return ''; },
                        toast() {},
                    };
                }
                const origFetch = window.fetch;
                window.fetch = async (url, opts) => {
                    if (String(url).includes('/feedback')) {
                        return new Response(JSON.stringify(mockData), {
                            status: 200,
                            headers: { 'Content-Type': 'application/json' },
                        });
                    }
                    return origFetch(url, opts);
                };
            }""",
            payload,
        )
        for theme in ("light", "dark"):
            page.evaluate(f"document.documentElement.setAttribute('data-theme', '{theme}')")
            page.locator("#tg-tab-releases").click()
            assert page.locator("#tg-panel-releases").is_visible()
            overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1")
            assert overflow is False, f"Overflow in {theme}"

        page.locator(f'tr[data-rel-id="{pid}"]').click()
        page.wait_for_selector("#tgr-pane-analytics")
        content = page.locator("#tgr-body").inner_text()
        assert "5.00" in content
        assert "Очень удобный масштаб!" in content
        browser.close()

    assert page_errors == []
    assert console_errors == []
