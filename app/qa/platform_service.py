"""QA Platform v3.33.0 core services: Test Runs, Bug Lifecycle, Blackbox Serialization,
and structured Markdown Fix-Prompt Generator.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from core.db_models import (
    BugReport,
    BugReportComment,
    QATestRun,
    QATestRunResult,
    TestCase,
    db,
    moscow_now,
)
from app.qa.sandbox_mode import get_app_version
from app.qa.schema import ensure_qa_v333_schema, get_git_sha

logger = logging.getLogger(__name__)

VALID_BUG_STATUSES = (
    "NEW",
    "IN_PROGRESS",
    "RETEST",
    "VERIFIED",
    "REOPENED",
    "RESOLVED",
    "REJECTED",
)

BUG_STATUS_LABELS: dict[str, str] = {
    "NEW": "Новый",
    "IN_PROGRESS": "В работе",
    "RETEST": "На ретест",
    "VERIFIED": "Проверено",
    "REOPENED": "Переоткрыт",
    "RESOLVED": "Решено",
    "REJECTED": "Отклонён",
}

SEVERITY_NORMALIZE_MAP: dict[str, str] = {
    "blocker": "CRITICAL",
    "critical": "CRITICAL",
    "high": "HIGH",
    "major": "HIGH",
    "medium": "MEDIUM",
    "normal": "MEDIUM",
    "minor": "LOW",
    "low": "LOW",
}

VALID_VERDICTS = ("PENDING", "PASSED", "FAILED", "BLOCKED", "SKIPPED")

QA_ADMIN_ROLES = frozenset({"chief_admin", "admin", "chief_tester"})
QA_ROLE_LABELS: dict[str, str] = {
    "creator": "Центр релизов и разработки",
    "admin": "Пульт руководителя QA",
    "tester": "Рабочее место тестировщика",
}


def get_qa_access_level(user: Any) -> str:
    """Return strict QA RBAC level based on current active user role."""
    if not user or not getattr(user, "is_authenticated", False):
        return "none"
    role = str(getattr(user, "role", "") or "").strip().lower()
    if role == "creator":
        return "creator"
    if role in QA_ADMIN_ROLES:
        return "admin"
    if role == "tester":
        return "tester"
    return "none"


def can_export_fix_prompt(user: Any) -> bool:
    return get_qa_access_level(user) == "creator"


def can_delete_qa_entities(user: Any) -> bool:
    return get_qa_access_level(user) == "creator"


def normalize_bug_severity(raw: Any) -> str:
    key = str(raw or "MEDIUM").strip().lower()
    return SEVERITY_NORMALIZE_MAP.get(key, "MEDIUM")


def normalize_bug_status(raw: Any) -> str:
    val = str(raw or "NEW").strip().upper()
    if val in VALID_BUG_STATUSES:
        return val
    alias = {
        "OPEN": "NEW",
        "FIXED": "RETEST",
        "CLOSED": "VERIFIED",
        "WIP": "IN_PROGRESS",
    }
    return alias.get(val, "NEW")


def parse_json_safe(raw: Any, default: Any = None) -> Any:
    if raw is None:
        return default
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return default
        try:
            return json.loads(s)
        except Exception:
            return default
    return default


def _sanitize_screenshot_data(raw: Any) -> str | None:
    if not raw:
        return None
    s = str(raw).strip()
    if not s:
        return None
    # Hard safety cap (~4 MB base64) so a runaway upload never bloats DB rows.
    if len(s) > 4_200_000:
        return None
    if s.startswith("data:image/") or s.startswith("/static/") or s.startswith("https://") or s.startswith("http://"):
        return s
    return None


def _mask_sensitive(obj: Any, depth: int = 0) -> Any:
    """Defense-in-depth server-side masking for blackbox payloads."""
    if depth > 6:
        return "[truncated]"
    secret_keys = ("password", "passwd", "token", "secret", "csrf", "authorization", "cookie", "api_key")
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(sk in kl for sk in secret_keys):
                out[k] = "***"
            else:
                out[k] = _mask_sensitive(v, depth + 1)
        return out
    if isinstance(obj, list):
        return [_mask_sensitive(x, depth + 1) for x in obj[:50]]
    if isinstance(obj, str) and len(obj) > 2000:
        return obj[:2000] + "…"
    return obj


def serialize_test_case(tc: TestCase) -> dict[str, Any]:
    steps = []
    for s in (tc.steps or []):
        steps.append({
            "id": s.id,
            "step_number": s.step_number,
            "action_text": s.action_text,
            "expected_result": s.expected_result or "",
            "is_completed": bool(s.is_completed),
        })
    return {
        "id": tc.id,
        "title": tc.title,
        "description": tc.description or "",
        "area": tc.area or "Общее",
        "priority": getattr(tc, "priority", None) or "P2",
        "target_url": getattr(tc, "target_url", None) or "",
        "required_role": getattr(tc, "required_role", None) or "",
        "status": (tc.status or "ACTIVE").upper(),
        "steps": steps,
        "created_at": tc.created_at.isoformat() if tc.created_at else None,
    }


def serialize_bug_report(b: BugReport, *, include_screenshot: bool = True) -> dict[str, Any]:
    bb = parse_json_safe(getattr(b, "blackbox_json", None), {})
    if not isinstance(bb, dict):
        bb = {}
    console_errors = bb.get("console_errors") or []
    network_errors = bb.get("network_errors") or []
    breadcrumbs = bb.get("breadcrumbs") or []
    net_failed_count = sum(
        1 for n in network_errors
        if isinstance(n, dict) and int(n.get("status") or 0) >= 400
    )
    comments_out = []
    try:
        for c in (b.comments or []):
            author = getattr(c, "author", None)
            comments_out.append({
                "id": c.id,
                "author_name": (getattr(author, "full_name", None) or getattr(author, "username", None) or "QA"),
                "text": c.text,
                "created_at": c.created_at.isoformat() if c.created_at else None,
            })
    except Exception:
        pass
    shot = getattr(b, "screenshot_data", None) if include_screenshot else None
    has_shot = bool(getattr(b, "screenshot_data", None))
    return {
        "id": b.id,
        "test_case_id": b.test_case_id,
        "test_step_id": b.test_step_id,
        "test_run_id": getattr(b, "test_run_id", None),
        "title": b.title,
        "description": b.description or "",
        "page_url": b.page_url or "",
        "step_failed": b.step_failed or "",
        "expected_vs_actual": b.expected_vs_actual or "",
        "module": getattr(b, "module", None) or "",
        "severity": normalize_bug_severity(b.severity),
        "status": normalize_bug_status(b.status),
        "status_label": BUG_STATUS_LABELS.get(normalize_bug_status(b.status), b.status),
        "viewport": getattr(b, "viewport", None) or (bb.get("env") or {}).get("viewport") or "",
        "app_version": getattr(b, "app_version", None) or (bb.get("env") or {}).get("version") or "",
        "git_sha": getattr(b, "git_sha", None) or (bb.get("env") or {}).get("git_sha") or "",
        "actor_role": getattr(b, "actor_role", None) or (bb.get("env") or {}).get("role") or "",
        "fix_version": getattr(b, "fix_version", None) or "",
        "fix_commit": getattr(b, "fix_commit", None) or "",
        "fix_note": getattr(b, "fix_note", None) or "",
        "step_index": getattr(b, "step_index", None),
        "blackbox": bb,
        "blackbox_counts": {
            "console": len(console_errors),
            "network_failed": net_failed_count,
            "network_total": len(network_errors),
            "breadcrumbs": len(breadcrumbs),
        },
        "has_screenshot": has_shot,
        "screenshot_data": shot or "",
        "comments": comments_out,
        "created_at": b.created_at.isoformat() if b.created_at else None,
        "updated_at": b.updated_at.isoformat() if b.updated_at else None,
    }


def compute_run_metrics(results: list[QATestRunResult], bug_count: int = 0) -> dict[str, Any]:
    counts = {"PASSED": 0, "FAILED": 0, "BLOCKED": 0, "SKIPPED": 0, "PENDING": 0}
    for r in results:
        v = str(r.verdict or "PENDING").upper()
        if v not in counts:
            v = "PENDING"
        counts[v] += 1
    total = len(results)
    done = counts["PASSED"] + counts["FAILED"] + counts["BLOCKED"] + counts["SKIPPED"]
    if counts["FAILED"] > 0 or counts["BLOCKED"] > 0:
        readiness = "blocked"
        readiness_label = "Есть блокеры"
    elif total > 0 and counts["PENDING"] == 0:
        readiness = "ready"
        readiness_label = "Готов к релизу"
    else:
        readiness = "in_progress"
        readiness_label = "В работе"
    return {
        "total": total,
        "done": done,
        "passed": counts["PASSED"],
        "failed": counts["FAILED"],
        "blocked": counts["BLOCKED"],
        "skipped": counts["SKIPPED"],
        "pending": counts["PENDING"],
        "pass_pct": round((counts["PASSED"] / total) * 100) if total else 0,
        "fail_pct": round((counts["FAILED"] / total) * 100) if total else 0,
        "blocked_pct": round((counts["BLOCKED"] / total) * 100) if total else 0,
        "skip_pct": round((counts["SKIPPED"] / total) * 100) if total else 0,
        "bugs_count": bug_count,
        "readiness": readiness,
        "readiness_label": readiness_label,
    }


def serialize_test_run(run: QATestRun, *, include_results: bool = True) -> dict[str, Any]:
    results = list(run.results or [])
    linked_bugs_by_case: dict[int, list[dict[str, Any]]] = {}
    bug_rows: list[BugReport] = []
    try:
        bug_rows = BugReport.query.filter_by(test_run_id=run.id).order_by(BugReport.id.desc()).all()
        for br in bug_rows:
            if br.test_case_id:
                linked_bugs_by_case.setdefault(int(br.test_case_id), []).append({
                    "id": br.id,
                    "title": br.title,
                    "severity": normalize_bug_severity(br.severity),
                    "status": normalize_bug_status(br.status),
                    "status_label": BUG_STATUS_LABELS.get(normalize_bug_status(br.status), br.status),
                    "step_index": getattr(br, "step_index", None),
                    "step_failed": getattr(br, "step_failed", None) or "",
                    "has_screenshot": bool(getattr(br, "screenshot_data", None)),
                })
        bug_count = len(bug_rows)
    except Exception:
        bug_count = sum(1 for r in results if r.bug_report_id)
    metrics = compute_run_metrics(results, bug_count=bug_count)
    next_pending = None
    serialized_results = []
    for r in results:
        tc = r.test_case
        tc_data = serialize_test_case(tc) if tc else {"id": r.test_case_id, "title": f"Кейс #{r.test_case_id}", "area": "Общее", "priority": "P2", "target_url": "/", "required_role": "", "steps": []}
        case_bugs = linked_bugs_by_case.get(int(r.test_case_id), [])
        ev_shot = getattr(r, "evidence_screenshot", None) or ""
        item = {
            "id": r.id,
            "test_run_id": r.test_run_id,
            "test_case_id": r.test_case_id,
            "verdict": (r.verdict or "PENDING").upper(),
            "checked_steps": parse_json_safe(r.checked_steps_json, []) or [],
            "notes": r.notes or "",
            "reason": getattr(r, "reason", None) or r.notes or "",
            "step_index": getattr(r, "step_index", None),
            "step_label": getattr(r, "step_label", None) or "",
            "has_evidence_screenshot": bool(ev_shot),
            "evidence_screenshot": ev_shot,
            "bug_report_id": r.bug_report_id or (case_bugs[0]["id"] if case_bugs else None),
            "bug_reports": case_bugs,
            "bugs_count": len(case_bugs),
            "duration_sec": int(r.duration_sec or 0),
            "test_case": tc_data,
        }
        if include_results:
            serialized_results.append(item)
        if next_pending is None and item["verdict"] == "PENDING":
            next_pending = item
    first_target_url = "/"
    if next_pending and next_pending["test_case"].get("target_url"):
        first_target_url = next_pending["test_case"]["target_url"]
    elif serialized_results and serialized_results[0]["test_case"].get("target_url"):
        first_target_url = serialized_results[0]["test_case"]["target_url"]
    return {
        "id": run.id,
        "title": run.title,
        "app_version": run.app_version or get_app_version(),
        "git_sha": run.git_sha or "",
        "scope": run.scope or "all",
        "modules": parse_json_safe(run.modules_json, []) or [],
        "status": metrics["readiness"],
        "status_label": metrics["readiness_label"],
        "metrics": metrics,
        "next_case_id": next_pending["test_case_id"] if next_pending else (results[0].test_case_id if results else None),
        "next_target_url": first_target_url,
        "results": serialized_results if include_results else [],
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "updated_at": run.updated_at.isoformat() if run.updated_at else None,
    }


def create_test_run(
    *,
    title: str | None = None,
    app_version: str | None = None,
    git_sha: str | None = None,
    scope: str = "all",
    modules: list[str] | None = None,
    created_by_id: int | None = None,
) -> QATestRun:
    ensure_qa_v333_schema()
    ver = (app_version or get_app_version()).strip()
    sha = (git_sha or get_git_sha()).strip()[:40]
    scope = (scope or "all").strip().lower()
    if scope not in {"smoke_p0", "modules", "all"}:
        scope = "all"
    mods = [str(m).strip() for m in (modules or []) if str(m).strip()]

    q = TestCase.query.filter(TestCase.status != "ARCHIVED")
    if scope == "smoke_p0":
        p0_cases = q.filter(TestCase.priority == "P0").order_by(TestCase.id.asc()).all()
        cases = p0_cases if p0_cases else q.order_by(TestCase.id.asc()).all()
    elif scope == "modules" and mods:
        cases = q.filter(TestCase.area.in_(mods)).order_by(TestCase.area.asc(), TestCase.id.asc()).all()
    else:
        cases = q.order_by(TestCase.id.asc()).all()

    run_title = (title or "").strip() or f"Релиз v{ver} ({'Smoke P0' if scope == 'smoke_p0' else 'Полный прогон'})"
    run = QATestRun(
        title=run_title[:240],
        app_version=ver[:32],
        git_sha=sha,
        scope=scope,
        modules_json=json.dumps(mods, ensure_ascii=False) if mods else None,
        status="in_progress",
        created_by_id=created_by_id,
    )
    db.session.add(run)
    db.session.flush()
    for tc in cases:
        db.session.add(QATestRunResult(
            test_run_id=run.id,
            test_case_id=tc.id,
            verdict="PENDING",
        ))
    db.session.commit()
    return run


def record_run_result(
    *,
    run_id: int,
    test_case_id: int,
    verdict: str,
    checked_steps: list[Any] | None = None,
    notes: str | None = None,
    reason: str | None = None,
    step_index: int | None = None,
    step_label: str | None = None,
    evidence_screenshot: str | None = None,
    bug_report_id: int | None = None,
    tested_by_id: int | None = None,
    duration_sec: int | None = None,
) -> dict[str, Any]:
    ensure_qa_v333_schema()
    run = db.session.get(QATestRun, int(run_id))
    if not run:
        raise LookupError(f"TestRun #{run_id} not found")
    v = str(verdict or "PENDING").strip().upper()
    if v not in VALID_VERDICTS:
        raise ValueError(f"Invalid verdict: {verdict}")

    row = QATestRunResult.query.filter_by(test_run_id=run.id, test_case_id=int(test_case_id)).first()
    if row is None:
        row = QATestRunResult(test_run_id=run.id, test_case_id=int(test_case_id))
        db.session.add(row)
    row.verdict = v
    if checked_steps is not None:
        row.checked_steps_json = json.dumps(list(checked_steps), ensure_ascii=False)
    if notes is not None:
        row.notes = str(notes)[:4000]
    if reason is not None:
        row.reason = str(reason).strip()[:4000]
        if not row.notes:
            row.notes = row.reason
    if step_index is not None:
        try:
            row.step_index = int(step_index)
        except (TypeError, ValueError):
            pass
    if step_label is not None:
        row.step_label = str(step_label).strip()[:255] or None
    if evidence_screenshot is not None:
        san = _sanitize_screenshot_data(evidence_screenshot)
        if san:
            row.evidence_screenshot = san
    if bug_report_id:
        row.bug_report_id = int(bug_report_id)
    if tested_by_id:
        row.tested_by_id = int(tested_by_id)
    if duration_sec is not None:
        row.duration_sec = max(0, int(duration_sec))
    row.updated_at = moscow_now()

    tc = db.session.get(TestCase, int(test_case_id))
    if tc and v in ("PASSED", "FAILED"):
        tc.status = v

    db.session.flush()
    metrics = compute_run_metrics(list(run.results or []))
    run.status = metrics["readiness"]
    run.updated_at = moscow_now()
    db.session.commit()
    return serialize_test_run(run, include_results=True)


def create_rich_bug_report(data: dict[str, Any], *, reporter_id: int | None = None) -> BugReport:
    ensure_qa_v333_schema()
    title = str(data.get("title") or "").strip()
    if not title:
        raise ValueError("Заголовок баг-репорта обязателен")

    raw_bb = parse_json_safe(data.get("blackbox") or data.get("blackbox_json"), {})
    if not isinstance(raw_bb, dict):
        raw_bb = {}
    masked_bb = _mask_sensitive(raw_bb)
    env = masked_bb.get("env") if isinstance(masked_bb.get("env"), dict) else {}

    def _opt_int(v: Any) -> int | None:
        try:
            return int(v) if v not in (None, "", "null") else None
        except (TypeError, ValueError):
            return None

    br = BugReport(
        title=title[:300],
        description=str(data.get("description") or "").strip(),
        expected_vs_actual=str(data.get("expected_vs_actual") or "").strip(),
        page_url=str(data.get("page_url") or env.get("url") or "")[:500],
        step_failed=str(data.get("step_failed") or "")[:255],
        step_index=_opt_int(data.get("step_index")),
        module=str(data.get("module") or "")[:100],
        severity=normalize_bug_severity(data.get("severity")),
        status="NEW",
        test_case_id=_opt_int(data.get("test_case_id")),
        test_step_id=_opt_int(data.get("test_step_id")),
        test_run_id=_opt_int(data.get("test_run_id")),
        reporter_id=reporter_id,
        blackbox_json=json.dumps(masked_bb, ensure_ascii=False) if masked_bb else None,
        screenshot_data=_sanitize_screenshot_data(data.get("screenshot_data") or data.get("screenshot")),
        viewport=str(data.get("viewport") or env.get("viewport") or "")[:32],
        app_version=str(data.get("app_version") or env.get("version") or get_app_version())[:32],
        git_sha=str(data.get("git_sha") or env.get("git_sha") or get_git_sha())[:40],
        actor_role=str(data.get("actor_role") or env.get("role") or "")[:64],
    )
    db.session.add(br)
    db.session.flush()

    if br.test_case_id:
        tc = db.session.get(TestCase, br.test_case_id)
        if tc:
            tc.status = "FAILED"
    if br.test_run_id and br.test_case_id:
        rr = QATestRunResult.query.filter_by(test_run_id=br.test_run_id, test_case_id=br.test_case_id).first()
        if rr:
            rr.bug_report_id = br.id
            rr.verdict = "FAILED"
            rr.updated_at = moscow_now()
    db.session.commit()
    return br


def update_bug_lifecycle(
    bug_id: int,
    *,
    status: str,
    fix_version: str | None = None,
    fix_commit: str | None = None,
    fix_note: str | None = None,
    comment_text: str | None = None,
    author_id: int | None = None,
) -> BugReport:
    ensure_qa_v333_schema()
    br = db.session.get(BugReport, int(bug_id))
    if not br:
        raise LookupError(f"BugReport #{bug_id} not found")
    new_status = normalize_bug_status(status)
    old_status = normalize_bug_status(br.status)
    br.status = new_status
    if fix_version is not None:
        br.fix_version = str(fix_version).strip()[:64] or None
    if fix_commit is not None:
        br.fix_commit = str(fix_commit).strip()[:64] or None
    if fix_note is not None:
        br.fix_note = str(fix_note).strip()[:4000] or None
    br.updated_at = moscow_now()

    if comment_text and str(comment_text).strip():
        db.session.add(BugReportComment(
            bug_report_id=br.id,
            author_id=author_id,
            text=str(comment_text).strip()[:4000],
        ))
    elif old_status != new_status:
        extra = ""
        if br.fix_version or br.fix_commit:
            extra = f" (фикс: {', '.join(x for x in (br.fix_version, br.fix_commit) if x)})"
        db.session.add(BugReportComment(
            bug_report_id=br.id,
            author_id=author_id,
            text=f"Статус изменён: {BUG_STATUS_LABELS.get(old_status, old_status)} → {BUG_STATUS_LABELS.get(new_status, new_status)}{extra}",
        ))
    db.session.commit()
    return br


def build_fix_prompt_markdown(bugs: list[dict[str, Any]]) -> str:
    """Generate a crisp, copy-ready Markdown engineering prompt for fixing selected bugs."""
    if not bugs:
        return "Баги не выбраны."
    lines: list[str] = [
        f"# Задачи на исправление ({len(bugs)})",
        "",
        "Исправьте перечисленные баги минимальными точечными правками без регрессий.",
        "",
    ]
    for b in bugs:
        bid = b.get("id")
        sev = b.get("severity") or "MEDIUM"
        mod = b.get("module") or "—"
        url = b.get("page_url") or "—"
        role = b.get("actor_role") or "—"
        vp = b.get("viewport") or "—"
        ver = b.get("app_version") or "—"
        sha = b.get("git_sha") or "—"
        bb = b.get("blackbox") if isinstance(b.get("blackbox"), dict) else {}

        lines.append(f"## #{bid} [{sev}] {b.get('title') or 'Без заголовка'}")
        lines.append(f"- **Модуль:** {mod}")
        lines.append(f"- **URL:** `{url}`")
        lines.append(f"- **Роль:** `{role}` · **Viewport:** `{vp}` · **Версия:** `v{ver}` (`{sha}`)")
        if b.get("step_failed"):
            lines.append(f"- **Шаг сбоя:** {b['step_failed']}")
        if b.get("description"):
            lines.append(f"- **Описание:** {b['description']}")
        if b.get("expected_vs_actual"):
            lines.append(f"- **Ожидаемое / Фактическое:** {b['expected_vs_actual']}")

        crumbs = bb.get("breadcrumbs") or []
        if crumbs:
            lines.append("")
            lines.append("**Шаги воспроизведения (Breadcrumbs):**")
            for idx, c in enumerate(crumbs[-15:], 1):
                if isinstance(c, dict):
                    lines.append(f"{idx}. `{c.get('type', 'event')}` — {c.get('label') or c.get('target') or ''}")
                else:
                    lines.append(f"{idx}. {c}")

        con_errs = bb.get("console_errors") or []
        if con_errs:
            lines.append("")
            lines.append("**Ошибки консоли:**")
            lines.append("```text")
            for ce in con_errs[-10:]:
                if isinstance(ce, dict):
                    lines.append(f"[{ce.get('level', 'error')}] {ce.get('message', '')}")
                else:
                    lines.append(str(ce))
            lines.append("```")

        net_errs = [n for n in (bb.get("network_errors") or []) if isinstance(n, dict) and int(n.get("status") or 0) >= 400]
        if net_errs:
            lines.append("")
            lines.append("**Упавшие HTTP-запросы (4xx/5xx):**")
            lines.append("```text")
            for ne in net_errs[-10:]:
                snippet = (ne.get("body_snippet") or "").replace("\n", " ")[:180]
                lines.append(f"{ne.get('method', 'GET')} {ne.get('url', '')} -> HTTP {ne.get('status')} ({ne.get('duration_ms', '?')} ms){(' | ' + snippet) if snippet else ''}")
            lines.append("```")

        xray = bb.get("xray_report") or {}
        if isinstance(xray, dict) and xray.get("issues"):
            lines.append("")
            lines.append(f"**Отчёт X-Ray ({len(xray['issues'])} проблем):**")
            for xi in xray["issues"][:10]:
                if isinstance(xi, dict):
                    lines.append(f"- `{xi.get('kind', 'issue')}`: {xi.get('selector', '')} — {xi.get('message', '')}")

        if b.get("has_screenshot"):
            lines.append("")
            lines.append("_К баг-репорту прикреплён скриншот с разметкой (доступен в `/admin/testers`)._")

        lines.append("")
        lines.append("---")
        lines.append("")

    return "\n".join(lines).strip()
