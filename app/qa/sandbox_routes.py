"""Routes for unified QA Center (/qa), SSO Handoff, Sandbox Control Deck,
Virtual Telegram Inbox, and HMAC-signed Internal QA Bridge.
"""
from __future__ import annotations

import logging
import os
from urllib.parse import urlencode

from flask import (
    Blueprint,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_required, login_user
from werkzeug.security import generate_password_hash

from app import csrf
from core.db_models import BugReport, BugReportComment, QATestRun, QATestRunResult, TestCase, User, db
from app.qa.sandbox_mode import (
    bridge_call,
    clear_sandbox_tg_messages,
    count_unread_sandbox_tg,
    create_handoff_token,
    get_app_version,
    get_env_mode,
    is_sandbox_force_mode,
    is_sandbox_god_mode,
    is_sandbox_mode,
    list_sandbox_tg_messages,
    mark_all_sandbox_tg_read,
    set_sandbox_force_mode,
    verify_bridge_signature,
    verify_handoff_token,
)
from app.qa.sandbox_scenarios import (
    create_homework_edge_cases_scenario,
    create_live_lesson_scenario,
    create_pending_and_parent_scenario,
    create_second_session_token,
    reopen_submission_attempt,
    reset_sandbox_data,
    seed_sandbox_baseline,
    shift_sandbox_dates,
    verify_second_session_token,
)
from app.qa.schema import ensure_qa_v333_schema, get_git_sha
from app.qa.platform_service import (
    QA_ROLE_LABELS,
    build_fix_prompt_markdown,
    can_delete_qa_entities,
    can_export_fix_prompt,
    collect_active_blocks,
    compute_module_heatmap,
    create_rich_bug_report,
    create_test_run,
    get_qa_access_level,
    record_run_result,
    resolve_block_result,
    serialize_block_item,
    serialize_bug_report,
    serialize_test_case,
    serialize_test_run,
    update_bug_lifecycle,
)

logger = logging.getLogger(__name__)

qa_sandbox_bp = Blueprint("qa_sandbox", __name__)

_QA_ALLOWED_ROLES = frozenset({"tester", "chief_tester", "admin", "chief_admin", "creator"})


def _has_qa_access() -> bool:
    if not current_user or not current_user.is_authenticated:
        return False
    if is_sandbox_god_mode(current_user):
        return True
    role = str(getattr(current_user, "role", "") or "").lower()
    if role in _QA_ALLOWED_ROLES:
        return True
    return bool(
        (callable(getattr(current_user, "is_admin", None)) and current_user.is_admin())
        or (callable(getattr(current_user, "is_creator", None)) and current_user.is_creator())
    )


def _group_quick_login_users(users: list[Any], *, sandbox: bool) -> dict[str, list[dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = {
        "admin": [],
        "teacher": [],
        "student": [],
        "parent": [],
        "pending": [],
    }
    for u in users:
        uname = str(getattr(u, "username", "") or "")
        role = str(getattr(u, "role", "") or "").lower()
        is_act = bool(getattr(u, "is_active", True))
        # On prod, never expose real combat admins in quick login strip!
        if not sandbox and role in {"admin", "chief_admin", "creator"} and not uname.startswith("qa_pool_"):
            continue
        item = {
            "id": u.id,
            "username": uname,
            "full_name": getattr(u, "full_name", None) or uname,
            "role": role,
            "is_active": is_act,
        }
        if not is_act or "pending" in uname:
            groups["pending"].append(item)
        elif role in {"admin", "chief_admin", "creator"}:
            groups["admin"].append(item)
        elif role in {"teacher", "tutor"}:
            groups["teacher"].append(item)
        elif role == "parent":
            groups["parent"].append(item)
        else:
            groups["student"].append(item)
    return groups


def build_qa_dashboard_context() -> dict[str, Any]:
    """Load QA Center context using live QA bridge on sandbox (with local DB fallback)."""
    ensure_qa_v333_schema()
    sandbox = is_sandbox_mode()
    stats = {"total_tests": 0, "passed_tests": 0, "open_bugs": 0, "active_testers": 0, "bugs_critical": 0, "bugs_major": 0}
    test_cases: list[Any] = []
    bug_reports: list[Any] = []
    active_blocks: list[Any] = []
    module_heatmap: list[Any] = []
    test_runs: list[Any] = []
    testers: list[Any] = []
    bridge_active = False

    if sandbox:
        remote = bridge_call("GET", "/internal/qa-bridge/data", timeout=10)
        if remote and remote.get("success"):
            bridge_active = True
            stats = remote.get("stats", stats)
            test_cases = remote.get("test_cases", [])
            bug_reports = remote.get("bug_reports", [])
            active_blocks = remote.get("active_blocks", [])
            module_heatmap = remote.get("module_heatmap", [])
            test_runs = remote.get("test_runs", [])

    if not bridge_active:
        try:
            tc_rows = (
                TestCase.query
                .filter((TestCase.is_archived.is_(False)) | (TestCase.is_archived.is_(None)))
                .order_by(TestCase.area.asc(), TestCase.id.asc())
                .all()
            )
            br_rows = BugReport.query.order_by(BugReport.id.desc()).all()
            run_rows = QATestRun.query.order_by(QATestRun.id.desc()).all()
            test_cases = [serialize_test_case(t) for t in tc_rows]
            bug_reports = [serialize_bug_report(b, include_screenshot=False) for b in br_rows]
            test_runs = [serialize_test_run(r, include_results=True) for r in run_rows]
            active_blocks = collect_active_blocks(include_screenshot=False)
            module_heatmap = compute_module_heatmap(test_cases, test_runs)
            passed = sum(1 for t in tc_rows if str(t.status or "").upper() == "PASSED")
            open_b = [b for b in br_rows if str(b.status or "").upper() in {"NEW", "IN_PROGRESS", "RETEST", "REOPENED", "OPEN"}]
            stats = {
                "total_tests": len(tc_rows),
                "passed_tests": passed,
                "open_bugs": len(open_b),
                "active_blocks": len(active_blocks),
                "bugs_critical": sum(1 for b in open_b if str(getattr(b, "severity", "") or "").lower() in {"critical", "blocker", "high", "major"}),
                "bugs_major": sum(1 for b in open_b if str(getattr(b, "severity", "") or "").lower() in {"medium", "normal"}),
                "active_testers": User.query.filter(User.role.in_(["tester", "chief_tester"])).count(),
                "total_runs": len(run_rows),
            }
        except Exception as exc:
            logger.error("build_qa_dashboard_context DB error: %s", exc)

    if not module_heatmap and test_cases:
        module_heatmap = compute_module_heatmap(test_cases, test_runs)

    try:
        if sandbox:
            # Ensure baseline accounts exist on sandbox
            if User.query.filter(User.username.like("sb_%")).count() < 4:
                seed_sandbox_baseline()
            testers = User.query.filter(
                User.username.like("sb_%") | User.role.in_(["tester", "chief_tester", "admin", "tutor", "student", "parent"])
            ).order_by(User.id.asc()).limit(40).all()
        else:
            testers = User.query.filter(
                User.role.in_(["tester", "chief_tester", "chief_admin", "admin", "creator", "tutor", "student", "parent"])
            ).order_by(User.id.asc()).limit(40).all()
            stats["active_testers"] = sum(1 for u in testers if str(u.role or "").lower() in {"tester", "chief_tester"})
    except Exception:
        testers = []

    tg_messages = list_sandbox_tg_messages(limit=50) if sandbox else []
    tg_unread = count_unread_sandbox_tg() if sandbox else 0
    qa_modules = sorted({str((t.get("area") if isinstance(t, dict) else t.area) or "Общее") for t in test_cases})
    # Creator-only QA Center view preview (?qa_view=creator|admin|tester) — strictly UI preview, backend RBAC unchanged!
    real_access = get_qa_access_level(current_user)
    if real_access == "none" and sandbox and is_sandbox_god_mode(current_user):
        real_access = "admin"
    access_level = real_access
    if real_access == "creator":
        preview = (request.args.get("qa_view") or "").strip().lower()
        if preview in {"creator", "admin", "tester"}:
            access_level = preview

    retest_bugs = [b for b in bug_reports if str((b.get("status") if isinstance(b, dict) else b.status) or "").upper() == "RETEST"]
    blocked_cases_count = len(active_blocks) if active_blocks else sum(int(((r.get("metrics") or {}).get("blocked") or 0)) for r in test_runs)
    qa_roles_list = sorted({str((t.get("required_role") if isinstance(t, dict) else t.required_role) or "").strip() for t in test_cases if str((t.get("required_role") if isinstance(t, dict) else t.required_role) or "").strip()})

    qa_team_tg_status = []
    if real_access == "creator":
        try:
            from app.qa.bot_service import get_qa_team_telegram_status
            qa_team_tg_status = get_qa_team_telegram_status()
        except Exception as exc:
            logger.warning("get_qa_team_telegram_status failed: %s", exc)

    return {
        "stats": stats,
        "qa_team_tg_status": qa_team_tg_status,
        "test_cases": test_cases,
        "bug_reports": bug_reports,
        "active_blocks": active_blocks,
        "module_heatmap": module_heatmap,
        "qa_roles_list": qa_roles_list,
        "retest_bugs": retest_bugs,
        "blocked_cases_count": blocked_cases_count,
        "test_runs": test_runs,
        "qa_modules": qa_modules,
        "qa_access_level": access_level,
        "qa_real_access_level": real_access,
        "qa_role_label": QA_ROLE_LABELS.get(access_level, "QA"),
        "can_export_prompt": (access_level == "creator" and can_export_fix_prompt(current_user)),
        "can_delete_qa": (access_level == "creator" and can_delete_qa_entities(current_user)),
        "testers": testers,
        "quick_login_groups": _group_quick_login_users(testers, sandbox=sandbox),
        "is_sandbox_mode": sandbox,
        "qa_bridge_active": bridge_active,
        "app_env_mode": get_env_mode(),
        "app_version": get_app_version(),
        "git_sha": get_git_sha(),
        "sandbox_url": (os.environ.get("SANDBOX_PUBLIC_URL") or "https://sandbox.boostudy.ru").rstrip("/"),
        "prod_url": (os.environ.get("PROD_PUBLIC_URL") or "https://boostudy.ru").rstrip("/"),
        "tg_outbox": tg_messages,
        "tg_unread_count": tg_unread,
    }


@qa_sandbox_bp.route("/qa", methods=["GET"])
@qa_sandbox_bp.route("/qa/sandbox", methods=["GET"])
@login_required
def qa_center_entry():
    """Unified QA Center entry point (/qa) for testers and admins."""
    if not _has_qa_access():
        flash("Доступ запрещен. Требуется роль тестировщика или администратора.", "danger")
        return redirect(url_for("main.dashboard"))
    ctx = build_qa_dashboard_context()
    return render_template("sandbox/admin/qa_dashboard.html", **ctx)


# ---------------------------------------------------------------------------
# SSO Handoff (1-click Prod <-> Sandbox)
# ---------------------------------------------------------------------------

@qa_sandbox_bp.route("/qa/handoff/go/<target>", methods=["GET"])
@login_required
def qa_handoff_go(target: str):
    if not _has_qa_access():
        abort(403)
    target = target.strip().lower()
    if target not in {"sandbox", "prod"}:
        abort(400)
    token = create_handoff_token(
        user_id=current_user.id,
        username=current_user.username,
        role=str(getattr(current_user, "role", "tester") or "tester"),
        email=str(getattr(current_user, "email", "") or ""),
        full_name=str(getattr(current_user, "full_name", "") or current_user.username),
        target_env=target,
        ttl_seconds=60,
    )
    base_url = (
        os.environ.get("SANDBOX_PUBLIC_URL") or "https://sandbox.boostudy.ru"
        if target == "sandbox"
        else os.environ.get("PROD_PUBLIC_URL") or "https://boostudy.ru"
    ).rstrip("/")
    return redirect(f"{base_url}/qa/handoff/consume?{urlencode({'token': token})}")


@qa_sandbox_bp.route("/qa/handoff/consume", methods=["GET"])
def qa_handoff_consume():
    token = (request.args.get("token") or "").strip()
    payload, err = verify_handoff_token(token, expected_env=get_env_mode())
    if err or not payload:
        abort(403, description=f"Invalid handoff token: {err}")

    username = str(payload.get("usr") or "").strip()
    role = str(payload.get("role") or "tester").lower()
    user = User.query.filter_by(username=username).first()

    if user is None and is_sandbox_mode():
        user = User(
            username=username,
            email=payload.get("email") or f"{username}@sandbox.boostudy.local",
            password_hash=generate_password_hash("sso-" + str(payload.get("nonce") or "x")),
            role=role if role in _QA_ALLOWED_ROLES else "tester",
            is_active=True,
        )
        if hasattr(user, "full_name"):
            user.full_name = payload.get("name") or username
        db.session.add(user)
        db.session.commit()

    if user is None:
        abort(403, description="User not found for handoff")

    login_user(user, remember=False)
    flash(f"Бесшовный переход выполнен ({get_env_mode().upper()}).", "success")
    return redirect(url_for("qa_sandbox.qa_center_entry"))


# ---------------------------------------------------------------------------
# Sandbox Control Deck APIs (Strictly SANDBOX_MODE only)
# ---------------------------------------------------------------------------

def _require_sandbox_god() -> None:
    if not is_sandbox_mode():
        abort(403, description="Доступно только в режиме SANDBOX_MODE")
    if not current_user or not current_user.is_authenticated:
        abort(403)
    if not (is_sandbox_god_mode(current_user) or session.get("impersonator_id")):
        abort(403)


@qa_sandbox_bp.route("/qa/sandbox/impersonate/<int:user_id>", methods=["POST"])
@csrf.exempt
@login_required
def sandbox_impersonate(user_id: int):
    _require_sandbox_god()
    target = db.session.get(User, user_id)
    if not target:
        abort(404)
    if not session.get("impersonator_id"):
        session["impersonator_id"] = current_user.id
    session["is_impersonating"] = True
    session["admin_impersonation_target_id"] = target.id
    login_user(target, remember=False)
    flash(f"Sandbox God-Mode: вход под {target.username} ({target.role})", "info")
    return redirect(url_for("main.dashboard"))


@qa_sandbox_bp.route("/qa/sandbox/second-session", methods=["POST"])
@csrf.exempt
@login_required
def sandbox_create_second_session():
    _require_sandbox_god()
    data = request.get_json(silent=True) or request.form.to_dict()
    user_id = data.get("user_id")
    username = (data.get("username") or "").strip()
    target = db.session.get(User, int(user_id)) if user_id else User.query.filter_by(username=username).first()
    if not target:
        return jsonify({"success": False, "error": "Пользователь не найден"}), 404
    token = create_second_session_token(target.id, ttl_seconds=180)
    link = url_for("qa_sandbox.sandbox_consume_second_session", token=token, _external=True)
    return jsonify({"success": True, "url": link, "username": target.username, "role": target.role})


@qa_sandbox_bp.route("/qa/sandbox/second-session/consume", methods=["GET"])
def sandbox_consume_second_session():
    if not is_sandbox_mode():
        abort(403)
    token = (request.args.get("token") or "").strip()
    uid = verify_second_session_token(token)
    if not uid:
        abort(403, description="Ссылка для 2-й сессии недействительна или истекла")
    user = db.session.get(User, uid)
    if not user:
        abort(404)
    login_user(user, remember=False)
    flash(f"2-я сессия открыта под {user.username} ({user.role})", "info")
    return redirect(url_for("main.dashboard"))


@qa_sandbox_bp.route("/qa/sandbox/scenarios/<scenario_key>", methods=["POST"])
@csrf.exempt
@login_required
def sandbox_run_scenario(scenario_key: str):
    _require_sandbox_god()
    handlers = {
        "baseline": seed_sandbox_baseline,
        "live_lesson": create_live_lesson_scenario,
        "homework_pack": create_homework_edge_cases_scenario,
        "pending_and_parent": create_pending_and_parent_scenario,
    }
    fn = handlers.get(scenario_key)
    if not fn:
        return jsonify({"success": False, "error": f"Неизвестный сценарий: {scenario_key}"}), 404
    try:
        res = fn()
        return jsonify({"success": True, **res})
    except Exception as exc:
        db.session.rollback()
        logger.error("Sandbox scenario %s error: %s", scenario_key, exc, exc_info=True)
        return jsonify({"success": False, "error": "Внутренняя ошибка сервера"}), 500


@qa_sandbox_bp.route("/qa/sandbox/time-travel", methods=["POST"])
@csrf.exempt
@login_required
def sandbox_time_travel():
    _require_sandbox_god()
    data = request.get_json(silent=True) or request.form.to_dict()
    action = str(data.get("action") or "").strip() or None
    amount = data.get("amount")
    unit = (str(data.get("unit") or "").strip() or None)
    direction = int(data.get("direction") or 1)
    set_iso = (str(data.get("set_iso") or "").strip() or None)
    if not set_iso and not (amount is not None and unit) and action not in {"-1d", "-1h", "+1h", "+1d", "overdue_now"}:
        return jsonify({"success": False, "error": "Недопустимый сдвиг времени"}), 400
    entity_type = (data.get("entity_type") or "").strip() or None
    entity_id = data.get("entity_id")
    try:
        res = shift_sandbox_dates(
            action,
            entity_type=entity_type,
            entity_id=int(entity_id) if entity_id else None,
            amount=int(amount) if amount not in (None, "") else None,
            unit=unit,
            direction=direction,
            set_iso=set_iso,
        )
        return jsonify({"success": True, **res})
    except Exception as exc:
        db.session.rollback()
        return jsonify({"success": False, "error": "Внутренняя ошибка сервера"}), 500


def _relative_label(dt) -> str:
    if not dt:
        return "Без срока"
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    aware = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    diff_sec = int((aware - now).total_seconds())
    abs_s = abs(diff_sec)
    if abs_s < 60:
        span = "сейчас"
    elif abs_s < 3600:
        span = f"{abs_s // 60} мин"
    elif abs_s < 86400:
        span = f"{abs_s // 3600} ч"
    else:
        span = f"{abs_s // 86400} дн"
    if span == "сейчас":
        return "сейчас"
    return f"через {span}" if diff_sec >= 0 else f"просрочено на {span}"


@qa_sandbox_bp.route("/qa/sandbox/tools-state", methods=["GET"])
@login_required
def sandbox_tools_state():
    _require_sandbox_god()
    from core.db_models import Assignment, Lesson, Submission
    tg_items = list_sandbox_tg_messages(limit=40)
    assignments = Assignment.query.order_by(Assignment.assignment_id.desc()).limit(6).all()
    lessons = Lesson.query.order_by(Lesson.lesson_id.desc()).limit(6).all()
    role_users = (
        User.query.filter(User.username.like("sb_%") | (User.username == "creator"))
        .order_by(User.id.asc())
        .all()
    )
    assign_rows = []
    for a in assignments:
        sub = Submission.query.filter_by(assignment_id=a.assignment_id).order_by(Submission.submission_id.desc()).first()
        assign_rows.append({
            "id": a.assignment_id,
            "title": a.title,
            "deadline": a.deadline.strftime("%d.%m.%Y %H:%M") if a.deadline else "Без дедлайна",
            "iso": a.deadline.strftime("%Y-%m-%dT%H:%M") if a.deadline else "",
            "relative": _relative_label(a.deadline),
            "url": f"/submissions/{sub.submission_id}/grade" if sub else "/assignments",
            "submission_id": sub.submission_id if sub else None,
            "submission_status": sub.status if sub else None,
        })
    return jsonify({
        "success": True,
        "force_mode": is_sandbox_force_mode(),
        "tg_items": tg_items,
        "tg_unread_count": count_unread_sandbox_tg(),
        "assignments": assign_rows,
        "lessons": [
            {
                "id": l.lesson_id,
                "title": l.topic or f"Урок #{l.lesson_id}",
                "date": l.lesson_date.strftime("%d.%m.%Y %H:%M") if l.lesson_date else "—",
                "iso": l.lesson_date.strftime("%Y-%m-%dT%H:%M") if l.lesson_date else "",
                "relative": _relative_label(l.lesson_date),
                "status": l.status,
                "url": f"/lesson/{l.lesson_id}/classroom",
            }
            for l in lessons
        ],
        "roles": [
            {
                "id": u.id,
                "username": u.username,
                "label": f"{getattr(u, 'full_name', None) or u.username} ({u.role})",
                "role": u.role,
            }
            for u in role_users
        ],
        "is_impersonating": bool(session.get("impersonator_id")),
    })


@qa_sandbox_bp.route("/qa/sandbox/force-mode", methods=["POST"])
@csrf.exempt
@login_required
def sandbox_toggle_force_mode():
    _require_sandbox_god()
    data = request.get_json(silent=True) or request.form.to_dict()
    enabled = bool(data.get("enabled"))
    val = set_sandbox_force_mode(enabled)
    return jsonify({
        "success": True,
        "force_mode": val,
        "message": "Force Mode ВКЛЮЧЁН (ограничения песочницы временно сняты)." if val else "Force Mode ВЫКЛЮЧЕН (работает как прод).",
    })


@qa_sandbox_bp.route("/qa/sandbox/submissions/<int:submission_id>/reopen", methods=["POST"])
@csrf.exempt
@login_required
def sandbox_reopen_submission(submission_id: int):
    _require_sandbox_god()
    try:
        res = reopen_submission_attempt(submission_id)
        return jsonify({"success": True, **res})
    except LookupError as exc:
        return jsonify({"success": False, "error": str(exc)}), 404
    except Exception as exc:
        db.session.rollback()
        return jsonify({"success": False, "error": "Внутренняя ошибка сервера"}), 500


@qa_sandbox_bp.route("/qa/sandbox/tg-ping", methods=["POST"])
@csrf.exempt
@login_required
def sandbox_tg_ping():
    _require_sandbox_god()
    from app.utils.tg_notifier import send_tg_message
    send_tg_message(
        getattr(current_user, "telegram_chat_id", None) or 900001090,
        f"<b>Тестовый пинг Sandbox</b>\nОтправитель: @{current_user.username}\nПерехватчик работает штатно.",
    )
    return jsonify({"success": True, "unread_count": count_unread_sandbox_tg()})


@qa_sandbox_bp.route("/qa/sandbox/reset", methods=["POST"])
@csrf.exempt
@login_required
def sandbox_reset():
    _require_sandbox_god()
    try:
        res = reset_sandbox_data()
        return jsonify({"success": True, **res})
    except Exception as exc:
        db.session.rollback()
        return jsonify({"success": False, "error": "Внутренняя ошибка сервера"}), 500


@qa_sandbox_bp.route("/qa/sandbox/tg-outbox", methods=["GET"])
@login_required
def sandbox_tg_outbox_list():
    _require_sandbox_god()
    if request.args.get("mark_read") == "1":
        mark_all_sandbox_tg_read()
    items = list_sandbox_tg_messages(limit=100)
    return jsonify({"success": True, "items": items, "unread_count": count_unread_sandbox_tg()})


@qa_sandbox_bp.route("/qa/sandbox/tg-outbox/clear", methods=["POST", "DELETE"])
@csrf.exempt
@login_required
def sandbox_tg_outbox_clear():
    _require_sandbox_god()
    deleted = clear_sandbox_tg_messages()
    return jsonify({"success": True, "deleted": deleted, "unread_count": 0})


# ---------------------------------------------------------------------------
# Signed Internal QA Bridge (served by Prod boostudy_web_green)
# ---------------------------------------------------------------------------

def _require_bridge_sig() -> None:
    ts = request.headers.get("X-QA-Bridge-Ts", "")
    sig = request.headers.get("X-QA-Bridge-Sig", "")
    body = request.get_data() if request.method != "GET" else b""
    if not verify_bridge_signature(body, ts, sig):
        abort(403, description="Invalid QA bridge signature")


@qa_sandbox_bp.route("/internal/qa-bridge/data", methods=["GET"])
def qa_bridge_data():
    _require_bridge_sig()
    ensure_qa_v333_schema()
    tc_rows = (
        TestCase.query
        .filter((TestCase.is_archived.is_(False)) | (TestCase.is_archived.is_(None)))
        .order_by(TestCase.area.asc(), TestCase.id.asc())
        .all()
    )
    br_rows = BugReport.query.order_by(BugReport.id.desc()).all()
    run_rows = QATestRun.query.order_by(QATestRun.id.desc()).all()
    tc_ser = [serialize_test_case(t) for t in tc_rows]
    run_ser = [serialize_test_run(r, include_results=True) for r in run_rows]
    active_blocks = collect_active_blocks(include_screenshot=False)
    module_heatmap = compute_module_heatmap(tc_ser, run_ser)
    passed = sum(1 for t in tc_rows if str(t.status or "").upper() == "PASSED")
    open_b = [b for b in br_rows if str(b.status or "").upper() in {"NEW", "IN_PROGRESS", "RETEST", "REOPENED", "OPEN"}]
    return jsonify({
        "success": True,
        "stats": {
            "total_tests": len(tc_rows),
            "passed_tests": passed,
            "open_bugs": len(open_b),
            "active_blocks": len(active_blocks),
            "bugs_critical": sum(1 for b in open_b if str(getattr(b, "severity", "") or "").lower() in {"critical", "blocker", "high", "major"}),
            "bugs_major": sum(1 for b in open_b if str(getattr(b, "severity", "") or "").lower() in {"medium", "normal"}),
            "active_testers": User.query.filter(User.role.in_(["tester", "chief_tester"])).count(),
            "total_runs": len(run_rows),
        },
        "test_cases": tc_ser,
        "bug_reports": [serialize_bug_report(b, include_screenshot=False) for b in br_rows],
        "active_blocks": active_blocks,
        "module_heatmap": module_heatmap,
        "test_runs": run_ser,
    })


@qa_sandbox_bp.route("/internal/qa-bridge/mutate", methods=["POST"])
@csrf.exempt
def qa_bridge_mutate():
    _require_bridge_sig()
    ensure_qa_v333_schema()
    data = request.get_json(silent=True) or {}
    op = str(data.get("op") or "").strip()
    if op == "create_test_case":
        title = str(data.get("title") or "").strip()
        if not title:
            return jsonify({"success": False, "error": "title required"}), 400
        tc = TestCase(
            title=title,
            description=str(data.get("description") or "").strip(),
            area=str(data.get("area") or "general").strip(),
            priority=str(data.get("priority") or "P2").upper()[:8],
            target_url=str(data.get("target_url") or "")[:500] or None,
            required_role=str(data.get("required_role") or "")[:32] or None,
            status="ACTIVE",
        )
        db.session.add(tc)
        db.session.commit()
        return jsonify({"success": True, "id": tc.id, "test_case": serialize_test_case(tc)})
    if op == "create_bug_report":
        try:
            br = create_rich_bug_report(data, actor_username=data.get("actor_username"))
            return jsonify({"success": True, "id": br.id, "bug": serialize_bug_report(br, include_screenshot=False)})
        except ValueError as exc:
            return jsonify({"success": False, "error": str(exc)}), 400
    if op == "get_bug_detail":
        br = db.session.get(BugReport, int(data.get("id") or 0))
        if not br:
            return jsonify({"success": False, "error": "not found"}), 404
        return jsonify({"success": True, "bug": serialize_bug_report(br, include_screenshot=True)})
    if op == "update_bug_status":
        try:
            br = update_bug_lifecycle(
                int(data.get("id") or 0),
                status=str(data.get("status") or "NEW"),
                fix_version=data.get("fix_version"),
                fix_commit=data.get("fix_commit"),
                fix_note=data.get("fix_note"),
                comment_text=data.get("comment"),
                actor_username=data.get("actor_username"),
            )
            return jsonify({"success": True, "id": br.id, "status": br.status, "bug": serialize_bug_report(br, include_screenshot=False)})
        except LookupError:
            return jsonify({"success": False, "error": "not found"}), 404
    if op == "add_bug_comment":
        br = db.session.get(BugReport, int(data.get("id") or 0))
        if not br:
            return jsonify({"success": False, "error": "not found"}), 404
        txt = str(data.get("text") or "").strip()
        if not txt:
            return jsonify({"success": False, "error": "text required"}), 400
        db.session.add(BugReportComment(bug_report_id=br.id, text=txt[:4000]))
        db.session.commit()
        try:
            from app.realtime.events import emit_qa_event
            emit_qa_event("qa.bug_updated", entity_kind="qa_bug", entity_id=br.id, payload={"bug_id": br.id, "title": br.title, "status": br.status, "comment_preview": txt[:180], "actor_username": data.get("actor_username")})
        except Exception:
            pass
        return jsonify({"success": True, "bug": serialize_bug_report(br, include_screenshot=False)})
    if op == "list_runs":
        runs = QATestRun.query.order_by(QATestRun.id.desc()).all()
        return jsonify({"success": True, "test_runs": [serialize_test_run(r, include_results=True) for r in runs]})
    if op == "get_run":
        run = db.session.get(QATestRun, int(data.get("id") or 0))
        if not run:
            return jsonify({"success": False, "error": "not found"}), 404
        return jsonify({"success": True, "run": serialize_test_run(run, include_results=True)})
    if op == "create_run":
        run = create_test_run(
            title=data.get("title"),
            app_version=data.get("app_version"),
            git_sha=data.get("git_sha"),
            scope=str(data.get("scope") or "all"),
            modules=data.get("modules") if isinstance(data.get("modules"), list) else None,
            priorities=data.get("priorities") if isinstance(data.get("priorities"), list) else None,
            roles=data.get("roles") if isinstance(data.get("roles"), list) else None,
            actor_username=data.get("actor_username"),
        )
        return jsonify({"success": True, "run": serialize_test_run(run, include_results=True)})
    if op == "get_block_detail":
        rr = db.session.get(QATestRunResult, int(data.get("id") or 0))
        if not rr:
            return jsonify({"success": False, "error": "not found"}), 404
        return jsonify({"success": True, "block": serialize_block_item(rr, include_screenshot=True)})
    if op == "resolve_block":
        try:
            blk = resolve_block_result(
                int(data.get("id") or 0),
                fix_note=data.get("fix_note"),
                fix_version=data.get("fix_version"),
                fix_commit=data.get("fix_commit"),
                target_verdict=str(data.get("target_verdict") or "PENDING"),
                actor_username=data.get("actor_username"),
            )
            return jsonify({"success": True, "block": blk})
        except LookupError:
            return jsonify({"success": False, "error": "not found"}), 404
    if op == "sync_catalog":
        from app.qa.catalog_sync import sync_qa_catalog
        res = sync_qa_catalog(archive_legacy=True)
        try:
            from app.realtime.events import emit_qa_event
            emit_qa_event("qa.catalog_synced", entity_kind="qa_catalog", payload={"synced": res.get("total") or res.get("synced")})
        except Exception:
            pass
        return jsonify({"success": True, **res})
    if op == "record_run_result":
        try:
            run_data = record_run_result(
                run_id=int(data.get("run_id") or 0),
                test_case_id=int(data.get("test_case_id") or 0),
                verdict=str(data.get("verdict") or "PENDING"),
                checked_steps=data.get("checked_steps"),
                notes=data.get("notes"),
                reason=data.get("reason"),
                step_index=data.get("step_index"),
                step_label=data.get("step_label"),
                evidence_screenshot=data.get("evidence_screenshot"),
                bug_report_id=data.get("bug_report_id"),
                duration_sec=data.get("duration_sec"),
                actor_username=data.get("actor_username"),
            )
            return jsonify({"success": True, "run": run_data})
        except (LookupError, ValueError) as exc:
            return jsonify({"success": False, "error": str(exc)}), 400
    if op == "delete_bug":
        br = db.session.get(BugReport, int(data.get("id") or 0))
        if not br:
            return jsonify({"success": False, "error": "not found"}), 404
        bid = br.id
        db.session.delete(br)
        db.session.commit()
        try:
            from app.realtime.events import emit_qa_event
            emit_qa_event("qa.bug_deleted", entity_kind="qa_bug", entity_id=bid, payload={"bug_id": bid})
        except Exception:
            pass
        return jsonify({"success": True})
    if op == "delete_run":
        run = db.session.get(QATestRun, int(data.get("id") or 0))
        if not run:
            return jsonify({"success": False, "error": "not found"}), 404
        rid = run.id
        db.session.delete(run)
        db.session.commit()
        try:
            from app.realtime.events import emit_qa_event
            emit_qa_event("qa.run_deleted", entity_kind="qa_run", entity_id=rid, payload={"run_id": rid})
        except Exception:
            pass
        return jsonify({"success": True})
    if op == "build_fix_prompt":
        ids = [int(x) for x in (data.get("ids") or []) if str(x).isdigit()]
        block_ids = [int(x) for x in (data.get("block_ids") or []) if str(x).isdigit()]
        if ids or block_ids:
            q_bugs = BugReport.query.filter(BugReport.id.in_(ids)).order_by(BugReport.id.desc()).all() if ids else []
            q_blocks = QATestRunResult.query.filter(QATestRunResult.id.in_(block_ids)).order_by(QATestRunResult.id.desc()).all() if block_ids else []
        else:
            q_bugs = BugReport.query.filter(BugReport.status.in_(["NEW", "IN_PROGRESS", "REOPENED"])).order_by(BugReport.id.desc()).all()
            q_blocks = QATestRunResult.query.filter(QATestRunResult.verdict == "BLOCKED").order_by(QATestRunResult.id.desc()).all()
        ser_bugs = [serialize_bug_report(b, include_screenshot=False) for b in q_bugs]
        ser_blocks = [serialize_block_item(r, include_screenshot=False) for r in q_blocks]
        return jsonify({"success": True, "count": len(ser_bugs) + len(ser_blocks), "bug_count": len(ser_bugs), "block_count": len(ser_blocks), "markdown": build_fix_prompt_markdown(ser_bugs, ser_blocks)})
    return jsonify({"success": False, "error": f"unknown op: {op}"}), 400


# ---------------------------------------------------------------------------
# Public-to-QA-roles APIs: Test Runs, Rich Bugs, Fix Prompt, HUD Role Switch
# (Bridge-transparent on sandbox -> always lands in unified QA store!)
# ---------------------------------------------------------------------------

def _require_qa_api():
    if not current_user or not current_user.is_authenticated:
        abort(401)
    if not (_has_qa_access() or session.get("impersonator_id")):
        abort(403, description="QA access required")


def _bridge_or_local(op: str, payload: dict[str, Any]):
    if is_sandbox_mode():
        remote = bridge_call("POST", "/internal/qa-bridge/mutate", {"op": op, **payload}, timeout=12)
        if remote is not None:
            return remote, True
    return None, False


@qa_sandbox_bp.route("/api/qa/snapshot", methods=["GET"])
@login_required
def qa_snapshot():
    """Live snapshot endpoint for zero-reload QA Center updates (bridge-transparent on sandbox)."""
    _require_qa_api()
    if is_sandbox_mode():
        remote = bridge_call("GET", "/internal/qa-bridge/data", timeout=10)
        if remote and remote.get("success"):
            return jsonify(remote)
    ensure_qa_v333_schema()
    tc_rows = (
        TestCase.query
        .filter((TestCase.is_archived.is_(False)) | (TestCase.is_archived.is_(None)))
        .order_by(TestCase.area.asc(), TestCase.id.asc())
        .all()
    )
    br_rows = BugReport.query.order_by(BugReport.id.desc()).all()
    run_rows = QATestRun.query.order_by(QATestRun.id.desc()).all()
    tc_ser = [serialize_test_case(t) for t in tc_rows]
    run_ser = [serialize_test_run(r, include_results=True) for r in run_rows]
    active_blocks = collect_active_blocks(include_screenshot=False)
    module_heatmap = compute_module_heatmap(tc_ser, run_ser)
    passed = sum(1 for t in tc_rows if str(t.status or "").upper() == "PASSED")
    open_b = [b for b in br_rows if str(b.status or "").upper() in {"NEW", "IN_PROGRESS", "RETEST", "REOPENED", "OPEN"}]
    return jsonify({
        "success": True,
        "stats": {
            "total_tests": len(tc_rows),
            "passed_tests": passed,
            "open_bugs": len(open_b),
            "active_blocks": len(active_blocks),
            "bugs_critical": sum(1 for b in open_b if str(getattr(b, "severity", "") or "").lower() in {"critical", "blocker", "high", "major"}),
            "bugs_major": sum(1 for b in open_b if str(getattr(b, "severity", "") or "").lower() in {"medium", "normal"}),
            "active_testers": User.query.filter(User.role.in_(["tester", "chief_tester"])).count(),
            "total_runs": len(run_rows),
        },
        "test_cases": tc_ser,
        "bug_reports": [serialize_bug_report(b, include_screenshot=False) for b in br_rows],
        "active_blocks": active_blocks,
        "module_heatmap": module_heatmap,
        "test_runs": run_ser,
    })


@qa_sandbox_bp.route("/api/qa/runs", methods=["GET"])
@login_required
def qa_runs_list():
    _require_qa_api()
    remote, bridged = _bridge_or_local("list_runs", {})
    if bridged:
        return jsonify(remote)
    ensure_qa_v333_schema()
    runs = QATestRun.query.order_by(QATestRun.id.desc()).all()
    return jsonify({"success": True, "test_runs": [serialize_test_run(r, include_results=True) for r in runs]})


@qa_sandbox_bp.route("/api/qa/runs", methods=["POST"])
@csrf.exempt
@login_required
def qa_runs_create():
    _require_qa_api()
    data = request.get_json(silent=True) or {}
    payload = {
        "title": data.get("title"),
        "app_version": data.get("app_version") or get_app_version(),
        "git_sha": data.get("git_sha") or get_git_sha(),
        "scope": data.get("scope") or "all",
        "modules": data.get("modules") if isinstance(data.get("modules"), list) else [],
        "priorities": data.get("priorities") if isinstance(data.get("priorities"), list) else [],
        "roles": data.get("roles") if isinstance(data.get("roles"), list) else [],
        "actor_username": getattr(current_user, "username", None),
    }
    remote, bridged = _bridge_or_local("create_run", payload)
    if bridged:
        return jsonify(remote)
    try:
        run = create_test_run(
            title=payload["title"],
            app_version=payload["app_version"],
            git_sha=payload["git_sha"],
            scope=str(payload["scope"]),
            modules=payload["modules"],
            priorities=payload["priorities"],
            roles=payload["roles"],
            created_by_id=current_user.id,
        )
        return jsonify({"success": True, "run": serialize_test_run(run, include_results=True)})
    except Exception as exc:
        db.session.rollback()
        return jsonify({"success": False, "error": "Внутренняя ошибка сервера"}), 500


@qa_sandbox_bp.route("/api/qa/runs/<int:run_id>", methods=["GET"])
@login_required
def qa_runs_detail(run_id: int):
    _require_qa_api()
    remote, bridged = _bridge_or_local("get_run", {"id": run_id})
    if bridged:
        return jsonify(remote)
    ensure_qa_v333_schema()
    run = db.session.get(QATestRun, run_id)
    if not run:
        return jsonify({"success": False, "error": "Прогон не найден"}), 404
    return jsonify({"success": True, "run": serialize_test_run(run, include_results=True)})


@qa_sandbox_bp.route("/api/qa/runs/<int:run_id>/result", methods=["POST"])
@csrf.exempt
@login_required
def qa_runs_record_result(run_id: int):
    _require_qa_api()
    data = request.get_json(silent=True) or {}
    payload = {
        "run_id": run_id,
        "test_case_id": data.get("test_case_id"),
        "verdict": data.get("verdict") or "PENDING",
        "checked_steps": data.get("checked_steps"),
        "notes": data.get("notes"),
        "reason": data.get("reason"),
        "step_index": data.get("step_index"),
        "step_label": data.get("step_label"),
        "evidence_screenshot": data.get("evidence_screenshot"),
        "bug_report_id": data.get("bug_report_id"),
        "duration_sec": data.get("duration_sec"),
        "actor_username": getattr(current_user, "username", None),
    }
    remote, bridged = _bridge_or_local("record_run_result", payload)
    if bridged:
        return jsonify(remote)
    try:
        run_data = record_run_result(
            run_id=run_id,
            test_case_id=int(data.get("test_case_id") or 0),
            verdict=str(data.get("verdict") or "PENDING"),
            checked_steps=data.get("checked_steps"),
            notes=data.get("notes"),
            reason=data.get("reason"),
            step_index=data.get("step_index"),
            step_label=data.get("step_label"),
            evidence_screenshot=data.get("evidence_screenshot"),
            bug_report_id=data.get("bug_report_id"),
            tested_by_id=current_user.id,
            duration_sec=data.get("duration_sec"),
        )
        return jsonify({"success": True, "run": run_data})
    except (LookupError, ValueError) as exc:
        return jsonify({"success": False, "error": str(exc)}), 400


@qa_sandbox_bp.route("/api/qa/runs/<int:run_id>", methods=["DELETE"])
@csrf.exempt
@login_required
def qa_runs_delete(run_id: int):
    _require_qa_api()
    if not can_delete_qa_entities(current_user):
        return jsonify({"success": False, "error": "Удаление прогонов доступно только создателю платформы"}), 403
    remote, bridged = _bridge_or_local("delete_run", {"id": run_id})
    if bridged:
        return jsonify(remote)
    ensure_qa_v333_schema()
    run = db.session.get(QATestRun, run_id)
    if not run:
        return jsonify({"success": False, "error": "Прогон не найден"}), 404
    db.session.delete(run)
    db.session.commit()
    try:
        from app.realtime.events import emit_qa_event
        emit_qa_event("qa.run_deleted", entity_kind="qa_run", entity_id=run_id, payload={"run_id": run_id}, actor_id=current_user.id)
    except Exception:
        pass
    return jsonify({"success": True})


@qa_sandbox_bp.route("/api/qa/bugs", methods=["POST"])
@csrf.exempt
@login_required
def qa_bugs_create_rich():
    _require_qa_api()
    data = request.get_json(silent=True) or {}
    if not data.get("actor_role"):
        data["actor_role"] = str(getattr(current_user, "role", "") or "")
    data["actor_username"] = getattr(current_user, "username", None)
    remote, bridged = _bridge_or_local("create_bug_report", data)
    if bridged:
        if remote.get("success"):
            return jsonify({"success": True, "bug_id": remote.get("id"), "bug": remote.get("bug"), "bridged": True})
        return jsonify(remote), 400
    try:
        br = create_rich_bug_report(data, reporter_id=current_user.id)
        return jsonify({"success": True, "bug_id": br.id, "bug": serialize_bug_report(br, include_screenshot=False), "bridged": False})
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    except Exception as exc:
        db.session.rollback()
        return jsonify({"success": False, "error": "Внутренняя ошибка сервера"}), 500


@qa_sandbox_bp.route("/api/qa/bugs/<int:bug_id>", methods=["GET"])
@login_required
def qa_bugs_detail(bug_id: int):
    _require_qa_api()
    remote, bridged = _bridge_or_local("get_bug_detail", {"id": bug_id})
    if bridged:
        return jsonify(remote)
    ensure_qa_v333_schema()
    br = db.session.get(BugReport, bug_id)
    if not br:
        return jsonify({"success": False, "error": "Баг-репорт не найден"}), 404
    return jsonify({"success": True, "bug": serialize_bug_report(br, include_screenshot=True)})


@qa_sandbox_bp.route("/api/qa/bugs/<int:bug_id>/status", methods=["POST"])
@csrf.exempt
@login_required
def qa_bugs_update_status(bug_id: int):
    _require_qa_api()
    data = request.get_json(silent=True) or {}
    target_status = str(data.get("status") or "NEW").strip().upper()
    level = get_qa_access_level(current_user)
    # Only creator can move bugs into IN_PROGRESS / RETEST with fix_version / fix_commit
    if target_status in {"IN_PROGRESS", "RETEST"} and level != "creator":
        return jsonify({"success": False, "error": "Перевод в работу / на ретест с коммитом фикса доступен только создателю платформы"}), 403
    if level == "none":
        return jsonify({"success": False, "error": "Недостаточно прав"}), 403
    payload = {
        "id": bug_id,
        "status": target_status,
        "fix_version": data.get("fix_version") if level == "creator" else None,
        "fix_commit": data.get("fix_commit") if level == "creator" else None,
        "fix_note": data.get("fix_note") if level == "creator" else None,
        "comment": data.get("comment"),
        "actor_username": getattr(current_user, "username", None),
    }
    remote, bridged = _bridge_or_local("update_bug_status", payload)
    if bridged:
        return jsonify(remote)
    try:
        br = update_bug_lifecycle(
            bug_id,
            status=str(payload["status"]),
            fix_version=payload["fix_version"],
            fix_commit=payload["fix_commit"],
            fix_note=payload["fix_note"],
            comment_text=payload["comment"],
            author_id=current_user.id,
        )
        return jsonify({"success": True, "bug": serialize_bug_report(br, include_screenshot=False)})
    except LookupError:
        return jsonify({"success": False, "error": "Баг-репорт не найден"}), 404


@qa_sandbox_bp.route("/api/qa/bugs/<int:bug_id>", methods=["DELETE"])
@csrf.exempt
@login_required
def qa_bugs_delete(bug_id: int):
    _require_qa_api()
    if not can_delete_qa_entities(current_user):
        return jsonify({"success": False, "error": "Удаление багов доступно только создателю платформы"}), 403
    remote, bridged = _bridge_or_local("delete_bug", {"id": bug_id})
    if bridged:
        return jsonify(remote)
    ensure_qa_v333_schema()
    br = db.session.get(BugReport, bug_id)
    if not br:
        return jsonify({"success": False, "error": "Баг-репорт не найден"}), 404
    db.session.delete(br)
    db.session.commit()
    try:
        from app.realtime.events import emit_qa_event
        emit_qa_event("qa.bug_deleted", entity_kind="qa_bug", entity_id=bug_id, payload={"bug_id": bug_id}, actor_id=current_user.id)
    except Exception:
        pass
    return jsonify({"success": True})


@qa_sandbox_bp.route("/api/qa/bugs/<int:bug_id>/comment", methods=["POST"])
@csrf.exempt
@login_required
def qa_bugs_add_comment(bug_id: int):
    _require_qa_api()
    data = request.get_json(silent=True) or {}
    text = str(data.get("text") or "").strip()
    if not text:
        return jsonify({"success": False, "error": "Комментарий не может быть пустым"}), 400
    remote, bridged = _bridge_or_local("add_bug_comment", {"id": bug_id, "text": text})
    if bridged:
        return jsonify(remote)
    ensure_qa_v333_schema()
    br = db.session.get(BugReport, bug_id)
    if not br:
        return jsonify({"success": False, "error": "Баг-репорт не найден"}), 404
    db.session.add(BugReportComment(bug_report_id=br.id, author_id=current_user.id, text=text[:4000]))
    db.session.commit()
    try:
        from app.realtime.events import emit_qa_event
        emit_qa_event(
            "qa.bug_updated",
            entity_kind="qa_bug",
            entity_id=br.id,
            payload={"bug_id": br.id, "title": br.title, "status": br.status, "comment_preview": text[:180], "actor_username": getattr(current_user, "username", None)},
            actor_id=current_user.id,
        )
    except Exception:
        pass
    return jsonify({"success": True, "bug": serialize_bug_report(br, include_screenshot=False)})


@qa_sandbox_bp.route("/api/qa/bugs/prompt", methods=["POST"])
@qa_sandbox_bp.route("/qa/bugs/export-prompt", methods=["POST"])
@csrf.exempt
@login_required
def qa_bugs_fix_prompt():
    _require_qa_api()
    if not can_export_fix_prompt(current_user):
        return jsonify({"success": False, "error": "Экспорт промпта для фикса доступен только создателю платформы"}), 403
    data = request.get_json(silent=True) or {}
    ids = [int(x) for x in (data.get("ids") or []) if str(x).isdigit()]
    block_ids = [int(x) for x in (data.get("block_ids") or []) if str(x).isdigit()]
    remote, bridged = _bridge_or_local("build_fix_prompt", {"ids": ids, "block_ids": block_ids})
    if bridged:
        return jsonify(remote)
    ensure_qa_v333_schema()
    if ids or block_ids:
        rows = BugReport.query.filter(BugReport.id.in_(ids)).order_by(BugReport.id.desc()).all() if ids else []
        b_rows = QATestRunResult.query.filter(QATestRunResult.id.in_(block_ids)).order_by(QATestRunResult.id.desc()).all() if block_ids else []
    else:
        rows = BugReport.query.filter(BugReport.status.in_(["NEW", "IN_PROGRESS", "REOPENED"])).order_by(BugReport.id.desc()).all()
        b_rows = QATestRunResult.query.filter(QATestRunResult.verdict == "BLOCKED").order_by(QATestRunResult.id.desc()).all()
    ser_bugs = [serialize_bug_report(b, include_screenshot=False) for b in rows]
    ser_blocks = [serialize_block_item(r, include_screenshot=False) for r in b_rows]
    return jsonify({
        "success": True,
        "count": len(ser_bugs) + len(ser_blocks),
        "bug_count": len(ser_bugs),
        "block_count": len(ser_blocks),
        "markdown": build_fix_prompt_markdown(ser_bugs, ser_blocks),
    })


@qa_sandbox_bp.route("/api/qa/blocks/<int:rr_id>", methods=["GET"])
@login_required
def qa_block_detail(rr_id: int):
    _require_qa_api()
    remote, bridged = _bridge_or_local("get_block_detail", {"id": rr_id})
    if bridged:
        return jsonify(remote)
    ensure_qa_v333_schema()
    rr = db.session.get(QATestRunResult, rr_id)
    if not rr:
        return jsonify({"success": False, "error": "Запись блокировки не найдена"}), 404
    return jsonify({"success": True, "block": serialize_block_item(rr, include_screenshot=True)})


@qa_sandbox_bp.route("/api/qa/blocks/<int:rr_id>/resolve", methods=["POST"])
@csrf.exempt
@login_required
def qa_block_resolve(rr_id: int):
    _require_qa_api()
    if get_qa_access_level(current_user) != "creator":
        return jsonify({"success": False, "error": "Снятие блока и отправка на ретест доступны только создателю платформы"}), 403
    data = request.get_json(silent=True) or {}
    payload = {
        "id": rr_id,
        "fix_note": data.get("fix_note"),
        "fix_version": data.get("fix_version") or f"v{get_app_version()}",
        "fix_commit": data.get("fix_commit") or get_git_sha(),
        "target_verdict": data.get("target_verdict") or "PENDING",
        "actor_username": getattr(current_user, "username", None),
    }
    remote, bridged = _bridge_or_local("resolve_block", payload)
    if bridged:
        return jsonify(remote)
    try:
        blk = resolve_block_result(
            rr_id,
            fix_note=payload["fix_note"],
            fix_version=payload["fix_version"],
            fix_commit=payload["fix_commit"],
            target_verdict=str(payload["target_verdict"]),
        )
        return jsonify({"success": True, "block": blk})
    except LookupError:
        return jsonify({"success": False, "error": "Запись блокировки не найдена"}), 404


@qa_sandbox_bp.route("/api/qa/bot/ping", methods=["POST"])
@csrf.exempt
@login_required
def qa_bot_ping_endpoint():
    """Creator-only test-ping to verify live @boostudy_bot delivery to QA team members."""
    _require_qa_api()
    if get_qa_access_level(current_user) != "creator":
        return jsonify({"ok": False, "error": "Проверка связи QA-бота доступна только создателю платформы"}), 403
    data = request.get_json(silent=True) or {}
    target_user_id = data.get("user_id")
    if not target_user_id:
        return jsonify({"ok": False, "error": "Не указан получатель (user_id)"}), 400
    try:
        from app.qa.bot_service import send_qa_bot_ping
        res = send_qa_bot_ping(int(target_user_id), actor_id=current_user.id)
        return jsonify(res), (200 if res.get("ok") else 400)
    except Exception as exc:
        logger.error("qa_bot_ping error: %s", exc, exc_info=True)
        return jsonify({"ok": False, "error": "Внутренняя ошибка сервера"}), 500


@qa_sandbox_bp.route("/api/qa/catalog/sync", methods=["POST"])
@csrf.exempt
@login_required
def qa_catalog_sync_endpoint():
    _require_qa_api()
    if get_qa_access_level(current_user) != "creator":
        return jsonify({"success": False, "error": "Синхронизация каталога доступна только создателю платформы"}), 403
    remote, bridged = _bridge_or_local("sync_catalog", {})
    if bridged:
        return jsonify(remote)
    try:
        from app.qa.catalog_sync import sync_qa_catalog
        res = sync_qa_catalog(archive_legacy=True)
        try:
            from app.realtime.events import emit_qa_event
            emit_qa_event("qa.catalog_synced", entity_kind="qa_catalog", payload={"synced": res.get("total") or res.get("synced")}, actor_id=current_user.id)
        except Exception:
            pass
        return jsonify({"success": True, **res})
    except Exception as exc:
        db.session.rollback()
        logger.error("qa_catalog_sync error: %s", exc, exc_info=True)
        return jsonify({"success": False, "error": "Внутренняя ошибка сервера"}), 500


@qa_sandbox_bp.route("/api/qa/hud/switch-role", methods=["POST"])
@csrf.exempt
@login_required
def qa_hud_switch_role():
    """1-click role OR exact sandbox_profile switch directly from QA Runner HUD (Sandbox only)."""
    _require_sandbox_god()
    data = request.get_json(silent=True) or {}
    explicit_username = str(data.get("username") or data.get("sandbox_profile") or "").strip()
    role = str(data.get("role") or "").strip().lower()
    next_url = str(data.get("next") or "/").strip()
    if not next_url.startswith("/"):
        next_url = "/"
    role_map = {
        "student": "sb_student_1",
        "tutor": "sb_teacher_1",
        "teacher": "sb_teacher_1",
        "parent": "sb_parent_1",
        "pending": "sb_pending_1",
        "admin": "sb_admin_1",
        "chief_admin": "sb_admin_1",
        "tester": "sb_admin_2",
        "chief_tester": "sb_admin_1",
        "creator": "creator",
    }
    target = User.query.filter_by(username=explicit_username).first() if explicit_username else None
    if not target and role:
        target_uname = role_map.get(role)
        target = User.query.filter_by(username=target_uname).first() if target_uname else None
        if not target:
            target = User.query.filter_by(role=role).order_by(User.id.asc()).first()
    if not target:
        return jsonify({"success": False, "error": f"Пользователь ({explicit_username or role}) не найден"}), 404
    if not session.get("impersonator_id"):
        session["impersonator_id"] = current_user.id
    session["is_impersonating"] = True
    session["admin_impersonation_target_id"] = target.id
    login_user(target, remember=False)
    return jsonify({"success": True, "username": target.username, "role": target.role, "full_name": getattr(target, "full_name", None) or target.username, "redirect": next_url})


@qa_sandbox_bp.route("/api/qa/hud/test-case/<int:tc_id>", methods=["GET"])
@login_required
def qa_hud_test_case(tc_id: int):
    _require_qa_api()
    if is_sandbox_mode():
        remote = bridge_call("GET", "/internal/qa-bridge/data", timeout=8)
        if remote and remote.get("success"):
            for tc in remote.get("test_cases", []):
                if int(tc.get("id") or 0) == tc_id:
                    return jsonify({"success": True, "test_case": tc})
    ensure_qa_v333_schema()
    tc = db.session.get(TestCase, tc_id)
    if not tc:
        return jsonify({"success": False, "error": "Тест-кейс не найден"}), 404
    return jsonify({"success": True, "test_case": serialize_test_case(tc)})
