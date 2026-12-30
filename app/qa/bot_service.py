"""QA Platform v3.35.0 <-> @boostudy_bot bidirectional notification & command service.

Strictly isolated to QA team roles (`creator`, `chief_admin`, `admin`, `chief_tester`, `tester`)
and callback prefix `qa:` / command `/qa`. Contains 0 raw emojis.
"""
from __future__ import annotations

import html
import logging
import os
import time
from typing import Any

from core.db_models import (
    BugReport,
    BugReportComment,
    QATestRun,
    QATestRunResult,
    TestCase,
    User,
    UserProfile,
    UserRole,
    db,
    moscow_now,
)
from app.qa.sandbox_mode import get_app_version, is_sandbox_mode

logger = logging.getLogger(__name__)

QA_BOT_ROLES = frozenset({"creator", "chief_admin", "admin", "chief_tester", "tester"})
QA_RETEST_ROLES = frozenset({"creator", "chief_admin", "admin", "chief_tester"})
QA_TEAM_STATUS_ROLES = ("creator", "chief_admin", "admin", "chief_tester")

ROLE_LABELS_RU: dict[str, str] = {
    "creator": "Создатель",
    "chief_admin": "Главный админ",
    "admin": "Администратор",
    "chief_tester": "Главный тестировщик",
    "tester": "Тестировщик",
}

SCOPE_LABELS_RU: dict[str, str] = {
    "smoke_p0": "Smoke P0",
    "modules": "По модулям",
    "problematic": "Проблемные и ретест",
    "all": "Полный регресс",
}


def _prod_base_url() -> str:
    return (os.environ.get("PROD_PUBLIC_URL") or "https://boostudy.ru").rstrip("/")


def _sandbox_base_url() -> str:
    return (os.environ.get("SANDBOX_PUBLIC_URL") or "https://sandbox.boostudy.ru").rstrip("/")


def _escape(val: Any, max_len: int = 240) -> str:
    s = str(val or "").strip()
    if len(s) > max_len:
        s = s[: max_len - 1] + "…"
    return html.escape(s, quote=True)


def _user_roles(user: User | None) -> set[str]:
    if not user:
        return set()
    roles: set[str] = set()
    primary = str(getattr(user, "role", "") or "").strip().lower()
    if primary:
        roles.add(primary)
    try:
        for row in UserRole.query.filter_by(user_id=user.id).all():
            r = str(row.role or "").strip().lower()
            if r:
                roles.add(r)
    except Exception:
        pass
    return roles


def _user_display_name(user: User | None, fallback: str = "Пользователь") -> str:
    if not user:
        return fallback
    name = (getattr(user, "full_name", None) or "").strip()
    if name:
        return name
    uname = (getattr(user, "username", None) or "").strip()
    return f"@{uname}" if uname else f"#{user.id}"


def _resolve_actor_label(actor_id: int | None = None, actor_username: str | None = None, fallback: str = "Команда QA") -> str:
    if actor_id:
        u = db.session.get(User, int(actor_id))
        if u:
            return _user_display_name(u, fallback)
    if actor_username:
        clean = str(actor_username).strip().lstrip("@")
        if clean:
            u = User.query.filter_by(username=clean).first()
            if u:
                return _user_display_name(u, f"@{clean}")
            return f"@{clean}"
    return fallback


def _get_bug_notify_severities() -> set[str] | None:
    """Return allowed severities set for instant creator notifications, or None for ALL."""
    raw = (os.environ.get("QA_TG_BUG_SEVERITIES") or "CRITICAL,HIGH").strip().upper()
    if raw in {"ALL", "*"}:
        return None
    items = {x.strip() for x in raw.split(",") if x.strip()}
    return items or {"CRITICAL", "HIGH"}


def _get_retest_recipient_roles() -> set[str]:
    raw = (os.environ.get("QA_TG_RETEST_ROLES") or "chief_admin").strip().lower()
    roles = {x.strip() for x in raw.split(",") if x.strip()}
    return roles or {"chief_admin"}


def _user_has_linked_chat(user: User) -> tuple[bool, int | None, UserProfile | None]:
    profile = UserProfile.query.filter_by(user_id=user.id).first()
    chat_id = getattr(profile, "telegram_chat_id", None) if profile else None
    if not chat_id:
        chat_id = getattr(user, "telegram_chat_id", None)
    if not chat_id:
        return False, None, profile
    if profile and getattr(profile, "telegram_notifications_enabled", True) is False:
        return False, int(chat_id), profile
    if profile and getattr(profile, "telegram_blocked_at", None) is not None:
        return False, int(chat_id), profile
    return True, int(chat_id), profile


def _qa_recipients_for_roles(
    roles: set[str] | list[str] | tuple[str, ...],
    *,
    exclude_user_id: int | None = None,
    exclude_username: str | None = None,
) -> list[tuple[User, int]]:
    target_roles = {str(r).strip().lower() for r in roles if str(r).strip()}
    if not target_roles:
        return []
    excl_uname = str(exclude_username or "").strip().lstrip("@").lower() or None
    role_user_ids = {
        int(row.user_id)
        for row in UserRole.query.filter(UserRole.role.in_(list(target_roles))).all()
    }
    candidates = (
        User.query.filter(
            User.is_active.is_(True),
            (User.role.in_(list(target_roles))) | (User.id.in_(list(role_user_ids)) if role_user_ids else False),
        )
        .order_by(User.id.asc())
        .all()
    )
    out: list[tuple[User, int]] = []
    seen_chats: set[int] = set()
    for u in candidates:
        if exclude_user_id is not None and int(u.id) == int(exclude_user_id):
            continue
        if excl_uname and str(u.username or "").strip().lower() == excl_uname:
            continue
        ok, chat_id, _prof = _user_has_linked_chat(u)
        if not ok or not chat_id or chat_id in seen_chats:
            continue
        seen_chats.add(chat_id)
        out.append((u, chat_id))
    return out


def _dispatch_qa_notification(
    *,
    recipients: list[tuple[User, int]],
    kind: str,
    title: str,
    body: str = "",
    link_url: str | None = None,
    meta: dict[str, Any] | None = None,
    reply_markup: dict | None = None,
    dedupe_scope: str | None = None,
    deliver_immediately: bool = False,
) -> int:
    if not recipients:
        return 0
    from app.telegram.delivery import deliver_one, enqueue_delivery
    from app.telegram.notification_templates import render_telegram_notification

    sent_count = 0
    for user, chat_id in recipients:
        try:
            full_meta = dict(meta or {})
            full_meta["recipient_role"] = str(getattr(user, "role", "") or "admin").lower()
            if reply_markup:
                full_meta["reply_markup"] = reply_markup
            html_text, rendered_markup = render_telegram_notification(
                user_id=user.id,
                kind=kind,
                title=title,
                body=body,
                link_url=link_url,
                meta=full_meta,
            )
            final_markup = reply_markup if reply_markup is not None else rendered_markup
            dedupe_key = f"qa:{kind}:{dedupe_scope}:u{user.id}" if dedupe_scope else None
            row = enqueue_delivery(
                user.id,
                html_text,
                kind=kind,
                priority="urgent",
                dedupe_key=dedupe_key,
                reply_markup=final_markup,
                meta={"recipient_role": full_meta["recipient_role"], "qa_event": kind},
            )
            # Ensure delivery row carries chat_id even when linked via legacy User.telegram_chat_id
            if row and not getattr(row, "telegram_chat_id", None) and chat_id:
                row.telegram_chat_id = int(chat_id)
            db.session.commit()
            if deliver_immediately and row and not is_sandbox_mode() and getattr(row, "status", None) in ("pending", "retry"):
                row.status = "processing"
                row.processing_started_at = moscow_now()
                db.session.commit()
                try:
                    deliver_one(row.delivery_id)
                except Exception as exc:
                    logger.warning("qa immediate delivery failed delivery_id=%s err=%s", row.delivery_id, exc)
            sent_count += 1
        except Exception as exc:
            db.session.rollback()
            logger.warning("qa notify failed kind=%s user_id=%s err=%s", kind, user.id, exc)
    return sent_count


def _bug_in_progress_markup(bug_id: int) -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "Взять в работу", "callback_data": f"qa:bug:in_progress:{bug_id}"},
                {"text": "Открыть в QA Center", "url": f"{_prod_base_url()}/admin/testers?tab=dev&bug={bug_id}"},
            ]
        ]
    }


def _bug_retest_markup(bug_id: int) -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "Фикс подтверждён", "callback_data": f"qa:bug:verify:{bug_id}"},
                {"text": "Вернуть в доработку", "callback_data": f"qa:bug:reopen:{bug_id}"},
            ],
            [
                {"text": "Открыть в Sandbox", "url": f"{_sandbox_base_url()}/qa"},
            ],
        ]
    }


def _block_created_markup(rr_id: int, run_id: int) -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "Взять в работу", "callback_data": f"qa:block:in_progress:{rr_id}"},
                {"text": "Открыть прогон", "url": f"{_prod_base_url()}/admin/testers?tab=runs&run={run_id}"},
            ]
        ]
    }


def _block_retest_markup(rr_id: int) -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "Фикс подтверждён", "callback_data": f"qa:block:verify:{rr_id}"},
                {"text": "Вернуть в доработку", "callback_data": f"qa:block:reopen:{rr_id}"},
            ],
            [
                {"text": "Открыть в Sandbox", "url": f"{_sandbox_base_url()}/qa"},
            ],
        ]
    }


def notify_qa_bug_created(
    br: BugReport,
    *,
    actor_id: int | None = None,
    actor_username: str | None = None,
) -> int:
    sev = str(br.severity or "MEDIUM").upper()
    allowed = _get_bug_notify_severities()
    if allowed is not None and sev not in allowed:
        return 0
    recipients = _qa_recipients_for_roles(
        {"creator"},
        exclude_user_id=actor_id or br.reporter_id,
        exclude_username=actor_username,
    )
    if not recipients:
        return 0
    case_parts: list[str] = []
    if br.test_case_id:
        tc = db.session.get(TestCase, br.test_case_id)
        case_parts.append(f"#{br.test_case_id} {tc.title}" if tc else f"#{br.test_case_id}")
    if br.step_failed:
        case_parts.append(br.step_failed)
    elif br.step_index is not None:
        case_parts.append(f"Шаг {br.step_index + 1}")
    actor_name = _resolve_actor_label(actor_id or br.reporter_id, actor_username, "Тестировщик")
    return _dispatch_qa_notification(
        recipients=recipients,
        kind="qa_bug_created",
        title=f"Баг #{br.id}: {br.title}",
        link_url=f"{_prod_base_url()}/admin/testers?tab=dev&bug={br.id}",
        meta={
            "bug_id": br.id,
            "severity": sev,
            "module": br.module or "Общее",
            "bug_title": br.title,
            "case_ref": " · ".join(case_parts),
            "actor_name": actor_name,
            "page_url": br.page_url or "",
        },
        reply_markup=_bug_in_progress_markup(br.id),
        dedupe_scope=f"bug:{br.id}:created",
    )


def notify_qa_block_created(
    rr: QATestRunResult,
    run: QATestRun | None,
    tc: TestCase | None,
    *,
    actor_id: int | None = None,
    actor_username: str | None = None,
) -> int:
    recipients = _qa_recipients_for_roles(
        {"creator"},
        exclude_user_id=actor_id or rr.tested_by_id,
        exclude_username=actor_username,
    )
    if not recipients:
        return 0
    step_label = (rr.step_label or "").strip()
    if not step_label and rr.step_index is not None:
        step_label = f"Шаг {rr.step_index + 1}"
    actor_name = _resolve_actor_label(actor_id or rr.tested_by_id, actor_username, "Тестировщик")
    return _dispatch_qa_notification(
        recipients=recipients,
        kind="qa_block_created",
        title=f"BLOCK #{rr.id}",
        link_url=f"{_prod_base_url()}/admin/testers?tab=runs&run={rr.test_run_id}",
        meta={
            "rr_id": rr.id,
            "run_title": run.title if run else f"Прогон #{rr.test_run_id}",
            "case_title": f"#{tc.id} {tc.title}" if tc else f"Кейс #{rr.test_case_id}",
            "step_label": step_label or "—",
            "reason": rr.reason or rr.notes or "Причина не указана",
            "actor_name": actor_name,
        },
        reply_markup=_block_created_markup(rr.id, rr.test_run_id),
        dedupe_scope=f"blk:{rr.id}:created:{int(time.time() // 5)}",
    )


def notify_qa_bug_retest_requested(
    br: BugReport,
    *,
    actor_id: int | None = None,
    actor_username: str | None = None,
) -> int:
    recipients = _qa_recipients_for_roles(
        _get_retest_recipient_roles(),
        exclude_user_id=actor_id,
        exclude_username=actor_username,
    )
    if not recipients:
        return 0
    actor_name = _resolve_actor_label(actor_id, actor_username, "Создатель")
    return _dispatch_qa_notification(
        recipients=recipients,
        kind="qa_retest_requested",
        title=f"Баг #{br.id} отправлен на ретест",
        link_url=f"{_sandbox_base_url()}/qa",
        meta={
            "entity_label": f"Баг #{br.id}: {br.title}",
            "fix_version": br.fix_version or "",
            "fix_note": br.fix_note or "Готово к повторной проверке.",
            "actor_name": actor_name,
        },
        reply_markup=_bug_retest_markup(br.id),
        dedupe_scope=f"bug:{br.id}:retest:{int(time.time() // 2)}",
    )


def notify_qa_block_retest_requested(
    rr: QATestRunResult,
    run: QATestRun | None,
    tc: TestCase | None,
    *,
    fix_version: str | None = None,
    fix_note: str | None = None,
    actor_id: int | None = None,
    actor_username: str | None = None,
) -> int:
    recipients = _qa_recipients_for_roles(
        _get_retest_recipient_roles(),
        exclude_user_id=actor_id,
        exclude_username=actor_username,
    )
    if not recipients:
        return 0
    actor_name = _resolve_actor_label(actor_id, actor_username, "Создатель")
    case_label = f"#{tc.id} {tc.title}" if tc else f"Кейс #{rr.test_case_id}"
    return _dispatch_qa_notification(
        recipients=recipients,
        kind="qa_retest_requested",
        title=f"Блок #{rr.id} снят · На ретест",
        link_url=f"{_sandbox_base_url()}/qa",
        meta={
            "entity_label": f"BLOCK #{rr.id} ({case_label})",
            "fix_version": fix_version or "",
            "fix_note": fix_note or "Блокировка снята, кейс готов к повторной проверке.",
            "actor_name": actor_name,
        },
        reply_markup=_block_retest_markup(rr.id),
        dedupe_scope=f"blk:{rr.id}:retest:{int(time.time() // 2)}",
    )


def notify_qa_bug_retest_result(
    br: BugReport,
    *,
    outcome: str,
    comment_text: str | None = None,
    actor_id: int | None = None,
    actor_username: str | None = None,
) -> int:
    recipients = _qa_recipients_for_roles(
        {"creator"},
        exclude_user_id=actor_id,
        exclude_username=actor_username,
    )
    if not recipients:
        return 0
    is_verified = outcome.lower() == "verified"
    actor_name = _resolve_actor_label(actor_id, actor_username, "Главный админ")
    kind = "qa_retest_verified" if is_verified else "qa_retest_reopened"
    markup = (
        {"inline_keyboard": [[{"text": "Открыть в QA Center", "url": f"{_prod_base_url()}/admin/testers?tab=dev&bug={br.id}"}]]}
        if is_verified
        else _bug_in_progress_markup(br.id)
    )
    return _dispatch_qa_notification(
        recipients=recipients,
        kind=kind,
        title=f"Баг #{br.id}: {br.title}",
        link_url=f"{_prod_base_url()}/admin/testers?tab=dev&bug={br.id}",
        meta={
            "entity_label": f"Баг #{br.id}: {br.title}",
            "actor_name": actor_name,
            "comment": comment_text or "",
        },
        reply_markup=markup,
        dedupe_scope=f"bug:{br.id}:{outcome}:{int(time.time() // 2)}",
    )


def notify_qa_block_retest_result(
    rr: QATestRunResult,
    run: QATestRun | None,
    tc: TestCase | None,
    *,
    outcome: str,
    comment_text: str | None = None,
    actor_id: int | None = None,
    actor_username: str | None = None,
) -> int:
    recipients = _qa_recipients_for_roles(
        {"creator"},
        exclude_user_id=actor_id,
        exclude_username=actor_username,
    )
    if not recipients:
        return 0
    is_verified = outcome.lower() == "verified"
    actor_name = _resolve_actor_label(actor_id, actor_username, "Главный админ")
    case_label = f"#{tc.id} {tc.title}" if tc else f"Кейс #{rr.test_case_id}"
    kind = "qa_retest_verified" if is_verified else "qa_retest_reopened"
    markup = (
        {"inline_keyboard": [[{"text": "Открыть прогон", "url": f"{_prod_base_url()}/admin/testers?tab=runs&run={rr.test_run_id}"}]]}
        if is_verified
        else _block_created_markup(rr.id, rr.test_run_id)
    )
    return _dispatch_qa_notification(
        recipients=recipients,
        kind=kind,
        title=f"BLOCK #{rr.id}",
        link_url=f"{_prod_base_url()}/admin/testers?tab=runs&run={rr.test_run_id}",
        meta={
            "entity_label": f"BLOCK #{rr.id} ({case_label})",
            "actor_name": actor_name,
            "comment": comment_text or "",
        },
        reply_markup=markup,
        dedupe_scope=f"blk:{rr.id}:{outcome}:{int(time.time() // 2)}",
    )


def notify_qa_run_created(
    run: QATestRun,
    case_count: int,
    *,
    actor_id: int | None = None,
    actor_username: str | None = None,
) -> int:
    recipients = _qa_recipients_for_roles(
        _get_retest_recipient_roles(),
        exclude_user_id=actor_id or run.created_by_id,
        exclude_username=actor_username,
    )
    if not recipients:
        return 0
    actor_name = _resolve_actor_label(actor_id or run.created_by_id, actor_username, "Создатель")
    scope_label = SCOPE_LABELS_RU.get(str(run.scope or "all").lower(), "Прогон")
    return _dispatch_qa_notification(
        recipients=recipients,
        kind="qa_run_created",
        title=run.title,
        link_url=f"{_sandbox_base_url()}/qa?run={run.id}",
        meta={
            "run_title": run.title,
            "app_version": run.app_version or get_app_version(),
            "scope_label": scope_label,
            "case_count": case_count,
            "actor_name": actor_name,
        },
        reply_markup={
            "inline_keyboard": [
                [{"text": "Начать прогон в HUD", "url": f"{_sandbox_base_url()}/qa?run={run.id}"}]
            ]
        },
        dedupe_scope=f"run:{run.id}:created",
    )


def get_qa_team_telegram_status() -> list[dict[str, Any]]:
    """Return connection status of creator / chief_admin / admin / chief_tester accounts."""
    role_order = {r: idx for idx, r in enumerate(QA_TEAM_STATUS_ROLES)}
    role_user_ids = {
        int(row.user_id)
        for row in UserRole.query.filter(UserRole.role.in_(list(QA_TEAM_STATUS_ROLES))).all()
    }
    users = (
        User.query.filter(
            (User.role.in_(list(QA_TEAM_STATUS_ROLES)))
            | (User.id.in_(list(role_user_ids)) if role_user_ids else False)
        )
        .order_by(User.id.asc())
        .all()
    )
    result: list[dict[str, Any]] = []
    for u in users:
        role = str(getattr(u, "role", "") or "").strip().lower()
        if role not in QA_TEAM_STATUS_ROLES:
            u_roles = _user_roles(u) & set(QA_TEAM_STATUS_ROLES)
            if not u_roles:
                continue
            role = sorted(u_roles, key=lambda r: role_order.get(r, 99))[0]
        ok, chat_id, profile = _user_has_linked_chat(u)
        tg_username = (getattr(profile, "telegram_id", None) or "").strip().lstrip("@") if profile else ""
        blocked = bool(profile and getattr(profile, "telegram_blocked_at", None) is not None)
        notif_enabled = bool(getattr(profile, "telegram_notifications_enabled", True)) if profile else True
        result.append({
            "user_id": u.id,
            "username": u.username,
            "full_name": _user_display_name(u, u.username),
            "role": role,
            "role_label": ROLE_LABELS_RU.get(role, role),
            "is_active": bool(u.is_active),
            "linked": bool(chat_id),
            "ready": bool(ok and u.is_active),
            "chat_id": chat_id,
            "tg_username": tg_username,
            "notifications_enabled": notif_enabled,
            "blocked": blocked,
        })
    result.sort(key=lambda item: (role_order.get(item["role"], 99), item["user_id"]))
    return result


def send_qa_bot_ping(target_user_id: int, *, actor_id: int | None = None) -> dict[str, Any]:
    """Explicit test-ping from QA Center to verify live @boostudy_bot delivery (bypasses self-skip)."""
    target = db.session.get(User, int(target_user_id))
    if not target:
        return {"ok": False, "error": "Пользователь не найден"}
    if not target.is_active:
        return {"ok": False, "error": "Пользователь заблокирован"}
    ok, chat_id, _prof = _user_has_linked_chat(target)
    if not ok or not chat_id:
        return {"ok": False, "error": "У пользователя не привязан Telegram Chat ID или отключены уведомления"}
    actor_name = _resolve_actor_label(actor_id, fallback="Создатель")
    sent = _dispatch_qa_notification(
        recipients=[(target, chat_id)],
        kind="qa_ping",
        title="Проверка связи QA-бота",
        meta={"actor_name": actor_name, "app_version": get_app_version()},
        reply_markup={"inline_keyboard": [[{"text": "Открыть /qa", "callback_data": "qa:menu:refresh"}]]},
        dedupe_scope=f"ping:{target.id}:{time.time_ns()}",
        deliver_immediately=True,
    )
    if sent > 0:
        return {
            "ok": True,
            "target_user_id": target.id,
            "target_name": _user_display_name(target, target.username),
            "sandbox_intercepted": is_sandbox_mode(),
            "message": (
                "Тест-пинг перехвачен в песочнице (sandbox_tg_outbox)"
                if is_sandbox_mode()
                else f"Тест-пинг отправлен в @boostudy_bot для {_user_display_name(target, target.username)}"
            ),
        }
    return {"ok": False, "error": "Не удалось поставить тест-пинг в очередь отправки"}


# ---------------------------------------------------------------------------
# /qa command & qa:* inline callback handlers (pure sync core + async wrapper)
# ---------------------------------------------------------------------------

def _qa_summary_stats() -> dict[str, Any]:
    open_statuses = ("NEW", "IN_PROGRESS", "RETEST", "REOPENED", "OPEN")
    all_bugs = BugReport.query.all()
    open_bugs = [b for b in all_bugs if str(b.status or "").upper() in open_statuses]
    crit_high = [b for b in open_bugs if str(b.severity or "").upper() in {"CRITICAL", "BLOCKER", "HIGH", "MAJOR"}]
    retest_bugs = [b for b in all_bugs if str(b.status or "").upper() == "RETEST"]
    active_blocks = QATestRunResult.query.filter_by(verdict="BLOCKED").count()

    latest_runs = QATestRun.query.order_by(QATestRun.id.desc()).limit(3).all()
    run_lines: list[str] = []
    for run in latest_runs:
        results = list(run.results or [])
        total = len(results)
        done = sum(1 for r in results if str(r.verdict or "").upper() not in ("PENDING", ""))
        pct = int(round((done / total) * 100)) if total else 0
        run_lines.append(f"• #{run.id} {_escape(run.title, 60)} — {done}/{total} ({pct}%)")

    return {
        "version": get_app_version(),
        "open_total": len(open_bugs),
        "crit_high": len(crit_high),
        "retest_count": len(retest_bugs),
        "active_blocks": active_blocks,
        "run_lines": run_lines,
        "latest_runs": latest_runs,
    }


def build_qa_command_response(user: User | None) -> tuple[str, dict | None]:
    """Build `/qa` response tailored strictly to caller's role (no data leakage)."""
    roles = _user_roles(user)
    if not user or not user.is_active or not (roles & QA_BOT_ROLES):
        return "Раздел доступен только команде QA.", None

    s = _qa_summary_stats()
    ver = _escape(s["version"])

    if "creator" in roles:
        lines = [
            "<b>QA · Центр релизов</b>",
            f"<b>Версия:</b> <code>v{ver}</code>",
            "",
            f"• Открытых багов: <b>{s['open_total']}</b> (крит/выс: <b>{s['crit_high']}</b>)",
            f"• Активных BLOCK: <b>{s['active_blocks']}</b>",
            f"• На ретесте у QA: <b>{s['retest_count']}</b>",
        ]
        if s["run_lines"]:
            lines.extend(["", "<b>Последние прогоны:</b>", *s["run_lines"]])
        markup = {
            "inline_keyboard": [
                [
                    {"text": "Список на фикс", "callback_data": "qa:menu:fix_list"},
                    {"text": "Обновить", "callback_data": "qa:menu:refresh"},
                ],
                [
                    {"text": "Открыть QA Center", "url": f"{_prod_base_url()}/admin/testers"},
                ],
            ]
        }
        return "\n".join(lines), markup

    if roles & {"chief_admin", "admin", "chief_tester"}:
        lines = [
            "<b>QA · Пульт руководителя QA</b>",
            f"<b>Версия:</b> <code>v{ver}</code>",
            "",
            f"• Ждут ретеста сейчас: <b>{s['retest_count']}</b>",
            f"• Активных BLOCK: <b>{s['active_blocks']}</b>",
            f"• Открытых багов (всего): <b>{s['open_total']}</b>",
        ]
        if s["run_lines"]:
            lines.extend(["", "<b>Активные прогоны:</b>", *s["run_lines"]])
        markup = {
            "inline_keyboard": [
                [
                    {"text": "Очередь ретеста", "callback_data": "qa:menu:retest_queue"},
                    {"text": "Обновить", "callback_data": "qa:menu:refresh"},
                ],
                [
                    {"text": "Открыть Sandbox", "url": f"{_sandbox_base_url()}/qa"},
                ],
            ]
        }
        return "\n".join(lines), markup

    # tester
    lines = [
        "<b>QA · Рабочее место тестировщика</b>",
        f"<b>Версия:</b> <code>v{ver}</code>",
    ]
    if s["run_lines"]:
        lines.extend(["", "<b>Активные прогоны:</b>", *s["run_lines"]])
    else:
        lines.append("\nАктивных прогонов пока нет.")
    markup = {
        "inline_keyboard": [
            [{"text": "Открыть Sandbox", "url": f"{_sandbox_base_url()}/qa"}],
            [{"text": "Обновить", "callback_data": "qa:menu:refresh"}],
        ]
    }
    return "\n".join(lines), markup


def handle_qa_callback_sync(user: User | None, callback_data: str) -> dict[str, Any]:
    """Process `qa:*` inline callback synchronously with strict DB RBAC checks."""
    roles = _user_roles(user)
    if not user or not user.is_active or not (roles & QA_BOT_ROLES):
        return {"ok": False, "alert": "Недостаточно прав", "show_alert": True, "edit_message": False}

    parts = str(callback_data or "").strip().split(":")
    if len(parts) < 3 or parts[0] != "qa":
        return {"ok": False, "alert": "Некорректная команда", "show_alert": True, "edit_message": False}

    area, action = parts[1], parts[2]
    actor_name = _user_display_name(user)

    # Menu actions
    if area == "menu":
        if action == "refresh":
            text, markup = build_qa_command_response(user)
            return {"ok": True, "alert": "Сводка обновлена", "show_alert": False, "edit_message": True, "text": text, "reply_markup": markup}

        if action == "retest_queue":
            if not (roles & QA_RETEST_ROLES):
                return {"ok": False, "alert": "Недостаточно прав", "show_alert": True, "edit_message": False}
            retest_bugs = (
                BugReport.query.filter_by(status="RETEST")
                .order_by(BugReport.updated_at.desc(), BugReport.id.desc())
                .limit(5)
                .all()
            )
            if not retest_bugs:
                text = "<b>QA · Очередь ретеста</b>\n\nСейчас нет багов, ожидающих ретеста."
                markup = {"inline_keyboard": [[{"text": "Назад к сводке", "callback_data": "qa:menu:refresh"}]]}
                return {"ok": True, "alert": "Очередь пуста", "show_alert": False, "edit_message": True, "text": text, "reply_markup": markup}
            lines = ["<b>QA · Очередь ретеста (последние 5)</b>", ""]
            kb: list[list[dict]] = []
            for br in retest_bugs:
                fv = f" ({_escape(br.fix_version, 32)})" if br.fix_version else ""
                lines.append(f"• <b>#{br.id}</b> [{_escape(br.severity, 16)}] {_escape(br.title, 90)}{fv}")
                if br.fix_note:
                    lines.append(f"  <i>Что исправлено:</i> {_escape(br.fix_note, 140)}")
                kb.append([
                    {"text": f"Подтвердить #{br.id}", "callback_data": f"qa:bug:verify:{br.id}"},
                    {"text": f"Вернуть #{br.id}", "callback_data": f"qa:bug:reopen:{br.id}"},
                ])
            kb.append([{"text": "Назад к сводке", "callback_data": "qa:menu:refresh"}])
            return {"ok": True, "alert": "Очередь ретеста загружена", "show_alert": False, "edit_message": True, "text": "\n".join(lines), "reply_markup": {"inline_keyboard": kb}}

        if action == "fix_list":
            if "creator" not in roles:
                return {"ok": False, "alert": "Доступно только создателю", "show_alert": True, "edit_message": False}
            bugs = (
                BugReport.query.filter(
                    BugReport.status.in_(["NEW", "REOPENED", "OPEN"]),
                    BugReport.severity.in_(["CRITICAL", "HIGH", "blocker", "critical", "high", "major"]),
                )
                .order_by(BugReport.id.desc())
                .limit(5)
                .all()
            )
            if not bugs:
                text = "<b>QA · Список на фикс</b>\n\nОткрытых CRITICAL/HIGH багов нет."
                markup = {"inline_keyboard": [[{"text": "Назад к сводке", "callback_data": "qa:menu:refresh"}]]}
                return {"ok": True, "alert": "Список пуст", "show_alert": False, "edit_message": True, "text": text, "reply_markup": markup}
            lines = ["<b>QA · Крит/выс баги на фикс (последние 5)</b>", ""]
            kb = []
            for br in bugs:
                lines.append(f"• <b>#{br.id}</b> [{_escape(br.severity, 16)}] {_escape(br.title, 100)}")
                kb.append([{"text": f"В работу #{br.id}", "callback_data": f"qa:bug:in_progress:{br.id}"}])
            kb.append([{"text": "Назад к сводке", "callback_data": "qa:menu:refresh"}])
            return {"ok": True, "alert": "Список загружен", "show_alert": False, "edit_message": True, "text": "\n".join(lines), "reply_markup": {"inline_keyboard": kb}}

        return {"ok": False, "alert": "Неизвестное действие", "show_alert": True, "edit_message": False}

    if len(parts) < 4:
        return {"ok": False, "alert": "Некорректный ID", "show_alert": True, "edit_message": False}
    try:
        entity_id = int(parts[3])
    except ValueError:
        return {"ok": False, "alert": "Некорректный ID", "show_alert": True, "edit_message": False}

    from app.qa.platform_service import record_run_result, update_bug_lifecycle

    # Bug actions
    if area == "bug":
        br = db.session.get(BugReport, entity_id)
        if not br:
            return {"ok": False, "alert": f"Баг #{entity_id} не найден", "show_alert": True, "edit_message": False}

        if action == "in_progress":
            if "creator" not in roles:
                return {"ok": False, "alert": "Недостаточно прав", "show_alert": True, "edit_message": False}
            br = update_bug_lifecycle(
                entity_id,
                status="IN_PROGRESS",
                comment_text="Взято в работу из Telegram-бота",
                author_id=user.id,
                notify_tg=False,
            )
            text = (
                f"<b>QA · Баг #{br.id}</b>\n"
                f"<b>Статус:</b> В работе\n"
                f"<b>Суть:</b> {_escape(br.title, 200)}\n"
                f"<b>Взял(а):</b> {_escape(actor_name, 80)}"
            )
            markup = {"inline_keyboard": [[{"text": "Открыть в QA Center", "url": f"{_prod_base_url()}/admin/testers?tab=dev&bug={br.id}"}]]}
            return {"ok": True, "alert": f"Баг #{br.id}: В работе", "show_alert": False, "edit_message": True, "text": text, "reply_markup": markup}

        if action == "verify":
            if not (roles & QA_RETEST_ROLES):
                return {"ok": False, "alert": "Недостаточно прав", "show_alert": True, "edit_message": False}
            br = update_bug_lifecycle(
                entity_id,
                status="VERIFIED",
                comment_text="Фикс подтверждён из Telegram-бота",
                author_id=user.id,
                notify_tg=True,
                actor_username=user.username,
            )
            text = (
                f"<b>QA · Баг #{br.id}</b>\n"
                f"<b>Статус:</b> Фикс подтверждён\n"
                f"<b>Суть:</b> {_escape(br.title, 200)}\n"
                f"<b>Проверил(а):</b> {_escape(actor_name, 80)}"
            )
            markup = {"inline_keyboard": [[{"text": "Открыть в Sandbox", "url": f"{_sandbox_base_url()}/qa"}]]}
            return {"ok": True, "alert": f"Фикс подтверждён (#{br.id})", "show_alert": False, "edit_message": True, "text": text, "reply_markup": markup}

        if action == "reopen":
            if not (roles & QA_RETEST_ROLES):
                return {"ok": False, "alert": "Недостаточно прав", "show_alert": True, "edit_message": False}
            br = update_bug_lifecycle(
                entity_id,
                status="REOPENED",
                comment_text="Возвращено из Telegram-бота",
                author_id=user.id,
                notify_tg=True,
                actor_username=user.username,
            )
            text = (
                f"<b>QA · Баг #{br.id}</b>\n"
                f"<b>Статус:</b> Возвращено в доработку\n"
                f"<b>Суть:</b> {_escape(br.title, 200)}\n"
                f"<b>Вернул(а):</b> {_escape(actor_name, 80)}\n"
                f"<i>Пометка: Возвращено из Telegram-бота</i>"
            )
            markup = {"inline_keyboard": [[{"text": "Открыть в Sandbox", "url": f"{_sandbox_base_url()}/qa"}]]}
            return {"ok": True, "alert": f"Баг #{br.id} возвращён в доработку", "show_alert": False, "edit_message": True, "text": text, "reply_markup": markup}

    # Block actions
    if area == "block":
        rr = db.session.get(QATestRunResult, entity_id)
        if not rr:
            return {"ok": False, "alert": f"Блок #{entity_id} не найден", "show_alert": True, "edit_message": False}
        run = db.session.get(QATestRun, rr.test_run_id)
        tc = db.session.get(TestCase, rr.test_case_id)
        case_label = f"#{tc.id} {tc.title}" if tc else f"Кейс #{rr.test_case_id}"

        if action == "in_progress":
            if "creator" not in roles:
                return {"ok": False, "alert": "Недостаточно прав", "show_alert": True, "edit_message": False}
            rr.notes = f"[В работе из Telegram-бота] {rr.notes or rr.reason or ''}".strip()[:4000]
            rr.updated_at = moscow_now()
            db.session.commit()
            try:
                from app.realtime.events import emit_qa_event
                emit_qa_event(
                    "qa.block_updated",
                    entity_kind="qa_block",
                    entity_id=rr.id,
                    payload={"block_id": rr.id, "run_id": rr.test_run_id, "test_case_id": rr.test_case_id, "status": "IN_PROGRESS", "actor_username": user.username},
                    actor_id=user.id,
                )
            except Exception as exc:
                logger.debug("qa bot block_updated emit skipped: %s", exc)
            text = (
                f"<b>QA · BLOCK #{rr.id}</b>\n"
                f"<b>Статус:</b> В работе\n"
                f"<b>Кейс:</b> {_escape(case_label, 180)}\n"
                f"<b>Взял(а):</b> {_escape(actor_name, 80)}"
            )
            markup = {"inline_keyboard": [[{"text": "Открыть прогон", "url": f"{_prod_base_url()}/admin/testers?tab=runs&run={rr.test_run_id}"}]]}
            return {"ok": True, "alert": f"Блок #{rr.id}: В работе", "show_alert": False, "edit_message": True, "text": text, "reply_markup": markup}

        if action == "verify":
            if not (roles & QA_RETEST_ROLES):
                return {"ok": False, "alert": "Недостаточно прав", "show_alert": True, "edit_message": False}
            record_run_result(
                run_id=rr.test_run_id,
                test_case_id=rr.test_case_id,
                verdict="PASSED",
                notes="Фикс подтверждён из Telegram-бота",
                tested_by_id=user.id,
                notify_tg=False,
            )
            try:
                notify_qa_block_retest_result(
                    rr, run, tc, outcome="verified", comment_text="Фикс подтверждён из Telegram-бота",
                    actor_id=user.id, actor_username=user.username,
                )
            except Exception as exc:
                logger.warning("notify_qa_block_retest_result failed: %s", exc)
            text = (
                f"<b>QA · BLOCK #{rr.id}</b>\n"
                f"<b>Статус:</b> Фикс подтверждён (PASSED)\n"
                f"<b>Кейс:</b> {_escape(case_label, 180)}\n"
                f"<b>Проверил(а):</b> {_escape(actor_name, 80)}"
            )
            markup = {"inline_keyboard": [[{"text": "Открыть в Sandbox", "url": f"{_sandbox_base_url()}/qa?run={rr.test_run_id}"}]]}
            return {"ok": True, "alert": f"Блок #{rr.id} подтверждён", "show_alert": False, "edit_message": True, "text": text, "reply_markup": markup}

        if action == "reopen":
            if not (roles & QA_RETEST_ROLES):
                return {"ok": False, "alert": "Недостаточно прав", "show_alert": True, "edit_message": False}
            record_run_result(
                run_id=rr.test_run_id,
                test_case_id=rr.test_case_id,
                verdict="BLOCKED",
                reason="Возвращено из Telegram-бота",
                notes="Возвращено из Telegram-бота",
                tested_by_id=user.id,
                notify_tg=False,
            )
            try:
                notify_qa_block_retest_result(
                    rr, run, tc, outcome="reopened", comment_text="Возвращено из Telegram-бота",
                    actor_id=user.id, actor_username=user.username,
                )
            except Exception as exc:
                logger.warning("notify_qa_block_retest_result failed: %s", exc)
            text = (
                f"<b>QA · BLOCK #{rr.id}</b>\n"
                f"<b>Статус:</b> Возвращено в доработку\n"
                f"<b>Кейс:</b> {_escape(case_label, 180)}\n"
                f"<b>Вернул(а):</b> {_escape(actor_name, 80)}"
            )
            markup = {"inline_keyboard": [[{"text": "Открыть в Sandbox", "url": f"{_sandbox_base_url()}/qa?run={rr.test_run_id}"}]]}
            return {"ok": True, "alert": f"Блок #{rr.id} возвращён в доработку", "show_alert": False, "edit_message": True, "text": text, "reply_markup": markup}

    return {"ok": False, "alert": "Неизвестное действие", "show_alert": True, "edit_message": False}


def _dict_to_ptb_markup(markup: dict | None):
    if not markup or not isinstance(markup, dict):
        return None
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    rows = []
    for row in markup.get("inline_keyboard") or []:
        btns = []
        for item in row:
            if item.get("url"):
                btns.append(InlineKeyboardButton(str(item.get("text") or "Открыть"), url=str(item["url"])))
            elif item.get("callback_data"):
                btns.append(InlineKeyboardButton(str(item.get("text") or "OK"), callback_data=str(item["callback_data"])))
        if btns:
            rows.append(btns)
    return InlineKeyboardMarkup(rows) if rows else None


async def handle_qa_command(update, context) -> None:
    """PTB async handler for `/qa` command (strictly private chat, zero leakage)."""
    chat = getattr(update, "effective_chat", None)
    msg = getattr(update, "effective_message", None) or getattr(update, "message", None)
    if not chat or not msg:
        return
    from app.telegram.v3.identity import resolve_user_identity
    try:
        user, _profile = resolve_user_identity(int(chat.id))
        role = str(getattr(user, "role", "") or "").lower() if user else "guest"
        logger.info("qa_command chat_id=%s user_id=%s role=%s", chat.id, getattr(user, "id", None), role)
        text, markup = build_qa_command_response(user)
    except Exception as exc:
        try:
            db.session.rollback()
        except Exception:
            pass
        logger.error("qa_command failed chat_id=%s err=%s", chat.id, exc, exc_info=True)
        text, markup = "Не удалось загрузить сводку QA. Попробуйте через пару секунд.", None
    await msg.reply_text(
        text,
        parse_mode="HTML",
        disable_web_page_preview=True,
        reply_markup=_dict_to_ptb_markup(markup),
    )


async def handle_qa_callback(update, context) -> None:
    """PTB async handler for `qa:*` inline callback buttons."""
    cq = getattr(update, "callback_query", None)
    chat = getattr(update, "effective_chat", None)
    if not cq or not chat:
        return
    cb_data = str(getattr(cq, "data", "") or "")
    from app.telegram.v3.identity import resolve_user_identity
    try:
        user, _profile = resolve_user_identity(int(chat.id))
        res = handle_qa_callback_sync(user, cb_data)
        logger.info(
            "qa_callback chat_id=%s user_id=%s data=%s ok=%s",
            chat.id, getattr(user, "id", None), cb_data[:64], res.get("ok"),
        )
    except Exception as exc:
        try:
            db.session.rollback()
        except Exception:
            pass
        logger.error("qa_callback failed chat_id=%s data=%s err=%s", chat.id, cb_data[:64], exc, exc_info=True)
        res = {"ok": False, "alert": "Ошибка при обработке QA-действия", "show_alert": True, "edit_message": False}
    await cq.answer(text=str(res.get("alert") or "")[:190], show_alert=bool(res.get("show_alert")))
    if res.get("edit_message") and res.get("text"):
        try:
            await cq.edit_message_text(
                res["text"],
                parse_mode="HTML",
                disable_web_page_preview=True,
                reply_markup=_dict_to_ptb_markup(res.get("reply_markup")),
            )
        except Exception as exc:
            logger.debug("qa callback edit_message_text skipped: %s", exc)
