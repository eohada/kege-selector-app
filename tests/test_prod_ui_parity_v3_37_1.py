"""Tests for prod UI/feature flag parity and admin-only dark theme isolation (v3.37.1)."""
from __future__ import annotations

import json
from pathlib import Path

from flask import template_rendered

from app import create_app
from core.db_models import FamilyTie, Student, User, db
from tests.helpers.prod_parity import (
    EXPECTED_PROD_TEMPLATES,
    FORBIDDEN_LEGACY_TEMPLATES,
    SECRET_KEY_RE,
    apply_prod_feature_flags_app,
    apply_prod_feature_flags_env,
    assert_template_parity,
    load_prod_feature_flags,
)

ROOT = Path(__file__).resolve().parent.parent


def _make_parity_app(tmp_path, monkeypatch):
    db_file = tmp_path / "parity_v3371.sqlite"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("SECRET_KEY", "parity-test-secret-v3371")
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("SANDBOX_MODE", "0")
    monkeypatch.setenv("ENVIRONMENT", "local")
    monkeypatch.setenv("SKIP_DB_INIT", "1")
    flags = apply_prod_feature_flags_env(monkeypatch)
    app = create_app()
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False
    apply_prod_feature_flags_app(app, flags)
    with app.app_context():
        db.create_all()
    return app


def _seed_roles():
    users = {}
    for role, uname in [
        ("student", "parity_student"),
        ("tutor", "parity_tutor"),
        ("parent", "parity_parent"),
        ("creator", "parity_creator"),
    ]:
        u = User(
            username=uname,
            role=role,
            email=f"{uname}@boostudy.test",
            full_name=uname,
            timezone_iana="Europe/Moscow",
            is_active=True,
        )
        u.set_password("StrongPass123!")
        db.session.add(u)
        db.session.flush()
        users[role] = u
    st = Student(
        user_id=users["student"].id,
        name="Ученик Паритет",
        mentor_id=users["tutor"].id,
        lessons_balance=5,
    )
    db.session.add(st)
    db.session.flush()
    db.session.add(FamilyTie(parent_id=users["parent"].id, student_id=users["student"].id, is_confirmed=True))
    db.session.commit()
    return {r: u.id for r, u in users.items()}


def test_prod_feature_flags_manifest_contains_no_secrets():
    raw = json.loads((ROOT / "config/prod_feature_flags.json").read_text(encoding="utf-8"))
    flags = raw.get("flags") or {}
    assert flags, "Manifest flags must not be empty"
    for key, val in flags.items():
        assert not SECRET_KEY_RE.search(key), f"Secret-like key forbidden: {key}"
        assert isinstance(val, str)
    # Must keep TimeSpace ON and Oristera Next OFF
    assert flags.get("BOOSTUDY_TIMESPACE_PERSONAL_ENABLED") == "1"
    assert flags.get("BOOSTUDY_TIMESPACE_PROD_OPT_IN") == "1"
    assert flags.get("BOOSTUDY_TIMESPACE_STUDENT_V4_ENABLED") == "1"
    assert flags.get("BOOSTUDY_TIMESPACE_TEACHER_V5_ENABLED") == "1"
    assert flags.get("ORISTERA_NEXT_SWITCH_ENABLED") == "0"
    # Loader helper must validate cleanly
    loaded = load_prod_feature_flags()
    assert loaded == flags


def test_all_key_routes_match_prod_templates_and_no_oristera(tmp_path, monkeypatch):
    app = _make_parity_app(tmp_path, monkeypatch)
    recorded: list[str] = []

    def _on_tpl(sender, template, context, **extra):
        recorded.append(template.name)

    template_rendered.connect(_on_tpl, app)
    with app.app_context():
        uids = _seed_roles()

    for route_key in EXPECTED_PROD_TEMPLATES:
        role, path = route_key.split(":", 1)
        c = app.test_client()
        with c.session_transaction() as sess:
            sess["_user_id"] = str(uids[role])
            sess["_fresh"] = True
        recorded.clear()
        resp = c.get(path, follow_redirects=True)
        assert resp.status_code == 200, f"{route_key} returned {resp.status_code}"
        assert recorded, f"No template rendered for {route_key}"
        actual_tpl = recorded[0]
        assert actual_tpl not in FORBIDDEN_LEGACY_TEMPLATES
        assert_template_parity(route_key, actual_tpl)
        # Oristera Next button MUST NOT leak under prod parity flags
        assert b"Oristera Next" not in resp.data, f"Oristera Next leaked on {route_key}"


def test_boo_live_dark_theme_strictly_scoped_to_admin():
    css = (ROOT / "static/css/boo-live.css").read_text(encoding="utf-8")
    js = (ROOT / "static/js/boo-live.js").read_text(encoding="utf-8")

    # Every dark selector line in boo-live.css must be scoped to admin shell
    for line in css.splitlines():
        s = line.strip()
        if s.startswith("/*") or s.startswith("*"):
            continue
        if 'data-theme="dark"' in s or "html.dark" in s:
            assert "bs-admin-shell" in s or "admin-v2" in s, f"Unscoped dark selector: {s}"

    # boo-live.js must never read admin dark theme from localStorage
    assert "bs_admin_theme" not in js
    assert "localStorage" not in js

    # Impersonation banner must sit above QA dock (no bottom-center collision)
    imp = (ROOT / "templates/sandbox/components/_impersonation_banner.html").read_text(encoding="utf-8")
    assert "bottom: 66px" in imp
    assert "right: 18px" in imp
    assert "body:has(#qa-unified-dock) .boo-live-toast-stack" in css
    assert "body.has-imp-banner .boo-live-toast-stack" in css
