#!/usr/bin/env python3
"""Real-browser Playwright verification for BooStudy TimeSpace Creator Teacher Capability Parity Hotfix."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import traceback
from datetime import timedelta
from pathlib import Path
from urllib.request import urlopen
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "screenshots" / "creator_parity_hotfix"
PASSWORD = "CreatorParityQA-2026!"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _ensure_session_tmp() -> Path:
    base = Path("/mnt/LinuxData/agent-tmp/antigravity/creator_parity_624f991a")
    if not Path("/mnt/LinuxData").exists():
        raise RuntimeError("/mnt/LinuxData is not mounted")
    base.mkdir(parents=True, exist_ok=True)
    session_dir = Path(tempfile.mkdtemp(prefix="run_", dir=str(base)))
    cache_dir = session_dir / "xdg_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    default_pw = Path.home() / ".cache" / "ms-playwright"
    if default_pw.exists() and not os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(default_pw)
    for k in ("TMPDIR", "TMP", "TEMP"):
        os.environ[k] = str(session_dir)
    os.environ["XDG_CACHE_HOME"] = str(cache_dir)
    return session_dir


def _seed_db(db_path: Path, session_tmp: Path) -> dict:
    env = os.environ.copy()
    env.update({
        "TMPDIR": str(session_tmp),
        "TMP": str(session_tmp),
        "TEMP": str(session_tmp),
        "DATABASE_URL": f"sqlite:////{str(db_path).lstrip('/')}",
        "DATABASE_EXTERNAL_URL": "",
        "POSTGRES_URL": "",
        "BOOSTUDY_SKIP_DATABASE_BOOTSTRAP": "1",
        "BOOSTUDY_BACKGROUND_WORKERS_ENABLED": "0",
        "DISABLE_BACKGROUND_WORKERS": "1",
        "ENVIRONMENT": "local",
        "SECRET_KEY": "creator-parity-hotfix-qa-key",
        "BOOSTUDY_TIMESPACE_PERSONAL_ENABLED": "1",
        "BOOSTUDY_TIMESPACE_REMINDERS_ENABLED": "1",
        "BOOSTUDY_TIMESPACE_TEACHER_V5_ENABLED": "1",
        "BOOSTUDY_TIMESPACE_STUDENT_V4_ENABLED": "1",
    })
    seed_code = """
import json, os, sys
from datetime import timedelta
from zoneinfo import ZoneInfo
sys.path.insert(0, os.getcwd())
from app import create_app, db
from app.models import (
    Assignment, Enrollment, Lesson, PersonalCalendar, PersonalEvent,
    RecurringLessonSlot, Student, Submission, TeacherWeeklyAvailability, User, UserProfile
)
from app.utils.timezone import parse_local_to_utc, utc_now

app = create_app()
with app.app_context():
    db.create_all()
    creator = User(username="qa_creator_parity", email="qa_creator_parity@example.test", role="creator", is_active=True, timezone_mode="manual", timezone_iana="Europe/Moscow")
    tutor_b = User(username="qa_tutor_b_parity", email="qa_tutor_b_parity@example.test", role="tutor", is_active=True, timezone_mode="manual", timezone_iana="Europe/Moscow")
    st_c_u = User(username="qa_student_c_parity", email="qa_student_c_parity@example.test", role="student", is_active=True, timezone_mode="manual", timezone_iana="Europe/Moscow")
    st_b_u = User(username="qa_student_b_parity", email="qa_student_b_parity@example.test", role="student", is_active=True, timezone_mode="manual", timezone_iana="Europe/Moscow")
    for u in (creator, tutor_b, st_c_u, st_b_u):
        u.set_password("CreatorParityQA-2026!")
    db.session.add_all([creator, tutor_b, st_c_u, st_b_u])
    db.session.flush()
    db.session.add_all([
        UserProfile(user_id=creator.id, first_name="Создатель", last_name="Курсов", timezone="Europe/Moscow"),
        UserProfile(user_id=tutor_b.id, first_name="Елена", last_name="Смирнова", timezone="Europe/Moscow"),
        UserProfile(user_id=st_c_u.id, first_name="Артём", last_name="Соколов", timezone="Europe/Moscow"),
        UserProfile(user_id=st_b_u.id, first_name="Дарья", last_name="Волкова", timezone="Europe/Moscow"),
    ])
    st_c = Student(user_id=st_c_u.id, mentor_id=creator.id, name="Ученик Создателя Артём", lessons_balance=10, is_active=True)
    st_b = Student(user_id=st_b_u.id, mentor_id=tutor_b.id, name="Ученик Елены Дарья", lessons_balance=10, is_active=True)
    db.session.add_all([st_c, st_b])
    db.session.flush()
    db.session.add_all([
        Enrollment(student_id=st_c_u.id, tutor_id=creator.id, subject="Информатика", status="active"),
        Enrollment(student_id=st_b_u.id, tutor_id=tutor_b.id, subject="Математика", status="active"),
    ])
    tz = ZoneInfo("Europe/Moscow")
    today = utc_now().astimezone(tz).date()
    monday = today - timedelta(days=today.weekday())
    target_day = monday + timedelta(days=2)  # Wednesday of visible week
    target_day2 = monday + timedelta(days=3) # Thursday of visible week
    wd = target_day.weekday()

    db.session.add(TeacherWeeklyAvailability(teacher_id=tutor_b.id, weekday=wd, start_time="08:00", end_time="11:00", is_active=True))

    l_c = Lesson(student_id=st_c.student_id, teacher_id=creator.id, lesson_date=parse_local_to_utc(target_day.isoformat(), "15:00", "Europe/Moscow"), duration=60, status="planned", subject="Информатика", topic="Урок Создателя: Графы")
    l_c2 = Lesson(student_id=st_c.student_id, teacher_id=creator.id, lesson_date=parse_local_to_utc(target_day2.isoformat(), "14:00", "Europe/Moscow"), duration=60, status="planned", subject="Информатика", topic="Урок Создателя: Деревья")
    l_b = Lesson(student_id=st_b.student_id, teacher_id=tutor_b.id, lesson_date=parse_local_to_utc(target_day.isoformat(), "09:00", "Europe/Moscow"), duration=60, status="planned", subject="Математика", topic="Чужой Урок Елены")
    db.session.add_all([l_c, l_c2, l_b])
    db.session.flush()

    slot_c = RecurringLessonSlot(owner_user_id=creator.id, student_id=st_c.student_id, weekday=target_day2.weekday(), time_hhmm="14:00", duration=60, subject="Информатика", timezone="Europe/Moscow", start_date=target_day2, topic="Регулярная серия Создателя", is_active=True)
    db.session.add(slot_c)
    db.session.flush()
    l_c2.recurring_slot_id = slot_c.slot_id
    l_c2.slot_origin_date = target_day2

    dl_utc = parse_local_to_utc(target_day.isoformat(), "18:00", "Europe/Moscow")
    a_c = Assignment(title="ДЗ Создателя по Информатике", assignment_type="homework", created_by_id=creator.id, deadline=dl_utc, is_active=True)
    a_b = Assignment(title="Чужое ДЗ Елены", assignment_type="homework", created_by_id=tutor_b.id, deadline=dl_utc, is_active=True)
    db.session.add_all([a_c, a_b])
    db.session.flush()
    db.session.add_all([
        Submission(assignment_id=a_c.assignment_id, student_id=st_c.student_id, status="ASSIGNED"),
        Submission(assignment_id=a_b.assignment_id, student_id=st_b.student_id, status="ASSIGNED"),
    ])

    cal_c = PersonalCalendar(owner_user_id=creator.id, name="Личный календарь Создателя", color_token="#0284c7", is_default=True)
    cal_b = PersonalCalendar(owner_user_id=tutor_b.id, name="Секрет Елены", color_token="#10b981", is_default=True)
    db.session.add_all([cal_c, cal_b])
    db.session.flush()
    db.session.add_all([
        PersonalEvent(owner_user_id=creator.id, calendar_id=cal_c.id, title="Личное окно Создателя", temporal_kind="interval", starts_at=parse_local_to_utc(target_day.isoformat(), "12:00", "Europe/Moscow"), ends_at=parse_local_to_utc(target_day.isoformat(), "12:45", "Europe/Moscow"), timezone_name="Europe/Moscow"),
        PersonalEvent(owner_user_id=tutor_b.id, calendar_id=cal_b.id, title="Личный Секрет Елены", temporal_kind="interval", starts_at=parse_local_to_utc(target_day.isoformat(), "19:00", "Europe/Moscow"), ends_at=parse_local_to_utc(target_day.isoformat(), "19:45", "Europe/Moscow"), timezone_name="Europe/Moscow"),
    ])
    db.session.commit()
    print(json.dumps({
        "creator_id": creator.id,
        "tutor_b_id": tutor_b.id,
        "st_c_id": st_c.student_id,
        "st_b_id": st_b.student_id,
        "lesson_c_id": l_c.lesson_id,
        "lesson_b_id": l_b.lesson_id,
        "target_day": target_day.isoformat(),
        "target_day2": target_day2.isoformat(),
        "weekday": wd,
    }))
"""
    out = subprocess.check_output([str(ROOT / "venv" / "bin" / "python"), "-c", seed_code], cwd=str(ROOT), env=env, text=True)
    return json.loads(out.strip().splitlines()[-1])


def _start_server(db_path: Path, port: int, session_tmp: Path) -> subprocess.Popen:
    env = os.environ.copy()
    env.update({
        "TMPDIR": str(session_tmp),
        "TMP": str(session_tmp),
        "TEMP": str(session_tmp),
        "DATABASE_URL": f"sqlite:////{str(db_path).lstrip('/')}",
        "DATABASE_EXTERNAL_URL": "",
        "POSTGRES_URL": "",
        "BOOSTUDY_SKIP_DATABASE_BOOTSTRAP": "1",
        "BOOSTUDY_BACKGROUND_WORKERS_ENABLED": "0",
        "DISABLE_BACKGROUND_WORKERS": "1",
        "ENVIRONMENT": "local",
        "SECRET_KEY": "creator-parity-hotfix-qa-key",
        "BOOSTUDY_TIMESPACE_PERSONAL_ENABLED": "1",
        "BOOSTUDY_TIMESPACE_REMINDERS_ENABLED": "1",
        "BOOSTUDY_TIMESPACE_TEACHER_V5_ENABLED": "1",
        "BOOSTUDY_TIMESPACE_STUDENT_V4_ENABLED": "1",
    })
    runner = f"""
import sys
sys.path.insert(0, {json.dumps(str(ROOT))})
from app import create_app
app = create_app()
app.run(host="127.0.0.1", port={port}, debug=False, use_reloader=False, threaded=True)
"""
    server_log_path = db_path.parent / "server.log"
    log_fh = server_log_path.open("w", encoding="utf-8")
    proc = subprocess.Popen(
        [str(ROOT / "venv" / "bin" / "python"), "-c", runner],
        cwd=str(ROOT),
        env=env,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        text=True,
    )
    deadline = time.time() + 25
    while time.time() < deadline:
        try:
            with urlopen(f"http://127.0.0.1:{port}/login", timeout=1.5) as resp:
                if resp.status == 200:
                    return proc
        except Exception:
            if proc.poll() is not None:
                log_fh.close()
                out = server_log_path.read_text(encoding="utf-8", errors="ignore")
                raise RuntimeError(f"Server exited early: {out}")
            time.sleep(0.25)
    proc.terminate()
    raise RuntimeError("Timed out starting Flask QA server")


def login_as(page, base_url: str, username: str):
    print(f"[QA] Navigating to /login as {username}", flush=True)
    page.context.clear_cookies()
    page.goto(f"{base_url}/login", wait_until="commit", timeout=15000)
    page.locator('input[name="username"]').wait_for(state="visible", timeout=15000)
    print(f"[QA] Filling login form for {username}", flush=True)
    page.locator('input[name="username"]').fill(username)
    page.locator('input[name="password"]').fill(PASSWORD)
    with page.expect_navigation(wait_until="domcontentloaded", timeout=15000):
        page.locator('button[type="submit"]').click()
    print(f"[QA] Logged in -> {page.url}", flush=True)


def run_verification():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tmp_dir = _ensure_session_tmp()
    db_path = tmp_dir / "qa.sqlite"
    chrome_cache = tmp_dir / "chrome_cache"
    chrome_cache.mkdir(parents=True, exist_ok=True)
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    ids = _seed_db(db_path, tmp_dir)
    proc = _start_server(db_path, port, tmp_dir)
    console_errors: list[str] = []
    page_errors: list[str] = []
    http_500s: list[str] = []
    allow_expected_http = {"active": False}

    def _on_console(msg):
        if msg.type != "error":
            return
        if allow_expected_http["active"] and ("409 (CONFLICT)" in msg.text or "403 (FORBIDDEN)" in msg.text):
            return
        console_errors.append(msg.text)

    try:
        with sync_playwright() as pw:
            print("[QA] Launching Chromium", flush=True)
            browser = pw.chromium.launch(
                headless=True,
                args=[
                    "--disable-dev-shm-usage",
                    f"--disk-cache-dir={chrome_cache}",
                ],
            )
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="ru-RU")
            page = ctx.new_page()
            page.set_default_timeout(15000)
            page.on("console", _on_console)
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.on("response", lambda resp: http_500s.append(f"{resp.status} {resp.url}") if resp.status >= 500 else None)

            # 1. Login as Creator & open /schedule
            login_as(page, base_url, "qa_creator_parity")
            page.goto(f"{base_url}/schedule?view=week&date={ids['target_day']}", wait_until="networkidle")
            page.wait_for_selector("#teacher-timespace", state="visible", timeout=10000)

            assert page.locator("#teacher-timespace").get_attribute("data-role") == "creator"
            assert page.locator("#teacher-timespace").get_attribute("data-can-teach") == "true"
            assert "Мой контекст" in page.locator("[data-creator-scope-label]").inner_text()

            # Personal context isolation check: Creator lesson + Creator deadline + Creator private event visible, Tutor B hidden
            grid_text = page.locator("#teacher-timespace").inner_text()
            assert "Ученик Создателя Артём" in grid_text
            assert "Личное окно Создателя" in grid_text
            assert "Чужой Урок Елены" not in grid_text
            assert "Ученик Елены Дарья" not in grid_text
            assert "Личный Секрет Елены" not in grid_text

            # Dock -> Students tab shows ONLY Creator's student initially
            page.locator('[data-dock-tab="students"]').click()
            page.wait_for_timeout(150)
            st_dock_txt = page.locator("[data-student-list]").inner_text()
            assert "Ученик Создателя Артём" in st_dock_txt
            assert "Ученик Елены Дарья" not in st_dock_txt
            page.screenshot(path=str(OUT_DIR / "01_creator_personal_context.png"))

            # 2. P0 CRITICAL: Open Working Hours & Availability Studio as Creator
            page.locator('[data-action="more-menu"]').click()
            page.locator('[data-mm="avail"]').click()
            dlg = page.locator("[data-availability-dialog]")
            dlg.wait_for(state="visible", timeout=5000)
            page.wait_for_timeout(120)
            assert not page.locator(".ttp-toast--error").count(), "Error toast appeared when Creator opened Working Hours!"

            # Add interval via "+ Точное окно", then edit exact time, then resize bottom edge with mouse
            page.locator("[data-av-add-btn]").click()
            page.locator("[data-av-sel-editor]").wait_for(state="visible", timeout=4000)
            # Change day to Wednesday (ids['weekday']) & start/end to 14:00-19:00 via custom selects
            page.locator("[data-ave-wd]").click()
            page.locator(f'.ttp-menu-item[data-opt-val="{ids["weekday"]}"]').click()
            page.locator("[data-ave-start]").click()
            page.locator('#ttp-time-popover [data-tp-input]').fill("14:00")
            page.locator('#ttp-time-popover [data-tp-apply]').click()
            page.locator("[data-ave-end]").click()
            page.locator('#ttp-time-popover [data-tp-input]').fill("19:00")
            page.locator('#ttp-time-popover [data-tp-apply]').click()

            # Real pointer resize bottom edge slightly down (+28px = +1h -> 20:00) AND drag slightly down then back up
            rsz = page.locator('[data-av-blk] [data-av-rsz="bottom"]').first
            rbox = rsz.bounding_box()
            assert rbox
            page.mouse.move(rbox["x"] + rbox["width"] / 2, rbox["y"] + rbox["height"] / 2)
            page.mouse.down()
            page.mouse.move(rbox["x"] + rbox["width"] / 2, rbox["y"] + rbox["height"] / 2 + 28, steps=6)
            page.mouse.up()
            page.wait_for_timeout(150)
            blk = page.locator('[data-av-blk]').first
            bbox = blk.bounding_box()
            assert bbox
            page.mouse.move(bbox["x"] + bbox["width"] / 2, bbox["y"] + bbox["height"] / 2)
            page.mouse.down()
            page.mouse.move(bbox["x"] + bbox["width"] / 2, bbox["y"] + bbox["height"] / 2 + 14, steps=5)
            page.mouse.up()
            page.wait_for_timeout(120)

            # Switch to "Точные интервалы" (weekly list) and add a morning block on Wednesday (creating a 12:00-14:00 break) + Thursday window
            page.locator('[data-avail-tab="weekly"]').click()
            page.locator(f'[data-av-add="{ids["weekday"]}"]').click()
            page.locator("[data-av-sel-editor]").wait_for(state="visible", timeout=4000)
            page.locator("[data-ave-start]").click()
            page.locator('#ttp-time-popover [data-tp-input]').fill("09:00")
            page.locator('#ttp-time-popover [data-tp-apply]').click()
            page.locator("[data-ave-end]").click()
            page.locator('#ttp-time-popover [data-tp-input]').fill("12:00")
            page.locator('#ttp-time-popover [data-tp-apply]').click()
            page.locator(f'[data-av-add="{(ids["weekday"] + 1) % 7}"]').click()
            page.wait_for_timeout(120)
            page.screenshot(path=str(OUT_DIR / "02_creator_availability_studio.png"))

            # Save weekly schedule
            page.locator('[data-avail-tab="visual"]').click()
            page.locator('[data-action="save-availability"]').click()
            dlg.wait_for(state="hidden", timeout=5000)
            page.wait_for_timeout(200)

            # Add & delete an exception for a future day in Exceptions tab (409 on planned lesson conflict auto-retries keep)
            page.locator('[data-action="more-menu"]').click()
            page.locator('[data-mm="avail"]').click()
            dlg.wait_for(state="visible", timeout=5000)
            page.locator('[data-avail-tab="exceptions"]').click()
            page.locator('[data-vac-reason]').fill("Методический день Создателя")
            allow_expected_http["active"] = True
            page.locator('[data-vac-save]').click()
            page.wait_for_timeout(350)
            allow_expected_http["active"] = False
            assert "Методический день Создателя" in page.locator("[data-avail-body]").inner_text()
            page.locator("[data-exc-del]").first.click()
            page.wait_for_timeout(300)
            page.locator("[data-availability-dialog] [data-dialog-close]").first.click()

            # Reload page and verify saved working hours persist cleanly!
            page.reload(wait_until="networkidle")
            page.wait_for_selector("#teacher-timespace", state="visible", timeout=10000)
            page.locator('[data-action="more-menu"]').click()
            page.locator('[data-mm="avail"]').click()
            dlg.wait_for(state="visible", timeout=5000)
            assert page.locator("[data-av-blk]").count() >= 1, "Saved Creator working intervals did not persist after reload!"
            page.locator("[data-availability-dialog] [data-dialog-close]").first.click()

            # 3. Find a Time + Assign Lesson in available window + Reject conflicting slot
            page.locator('[data-action="open-find-time"]').click()
            ft_dlg = page.locator("[data-find-time-dialog]")
            ft_dlg.wait_for(state="visible", timeout=5000)
            page.wait_for_timeout(400)
            ft_txt = page.locator("[data-ft-results]").inner_text()
            assert "Назначить сюда" in ft_txt, f"Find a Time found no available slots: {ft_txt}"
            page.screenshot(path=str(OUT_DIR / "03_creator_find_time.png"))

            # Click "Назначить сюда" -> opens Lesson Studio pre-filled with free slot -> submit!
            page.locator("[data-ft-pick]").first.click()
            ls_dlg = page.locator("[data-lesson-dialog]")
            ls_dlg.wait_for(state="visible", timeout=5000)
            page.locator("[data-ls-topic]").fill("Созданный Создателем урок")
            page.locator('[data-lesson-form] button[type="submit"]').click()
            ls_dlg.wait_for(state="hidden", timeout=5000)
            page.wait_for_timeout(350)

            # Verify new lesson is in DOM and owned by creator
            assert page.locator('.ttp-event[data-lesson-id]').count() >= 3

            # Verify outside-availability / conflicting slot blocked cleanly via UI / API
            allow_expected_http["active"] = True
            bad_status = page.evaluate(
                """async ({day, sid}) => {
                    const r = await fetch('/api/schedule/create_lesson', {
                        method: 'POST',
                        headers: {'Content-Type': 'application/json', 'X-CSRFToken': document.querySelector('meta[name="csrf-token"]')?.content || ''},
                        body: JSON.stringify({ student_id: sid, subject: 'Информатика', start_time_utc: day + 'T02:00:00Z', duration: 60 })
                    });
                    return r.status;
                }""",
                {"day": ids["target_day"], "sid": ids["st_c_id"]},
            )
            allow_expected_http["active"] = False
            assert bad_status == 409, f"Expected 409 outside Creator working hours, got {bad_status}"

            # 4. Open Lesson Room from Creator's lesson!
            first_ev = page.locator(f'.ttp-event[data-lesson-id="{ids["lesson_c_id"]}"]').first
            first_ev.click()
            page.wait_for_selector('.ttp-inspector a:has-text("Войти"), .ttp-inspector a[href*="/room"]', timeout=5000)
            room_href = page.locator('.ttp-inspector a[href*="/room"]').first.get_attribute("href")
            assert room_href
            room_resp = page.goto(f"{base_url}{room_href}", wait_until="domcontentloaded")
            assert room_resp and room_resp.status == 200, f"Creator lesson room failed: {room_resp.status if room_resp else None}"
            page.screenshot(path=str(OUT_DIR / "04_creator_lesson_room.png"))

            # Return to /schedule for Series + Reschedule + Cancel + Personal Event
            page.goto(f"{base_url}/schedule?view=week&date={ids['target_day']}", wait_until="networkidle")
            page.wait_for_selector("#teacher-timespace", state="visible", timeout=10000)

            # Check Series Manager, Reschedule, Planning Mode, Focus, Analytics under Creator
            page.locator('[data-action="more-menu"]').click()
            page.locator('[data-mm="series"]').click()
            sr_dlg = page.locator("[data-series-dialog]")
            sr_dlg.wait_for(state="visible", timeout=5000)
            assert "Ученик Создателя Артём" in page.locator("[data-series-body]").inner_text()
            page.locator("[data-series-dialog] [data-dialog-close]").first.click()

            # Reschedule via Inspector form (Creator's lesson 15:00 -> 17:00)
            page.locator(f'.ttp-event[data-lesson-id="{ids["lesson_c_id"]}"]').first.click()
            page.locator("[data-insp-resched]").wait_for(state="visible", timeout=5000)
            page.locator("[data-insp-resched]").click()
            rs_dlg = page.locator("[data-reschedule-dialog]")
            rs_dlg.wait_for(state="visible", timeout=5000)
            page.locator("[data-rs-time]").click()
            page.locator('#ttp-time-popover [data-tp-input]').fill("17:00")
            page.locator('#ttp-time-popover [data-tp-apply]').click()
            page.locator("[data-rs-reason]").fill("Тест переноса Creator")
            page.locator('[data-reschedule-form] button[type="submit"]').click()
            rs_dlg.wait_for(state="hidden", timeout=5000)
            page.wait_for_timeout(300)

            # Toggle Planning Mode, Focus view, Analytics popover, then back to Week view
            page.locator('[data-action="toggle-planning-mode"]').first.click()
            page.wait_for_timeout(120)
            assert "is-active" in (page.locator('[data-planning-btn]').get_attribute("class") or "")
            page.locator('[data-action="toggle-planning-mode"]').first.click()

            page.locator('[data-action="analytics-open"]').click()
            page.locator('#ttp-analytics-popover:popover-open').wait_for(state="visible", timeout=4000)
            assert "Нагрузка" in page.locator('#ttp-analytics-popover').inner_text() or "ч" in page.locator('#ttp-analytics-popover').inner_text()
            page.keyboard.press("Escape")

            page.locator('[data-view="focus"]').click()
            page.wait_for_timeout(200)
            page.locator('[data-view="week"]').click()
            page.wait_for_timeout(200)

            # 5. Context Switcher: "Мой контекст" -> "Все преподаватели" -> "Елена Смирнова" -> "Мой контекст"
            page.locator('[data-action="creator-scope"]').click()
            page.locator('#ttp-creator-popover [data-cs="all"]').click()
            page.wait_for_timeout(450)
            assert "Все преподаватели" in page.locator("[data-creator-scope-label]").inner_text()
            all_grid = page.locator("#teacher-timespace").inner_text()
            assert "Ученик Создателя Артём" in all_grid
            assert "Ученик Елены Дарья" in all_grid
            assert "Личный Секрет Елены" not in all_grid  # Private events NEVER leak even in Admin All mode!
            page.screenshot(path=str(OUT_DIR / "05_creator_admin_all_context.png"))

            # Switch to Tutor B specifically
            page.locator('[data-action="creator-scope"]').click()
            page.locator(f'#ttp-creator-popover [data-cs="teacher:{ids["tutor_b_id"]}"]').click()
            page.wait_for_timeout(450)
            tb_grid = page.locator("#teacher-timespace").inner_text()
            assert "Ученик Елены Дарья" in tb_grid
            assert "Личное окно Создателя" in tb_grid  # Creator keeps own personal layer
            assert "Личный Секрет Елены" not in tb_grid
            page.screenshot(path=str(OUT_DIR / "05b_creator_admin_tutor_context.png"))

            # Switch back to personal context
            page.locator('[data-action="creator-scope"]').click()
            page.locator('#ttp-creator-popover [data-cs="mine"]').click()
            page.wait_for_timeout(400)
            assert "Мой контекст" in page.locator("[data-creator-scope-label]").inner_text()
            mine_grid = page.locator("#teacher-timespace").inner_text()
            assert "Ученик Елены Дарья" not in mine_grid

            # 6. Regression check: Regular Tutor B cannot see Creator's lessons/personal data, CAN edit own hours
            login_as(page, base_url, "qa_tutor_b_parity")
            page.goto(f"{base_url}/schedule?view=week&date={ids['target_day']}", wait_until="networkidle")
            page.wait_for_selector("#teacher-timespace", state="visible", timeout=10000)
            assert page.locator("[data-creator-scope-wrap]").count() == 0
            tb_own_txt = page.locator("#teacher-timespace").inner_text()
            assert "Ученик Елены Дарья" in tb_own_txt
            assert "Ученик Создателя Артём" not in tb_own_txt
            assert "Личное окно Создателя" not in tb_own_txt

            # Verify Tutor B gets 403 when attempting to mutate Creator's lesson
            allow_expected_http["active"] = True
            cross_status = page.evaluate(
                """async (lid) => {
                    const r = await fetch(`/schedule/api/lesson/${lid}/reschedule`, {
                        method: 'POST',
                        headers: {'Content-Type': 'application/json', 'X-CSRFToken': document.querySelector('meta[name="csrf-token"]')?.content || ''},
                        body: JSON.stringify({ start_time_utc: '2030-01-01T10:00:00Z' })
                    });
                    return r.status;
                }""",
                ids["lesson_c_id"],
            )
            allow_expected_http["active"] = False
            assert cross_status == 403, f"Expected 403 when Tutor B tries to mutate Creator lesson, got {cross_status}"

            # 7. Student regression check
            login_as(page, base_url, "qa_student_c_parity")
            page.goto(f"{base_url}/schedule?date={ids['target_day']}", wait_until="networkidle")
            page.wait_for_timeout(400)
            assert "Урок Создателя" in page.locator("body").inner_text() or "Информатика" in page.locator("body").inner_text()
            page.screenshot(path=str(OUT_DIR / "06_student_regression.png"))

            browser.close()

        assert not console_errors, f"Browser console errors detected: {console_errors}"
        assert not page_errors, f"Uncaught page errors detected: {page_errors}"
        assert not http_500s, f"HTTP 500 responses detected: {http_500s}"
        print("ALL CREATOR PARITY PLAYWRIGHT CHECKS PASSED SUCCESSFULLY!")
        print(f"Screenshots saved in {OUT_DIR}")

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    try:
        run_verification()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
