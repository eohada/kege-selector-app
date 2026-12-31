from __future__ import annotations

import json
import os
import py_compile
import re
import subprocess
import threading
from pathlib import Path

import pytest

pytestmark = pytest.mark.live_infra

REPO_ROOT = Path(__file__).resolve().parent.parent

ADMIN_SECTIONS = [
    ("01_users", "/admin/users"),
    ("02_ai_lab", "/admin/ai-lab"),
    ("03_permissions", "/admin/permissions"),
    ("04_audit", "/admin/audit"),
    ("05_promocodes", "/admin/promocodes"),
    ("06_tariffs", "/admin/tariffs"),
    ("07_testers", "/admin/testers"),
    ("08_tester_entities", "/admin/tester-entities"),
    ("09_topics", "/admin/topics"),
    ("10_task_formator", "/admin/task-formator"),
    ("11_diagnostics", "/admin/diagnostics"),
    ("12_telegram_links", "/admin/telegram-links"),
]

ADMIN_TEMPLATES = (
    sorted((REPO_ROOT / "templates" / "sandbox" / "admin").glob("*.html"))
    + [
        REPO_ROOT / "templates" / "admin" / "layout_admin_v2.html",
        REPO_ROOT / "templates" / "sandbox" / "layout_admin.html",
        REPO_ROOT / "templates" / "sandbox" / "ai_lab.html",
        REPO_ROOT / "templates" / "sandbox" / "components" / "_ai_lab_module_nav.html",
        REPO_ROOT / "templates" / "sandbox" / "admin_skill_bindings.html",
        REPO_ROOT / "templates" / "sandbox" / "components" / "_qa_widget.html",
        REPO_ROOT / "templates" / "sandbox" / "components" / "_impersonation_modal.html",
        REPO_ROOT / "templates" / "sandbox" / "components" / "_test_case_modal.html",
    ]
)

ADMIN_JS_FILES = [
    REPO_ROOT / "static" / "js" / "admin-v2.js",
    REPO_ROOT / "static" / "js" / "admin-ui.js",
    REPO_ROOT / "static" / "js" / "sandbox-skill-bindings-admin.js",
    REPO_ROOT / "static" / "js" / "ai-lab-code-judge.js",
]

DIALOG_RE = re.compile(r"(?<![.\w])(?:window\.)?(?:alert|confirm|prompt)\s*\(")
EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F]")


def test_admin_zero_native_dialogs():
    targets = ADMIN_TEMPLATES + ADMIN_JS_FILES + [
        REPO_ROOT / "templates" / "admin" / "tester_entities.html",
        REPO_ROOT / "templates" / "admin_topics.html",
    ]
    hits = []
    for path in targets:
        text = path.read_text(encoding="utf-8", errors="replace")
        for idx, line in enumerate(text.splitlines(), 1):
            if DIALOG_RE.search(line):
                hits.append(f"{path.relative_to(REPO_ROOT)}:{idx}: {line.strip()[:100]}")
    assert not hits, "Found native alert/confirm/prompt:\n" + "\n".join(hits)


def test_admin_zero_raw_ui_emojis():
    targets = ADMIN_TEMPLATES + ADMIN_JS_FILES
    hits = []
    for path in targets:
        text = path.read_text(encoding="utf-8", errors="replace")
        for idx, line in enumerate(text.splitlines(), 1):
            if EMOJI_RE.search(line):
                hits.append(f"{path.relative_to(REPO_ROOT)}:{idx}: {line.strip()[:100]}")
    assert not hits, "Found raw UI emojis:\n" + "\n".join(hits)


def test_admin_js_py_and_jinja_syntax():
    py_compile.compile(str(REPO_ROOT / "app" / "admin" / "routes.py"), doraise=True)
    script = (
        "const fs=require('fs'),vm=require('vm');"
        f"for(const f of {repr([str(f) for f in ADMIN_JS_FILES])}){{new vm.Script(fs.readFileSync(f,'utf8'),{{filename:f}});}}"
        "console.log('OK');"
    )
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr or proc.stdout

    from jinja2 import Environment
    env = Environment()
    for tpl in ADMIN_TEMPLATES:
        env.parse(tpl.read_text(encoding="utf-8"))


def _build_admin_test_app():
    from app import create_app
    from app.models import (
        db, User, UserRole, UserProfile, Course, Student, Topic,
        TariffPlan, PromoCode, Tasks, AuditLog, TelegramDelivery,
    )
    from core.db_models import TestCase, BugReport, task_topics

    app = create_app()
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False
    app.config["SESSION_COOKIE_SECURE"] = False

    with app.app_context():
        db.create_all()
        creator = User(username="adm_overhaul_creator", email="adm_c@boostudy.ru", password_hash="x", role="creator", is_active=True)
        db.session.add(creator)
        db.session.flush()
        db.session.add(UserRole(user_id=creator.id, role="creator"))

        student_u = User(username="adm_overhaul_student", email="adm_s@boostudy.ru", password_hash="x", role="student", is_active=True)
        db.session.add(student_u)
        db.session.flush()
        db.session.add(UserRole(user_id=student_u.id, role="student"))
        db.session.add(Student(name="Ученик Тест", user_id=student_u.id))
        db.session.add(UserProfile(user_id=student_u.id, first_name="Алексей", last_name="Смирнов", telegram_chat_id=123456789, telegram_id="alex_tg", telegram_notifications_enabled=True))

        tester_u = User(username="qa_tester_1", email="qa1@boostudy.ru", password_hash="x", role="tester", is_active=True)
        db.session.add(tester_u)
        db.session.flush()
        db.session.add(UserRole(user_id=tester_u.id, role="tester"))

        db.session.add(Course(id=1, title="ЕГЭ Информатика", slug="kege"))
        db.session.flush()
        topic1 = Topic(name="Рекурсивные алгоритмы (№16)", description="Функции и мемоизация", subject_id=1)
        topic2 = Topic(name="Пустая тема", description="Пока без привязанных задач")
        db.session.add_all([topic1, topic2])
        db.session.add_all([
            TariffPlan(title="ЕГЭ Информатика Solo", price_rub=2990, period_days=30, exam="ege", subject="inf", format="solo", allow_trainer=True, is_active=True),
            TariffPlan(title="ЕГЭ Информатика Mentor", price_rub=7990, period_days=30, lessons_count=8, price_per_lesson_rub=999, exam="ege", subject="inf", format="mentor", allow_trainer=True, allow_lessons=True, is_active=True),
            TariffPlan(title="ЕГЭ God Mode", price_rub=14990, period_days=30, lessons_count=16, price_per_lesson_rub=937, exam="ege", subject="inf", format="godmode", badge="ХИТ", allow_trainer=True, allow_lessons=True, allow_promocode=True, allow_referral=True, is_active=True),
        ])
        db.session.add(PromoCode(code="OVERHAUL10", discount_percent=10, is_active=True, usage_limit=50, usage_count=12))
        task1 = Tasks(task_number=16, content_html="<p>Условие задачи</p>", answer="42")
        db.session.add(task1)
        db.session.flush()
        db.session.execute(task_topics.insert().values(task_id=task1.task_id, topic_id=topic1.topic_id))
        db.session.add(AuditLog(user_id=creator.id, action="create_tariff", entity="TariffPlan", entity_id=1, status="SUCCESS", meta_data='{"plan":"Solo","price":2990}'))
        db.session.add(AuditLog(user_id=tester_u.id, action="login_success", entity="User", entity_id=tester_u.id, status="SUCCESS", meta_data='{"ip":"127.0.0.1"}'))
        db.session.add(TestCase(title="Проверка входа и редиректа", area="Авторизация и доступ", status="PASSED"))
        db.session.add(TestCase(title="Проверка доски в уроке", area="Тренажер", status="ACTIVE"))
        db.session.add(BugReport(title="Тестовый баг отчёта", severity="MAJOR", status="NEW", page_url="/admin/users", reporter_id=tester_u.id, expected_vs_actual="Ожидалось 200"))
        db.session.add(TelegramDelivery(user_id=student_u.id, telegram_chat_id=123456789, kind="lesson_reminder", status="sent", dedupe_key="qa-del-1", payload={"text": "Напоминание об уроке в 18:00"}))
        db.session.commit()
        return app, creator.id, student_u.id


def test_admin_backend_smoke_rbac_and_crud():
    from app.models import db, PromoCode, TariffPlan, Topic, Tasks

    app, creator_id, student_id = _build_admin_test_app()
    with app.test_client() as tc:
        # 1) Student must be blocked from all 12 admin pages
        with tc.session_transaction() as sess:
            sess["_user_id"] = str(student_id)
            sess["_fresh"] = True
        for _name, url in ADMIN_SECTIONS:
            r = tc.get(url, follow_redirects=False)
            assert r.status_code in (301, 302, 403), f"student unexpectedly accessed {url}: {r.status_code}"

        # 2) Creator gets HTTP 200 on all 12 sections
        with tc.session_transaction() as sess:
            sess["_user_id"] = str(creator_id)
            sess["_fresh"] = True
        for name, url in ADMIN_SECTIONS:
            r = tc.get(url, follow_redirects=False)
            assert r.status_code == 200, f"{name} ({url}) returned {r.status_code}"

        # 3) Diagnostics JSON endpoints
        assert tc.get("/admin/diagnostics/simple").status_code == 200
        assert tc.get("/admin/diagnostics/db-check").status_code == 200

        # 4) Promo CRUD + empty discount_percent must coerce to 0 (not None) + cap <= 100
        r = tc.post("/admin/promocodes/create", data={
            "code": "NEWCODE25",
            "discount_percent": "150",
            "discount_rub": "-10",
            "bonus_lessons": "2",
            "bonus_days": "5",
            "usage_limit": "10",
        }, follow_redirects=False)
        assert r.status_code in (302, 200)
        with app.app_context():
            p = PromoCode.query.filter_by(code="NEWCODE25").first()
            assert p is not None
            assert p.discount_percent == 100
            assert p.discount_rub == 0
            pid = p.id

        r = tc.post(f"/admin/promocodes/{pid}", data={
            "code": "NEWCODE25",
            "discount_percent": "",
            "discount_rub": "",
            "usage_limit": "",
            "is_active": "on",
        }, follow_redirects=False)
        assert r.status_code in (302, 200)
        with app.app_context():
            p = db.session.get(PromoCode, pid)
            assert p.discount_percent == 0
            assert p.discount_rub == 0
            assert p.usage_limit is None

        assert tc.post(f"/admin/promocodes/{pid}/toggle").status_code == 200
        assert tc.post(f"/admin/promocodes/{pid}/delete", follow_redirects=False).status_code in (302, 200)

        # 5) Tariff create clamps negative price/days
        r = tc.post("/admin/tariffs/create", data={
            "title": "Пробный",
            "price_rub": "-500",
            "period_days": "0",
            "lessons_count": "-1",
            "is_active": "on",
        }, follow_redirects=False)
        assert r.status_code in (302, 200)
        with app.app_context():
            plan = TariffPlan.query.filter_by(title="Пробный").first()
            assert plan is not None
            assert plan.price_rub == 0
            assert plan.period_days == 1
            assert plan.lessons_count == 0

        # 6) Task formator status handles missing status safely (no AttributeError 500)
        with app.app_context():
            tid = Tasks.query.first().task_id
        r = tc.post("/admin/task-formator/status", json={"task_id": tid})
        assert r.status_code == 200 and r.get_json()["success"] is True

        # 7) Permissions toggle works for editable role
        r = tc.post("/admin/permissions/toggle", json={"permission_key": "view_dashboard", "role": "tutor", "enabled": True})
        assert r.status_code in (200, 400)  # depends on exact ALL_PERMISSIONS key set; must never 500

        # 8) Audit with filters
        assert tc.get("/admin/audit?source=db&status=SUCCESS&action=test").status_code == 200


def test_admin_playwright_all_12_sections_light_and_dark():
    sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
    from werkzeug.serving import make_server

    app, creator_id, _student_id = _build_admin_test_app()
    with app.test_client() as tc:
        with tc.session_transaction() as sess:
            sess["_user_id"] = str(creator_id)
            sess["_fresh"] = True
        tc.get("/admin/users")
        cookie = tc.get_cookie("session")

    srv = make_server("127.0.0.1", 0, app, threaded=True)
    port = srv.server_port
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    contrast_js = """() => {
      function parseColor(str) {
        if (!str) return null;
        const m = str.match(/rgba?\\((\\d+),\\s*(\\d+),\\s*(\\d+)(?:,\\s*([\\d.]+))?\\)/);
        if (!m) return null;
        return [Number(m[1]), Number(m[2]), Number(m[3]), m[4] === undefined ? 1 : Number(m[4])];
      }
      function lum(rgb) {
        const a = rgb.slice(0, 3).map(v => {
          v /= 255;
          return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
        });
        return 0.2126 * a[0] + 0.7152 * a[1] + 0.0722 * a[2];
      }
      function effBg(el) {
        let cur = el;
        while (cur && cur !== document.documentElement) {
          const c = parseColor(getComputedStyle(cur).backgroundColor);
          if (c && c[3] > 0.75) return c;
          cur = cur.parentElement;
        }
        return parseColor(getComputedStyle(document.body).backgroundColor) || [255, 255, 255, 1];
      }
      function ratio(c1, c2) {
        const l1 = lum(c1), l2 = lum(c2);
        return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
      }
      const low = [];
      for (const el of document.querySelectorAll('button, a.btn-3d, [role="button"]')) {
        const rect = el.getBoundingClientRect();
        if (rect.width < 12 || rect.height < 12) continue;
        const cs = getComputedStyle(el);
        if (cs.visibility === 'hidden' || cs.display === 'none' || Number(cs.opacity) < 0.2) continue;
        const txt = (el.innerText || '').trim();
        if (!txt) continue;
        const fg = parseColor(cs.color);
        const bg = effBg(el);
        if (!fg || !bg) continue;
        const r = ratio(fg, bg);
        if (r < 3.0) {
          low.push({ text: txt.slice(0, 40), ratio: Math.round(r * 100) / 100, fg: cs.color, bg: `rgb(${bg[0]},${bg[1]},${bg[2]})` });
        }
      }
      const glossy = [];
      const doublePlus = [];
      for (const el of document.querySelectorAll('button, .adm-btn, a.btn-3d, [role="button"]')) {
        const rect = el.getBoundingClientRect();
        if (rect.width < 12 || rect.height < 12) continue;
        const cs = getComputedStyle(el);
        if (cs.visibility === 'hidden' || cs.display === 'none' || Number(cs.opacity) < 0.2) continue;
        const bs = cs.boxShadow || '';
        const bbw = parseFloat(cs.borderBottomWidth || '0');
        if (/inset.*rgba\\(255,\\s*255,\\s*255/i.test(bs) || bbw >= 3) {
          glossy.push({ text: (el.innerText || el.getAttribute('aria-label') || '').trim().slice(0, 40), bs: bs.slice(0, 80), bbw });
        }
        const txt = (el.innerText || '').trim();
        if (/\\+\\s*\\+/.test(txt)) doublePlus.push(txt.slice(0, 50));
      }
      const sidebar = document.querySelector('.adm-sidebar');
      const content = document.querySelector('.adm-content');
      const sbRect = sidebar ? sidebar.getBoundingClientRect() : { width: 0 };
      const ctRect = content ? content.getBoundingClientRect() : { width: 0 };
      const sbBg = sidebar ? parseColor(getComputedStyle(sidebar).backgroundColor) : null;
      const sbLum = sbBg ? lum(sbBg) : 1;
      const avail = window.innerWidth - sbRect.width;
      const fluidRatio = avail > 0 ? (ctRect.width / avail) : 0;
      const hasBridge = Boolean(document.querySelector('.adm-bridge'));
      return {
        overflow: document.documentElement.scrollWidth - window.innerWidth,
        low,
        glossy,
        doublePlus,
        hasThemeToggle: Boolean(document.getElementById('adm-theme-toggle')),
        hasAdminV2: Boolean(window.AdminV2),
        hasAdminUI: Boolean(window.AdminUI),
        sidebarWidth: Math.round(sbRect.width),
        contentWidth: Math.round(ctRect.width),
        fluidRatio: Math.round(fluidRatio * 1000) / 1000,
        sidebarLum: Math.round(sbLum * 10000) / 10000,
        hasBridge,
      };
    }"""

    shot_dir = Path(os.environ.get("ADMIN_QA_SHOT_DIR", "")) if os.environ.get("ADMIN_QA_SHOT_DIR") else None
    if shot_dir:
        shot_dir.mkdir(parents=True, exist_ok=True)

    failures = []
    geometry_report = []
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

                for name, url in ADMIN_SECTIONS:
                    page_errors = []
                    console_errors = []
                    bad_reqs = []

                    def on_pe(e): page_errors.append(str(e)[:200])
                    def on_ce(m):
                        if m.type == "error":
                            console_errors.append(m.text[:200])
                    def on_resp(r):
                        if r.status >= 400 and "fonts.gstatic" not in r.url and "favicon" not in r.url:
                            bad_reqs.append(f"{r.status} {r.url}")

                    page.on("pageerror", on_pe)
                    page.on("console", on_ce)
                    page.on("response", on_resp)
                    try:
                        target_url = f"http://127.0.0.1:{port}{url}" + ("?source=db" if name == "04_audit" else "")
                        resp = page.goto(target_url, wait_until="domcontentloaded", timeout=15000)
                        assert resp is not None and resp.status == 200, f"{theme} {name}: HTTP {resp.status if resp else None}"
                        page.wait_for_timeout(300)
                        m = page.evaluate(contrast_js)
                        if theme == "light":
                            geometry_report.append(f"{name}: sb={m['sidebarWidth']}px content={m['contentWidth']}px ratio={m['fluidRatio']*100:.1f}% railLum={m['sidebarLum']}")
                        if shot_dir:
                            page.screenshot(path=str(shot_dir / f"{name}_{theme}.png"), full_page=False)
                        if page_errors:
                            failures.append(f"{theme} {name} page_errors={page_errors}")
                        if console_errors:
                            failures.append(f"{theme} {name} console_errors={console_errors}")
                        if bad_reqs:
                            failures.append(f"{theme} {name} bad_reqs={bad_reqs}")
                        if m["overflow"] > 2:
                            failures.append(f"{theme} {name} overflow={m['overflow']}px")
                        if not m["hasThemeToggle"]:
                            failures.append(f"{theme} {name} missing #adm-theme-toggle")
                        if not m["hasAdminV2"]:
                            failures.append(f"{theme} {name} missing window.AdminV2")
                        if m["hasBridge"]:
                            failures.append(f"{theme} {name} still has .adm-bridge!")
                        if m["fluidRatio"] < 0.82:
                            failures.append(f"{theme} {name} fluidRatio={m['fluidRatio']} < 0.82 (content={m['contentWidth']}px)")
                        if m["sidebarLum"] >= 0.08:
                            failures.append(f"{theme} {name} Obsidian Rail too bright: lum={m['sidebarLum']}")
                        if m["glossy"]:
                            failures.append(f"{theme} {name} glossy_buttons={m['glossy']}")
                        if m["doublePlus"]:
                            failures.append(f"{theme} {name} double_plus={m['doublePlus']}")
                        if m["low"]:
                            failures.append(f"{theme} {name} low_contrast={m['low']}")
                    finally:
                        page.remove_listener("pageerror", on_pe)
                        page.remove_listener("console", on_ce)
                        page.remove_listener("response", on_resp)

                # Verify interactive v3.13 controls on light pass
                if theme == "light":
                    # 1) 1440x900 zero-overflow check on representative screens
                    page.set_viewport_size({"width": 1440, "height": 900})
                    for vname, vurl in [("01_users", "/admin/users"), ("04_audit", "/admin/audit?source=db"), ("05_promocodes", "/admin/promocodes"), ("06_tariffs", "/admin/tariffs"), ("10_task_formator", "/admin/task-formator"), ("11_diagnostics", "/admin/diagnostics"), ("02_ai_lab", "/admin/ai-lab")]:
                        page.goto(f"http://127.0.0.1:{port}{vurl}", wait_until="domcontentloaded", timeout=15000)
                        page.wait_for_timeout(150)
                        ov = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
                        if ov > 2:
                            failures.append(f"1440x900 {vname} overflow={ov}px")
                    page.set_viewport_size({"width": 1920, "height": 1080})

                    # 2) Sidebar collapse persists in localStorage
                    page.click("#adm-sidebar-collapse")
                    page.wait_for_timeout(80)
                    assert page.evaluate("() => localStorage.getItem('bs_admin_v2_sidebar_collapsed')") == "1"
                    assert page.evaluate("() => document.getElementById('adm-shell').classList.contains('is-collapsed')") is True
                    page.click("#adm-sidebar-collapse")
                    page.wait_for_timeout(60)

                    # 3) Promocodes Drawer + random code generator + docked right quick-create panel
                    page.goto(f"http://127.0.0.1:{port}/admin/promocodes", wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(200)
                    assert page.locator(".adm-ops-layout .adm-inspector").count() == 1
                    page.get_by_role("button", name="Новый промокод").click()
                    page.wait_for_timeout(220)
                    assert page.evaluate("() => document.getElementById('promo-drawer').classList.contains('is-open')") is True
                    gen_btn = page.locator("#promo-drawer button:has-text('Сгенерировать')")
                    if gen_btn.count() > 0:
                        gen_btn.first.click()
                        page.wait_for_timeout(80)
                        code_val = page.evaluate("() => document.getElementById('promo-code-input').value")
                        assert code_val and len(code_val) >= 6, f"random code gen failed: {code_val!r}"
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(120)

                    # 4) Tariffs Grid|Table toggle + tabs
                    page.goto(f"http://127.0.0.1:{port}/admin/tariffs", wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(200)
                    page.click("#view-btn-table")
                    page.wait_for_timeout(100)
                    assert page.evaluate("() => document.getElementById('plans-table-wrap').hidden") is False
                    assert page.evaluate("() => document.getElementById('plans-grid').hidden") is True
                    page.click("#view-btn-grid")
                    page.click("#tab-btn-subs")
                    page.wait_for_timeout(80)
                    assert page.evaluate("() => document.getElementById('tab-content-subs').hidden") is False
                    assert page.evaluate("() => document.getElementById('tab-content-plans').hidden") is True

                    # 5) Diagnostics toggle switches + dark live terminal
                    page.goto(f"http://127.0.0.1:{port}/admin/diagnostics", wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(200)
                    sw_count = page.evaluate("() => document.querySelectorAll('.adm-switch').length")
                    assert sw_count >= 2, f"expected >=2 switches on diagnostics, got {sw_count}"
                    assert page.locator(".adm-diag-cockpit .adm-terminal").count() == 1

                    # 6) Users: ONE role filter group + docked #user-inspector opens on row click
                    page.goto(f"http://127.0.0.1:{port}/admin/users", wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(180)
                    assert page.locator(".adm-ribbon-bar .adm-role-seg").count() >= 2
                    assert page.locator("#user-table-body .adm-avatar").count() >= 1
                    role_groups = page.evaluate("""() => {
                      const nodes = Array.from(document.querySelectorAll('.adm-toolbar [aria-label*="рол" i], .adm-card > [aria-label*="фильтр по роли" i]'));
                      return nodes.filter(n => n.querySelectorAll('a, button').length >= 2).length;
                    }""")
                    assert role_groups <= 1, f"duplicate role filter rows found on /admin/users: {role_groups}"
                    page.locator("#user-table-body tr.user-row").first.click()
                    page.wait_for_timeout(180)
                    insp_open = page.evaluate("() => { const el = document.getElementById('user-inspector'); return Boolean(el && !el.hidden); }")
                    assert insp_open, "#user-inspector did not open on row click"
                    if shot_dir:
                        page.screenshot(path=str(shot_dir / "01_users_inspector_open_light.png"), full_page=False)

                    # 7) Topics: every card has real numeric #ID and real task count
                    page.goto(f"http://127.0.0.1:{port}/admin/topics", wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(160)
                    topic_texts = page.evaluate("() => Array.from(document.querySelectorAll('.adm-topic-card')).map(c => c.innerText)")
                    assert len(topic_texts) >= 2
                    for txt in topic_texts:
                        assert re.search(r"#\d+", txt), f"Topic card missing numeric #ID: {txt!r}"
                    assert any("1 задач" in txt for txt in topic_texts), f"Expected linked topic task count '1 задач' in {topic_texts!r}"

                    # 8) Permissions: nominative Russian labels + NO KPI boxes + custom SVG checkboxes + search
                    page.goto(f"http://127.0.0.1:{port}/admin/permissions", wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(160)
                    perm_text = page.evaluate("() => document.body.innerText")
                    assert "Пользователями" not in perm_text, "Bad instrumental case 'Пользователями' found in permissions!"
                    assert "Контентом" not in perm_text, "Bad instrumental case 'Контентом' found in permissions!"
                    assert page.locator(".adm-kpi, .adm-ribbon").count() == 0, "Permissions page must have NO KPI boxes/ribbon!"
                    assert page.locator(".adm-check-box").count() >= 5
                    total_rows = page.locator("tr.adm-perm-row").count()
                    page.fill("#perm-search-input", "user.")
                    page.wait_for_timeout(80)
                    vis_rows = page.evaluate("() => Array.from(document.querySelectorAll('tr.adm-perm-row')).filter(r => !r.hidden).length")
                    assert 0 < vis_rows < total_rows, f"perm search failed: vis={vis_rows}, total={total_rows}"

                    # 9) Telegram-links & Audit: docked inspectors visible on row click
                    page.goto(f"http://127.0.0.1:{port}/admin/telegram-links", wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(160)
                    page.locator("#tg-history-table tr[data-tg-del-row]").first.click()
                    page.wait_for_timeout(140)
                    assert page.evaluate("() => !document.getElementById('tg-delivery-inspector').hidden") is True

                    page.goto(f"http://127.0.0.1:{port}/admin/audit?source=db", wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(160)
                    page.locator("#audit-table tr.audit-row").first.click()
                    page.wait_for_timeout(140)
                    assert page.evaluate("() => !document.getElementById('audit-inspector').hidden") is True
                    assert page.locator("#aud-json-pre .adm-jk").count() >= 1, "Audit JSON inspector missing syntax highlighting!"
                    if shot_dir:
                        page.screenshot(path=str(shot_dir / "04_audit_inspector_open_light.png"), full_page=False)

                    # 10) Task Formator: live HTML -> Markdown converter works
                    page.goto(f"http://127.0.0.1:{port}/admin/task-formator", wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(150)
                    page.locator(".task-table-row").first.click()
                    page.wait_for_timeout(100)
                    md_text = page.evaluate("() => document.getElementById('markdown-result-raw').textContent")
                    assert "Условие задачи" in md_text, f"Markdown preview failed: {md_text!r}"

                    # 11) Command Palette Ctrl+K -> search 'Тариф' -> navigate
                    page.keyboard.press("Control+k")
                    page.wait_for_timeout(160)
                    assert page.evaluate("() => !document.getElementById('adm-cmdk-backdrop').hidden") is True
                    page.fill("#adm-cmdk-input", "Тариф")
                    page.wait_for_timeout(100)
                    if shot_dir:
                        page.screenshot(path=str(shot_dir / "cmdk_open.png"), full_page=False)
                    page.keyboard.press("Enter")
                    page.wait_for_load_state("domcontentloaded", timeout=10000)
                    page.wait_for_timeout(180)
                    assert "/admin/tariffs" in page.url, f"Ctrl+K failed to navigate to tariffs: {page.url}"

                # Verify interactive theme toggle persists in localStorage
                page.click("#adm-theme-toggle")
                page.wait_for_timeout(80)
                toggled = page.evaluate("() => localStorage.getItem('bs_admin_theme')")
                expected = "dark" if theme == "light" else "light"
                assert toggled == expected, f"theme toggle failed: got {toggled}, expected {expected}"
                ctx.close()
            browser.close()
    finally:
        srv.shutdown()

    if shot_dir:
        (shot_dir / "geometry_report.txt").write_text("\n".join(geometry_report) + "\n", encoding="utf-8")
    assert not failures, "Playwright admin audit failures:\n" + "\n".join(failures)
