from __future__ import annotations

import hashlib
import json
import re
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import bleach
from sqlalchemy.exc import IntegrityError

from app.sandbox.models import (
    SandboxPracticeAttempt,
    SandboxPracticeSession,
    SandboxSkillTaskBinding,
)
from core.db_models import ExamSkill, TaskCodeTestSuite, Tasks, db, moscow_now

CHECKER_ID = "assignment.auto_grade_answer"
CHECKER_VERSION = "shared-v1"
MAX_ANSWER_LENGTH = 64 * 1024
_IDEMPOTENCY_RE = re.compile(r"^[A-Za-z0-9_.:-]{8,96}$")
_TASK_TAGS = {
    "a", "b", "blockquote", "br", "code", "dd", "div", "dl", "dt", "em", "h1", "h2", "h3", "h4",
    "hr", "i", "img", "li", "ol", "p", "pre", "s", "small", "span", "strong", "sub", "sup", "table",
    "tbody", "td", "th", "thead", "tr", "u", "ul",
}
_TASK_ATTRIBUTES = {
    "a": ["href", "title", "target", "rel"],
    "img": ["src", "alt", "title", "width", "height"],
    "*": ["class", "title"],
}


class PracticeInputError(ValueError):
    pass


def _answer_spec(task: Tasks) -> dict:
    value = getattr(task, "answer_spec", None)
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except (TypeError, ValueError):
            return {}
    return {}


def task_fingerprint(task: Tasks) -> str:
    suite = TaskCodeTestSuite.query.filter_by(task_id=task.task_id).first()
    payload = {
        "task_id": int(task.task_id),
        "content_html": str(task.content_html or ""),
        "answer": str(task.answer or ""),
        "answer_spec": _answer_spec(task),
        "attached_files": str(task.attached_files or ""),
        "starter_code": str(task.starter_code or ""),
        "is_active": bool(task.is_active),
        "code_test_cases": suite.test_cases if suite else None,
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def checker_is_available(task: Tasks) -> bool:
    if not task.is_active:
        return False
    spec = _answer_spec(task)
    if spec.get("synthetic_course_skill_binding"):
        return False
    if spec.get("type") == "code":
        suite = TaskCodeTestSuite.query.filter_by(task_id=task.task_id).first()
        return bool(spec.get("grading_mode") == "auto" and suite and isinstance(suite.test_cases, list) and suite.test_cases)
    if str(task.answer or "").strip():
        return True
    if spec.get("type") == "multiple_choice":
        values = spec.get("correct_values")
        return isinstance(values, (list, tuple)) and bool(values)
    return False


def _active_bindings(skill_id: int) -> list[SandboxSkillTaskBinding]:
    rows = (
        SandboxSkillTaskBinding.query
        .join(Tasks, Tasks.task_id == SandboxSkillTaskBinding.task_id)
        .join(ExamSkill, ExamSkill.skill_id == SandboxSkillTaskBinding.skill_id)
        .filter(
            SandboxSkillTaskBinding.skill_id == int(skill_id),
            SandboxSkillTaskBinding.is_active.is_(True),
            ExamSkill.is_active.is_(True),
            Tasks.is_active.is_(True),
        )
        .order_by(SandboxSkillTaskBinding.id.asc())
        .all()
    )
    return [row for row in rows if row.task and checker_is_available(row.task) and task_fingerprint(row.task) == row.task_fingerprint]


def create_verified_binding(
    skill_id: int,
    task_id: int,
    verifier_user_id: int,
    source_reference: object,
    feedback_text: object = "",
) -> SandboxSkillTaskBinding:
    skill = db.session.get(ExamSkill, int(skill_id))
    task = db.session.get(Tasks, int(task_id))
    reference = " ".join(str(source_reference or "").split()).strip()
    if not skill or not skill.is_active:
        raise PracticeInputError("Навык не найден или не опубликован.")
    if not task or not task.is_active:
        raise PracticeInputError("Задание не найдено или отключено.")
    if not checker_is_available(task):
        raise PracticeInputError("Для задания не настроена штатная автоматическая проверка.")
    if not 8 <= len(reference) <= 240:
        raise PracticeInputError("Укажите проверяемый источник связи задания с навыком.")

    fingerprint = task_fingerprint(task)
    binding = SandboxSkillTaskBinding.query.filter_by(skill_id=skill.skill_id, task_id=task.task_id).first()
    if binding is None:
        binding = SandboxSkillTaskBinding(skill_id=skill.skill_id, task_id=task.task_id)
        db.session.add(binding)
    binding.task_fingerprint = fingerprint
    binding.checker_id = CHECKER_ID
    binding.checker_version = CHECKER_VERSION
    binding.source_reference = reference
    binding.feedback_text = " ".join(str(feedback_text or "").split()).strip()[:2000] or None
    binding.verified_by_user_id = int(verifier_user_id)
    binding.verified_at = moscow_now()
    binding.is_active = True
    db.session.commit()
    return binding


def _safe_options(spec: dict) -> list | None:
    options = spec.get("options")
    if not isinstance(options, list):
        return None
    safe = []
    for option in options[:40]:
        if isinstance(option, dict):
            safe.append({key: str(option[key])[:1000] for key in ("value", "label", "text") if option.get(key) is not None})
        elif isinstance(option, (str, int, float)):
            safe.append(str(option)[:1000])
    return safe


def present_task(task: Tasks, binding: SandboxSkillTaskBinding) -> dict:
    spec = _answer_spec(task)
    raw_html = re.sub(
        r"(?is)<(script|style|iframe|object|svg|math)\b[^>]*>.*?</\1\s*>",
        "",
        str(task.content_html or ""),
    )
    clean_html = bleach.clean(
        raw_html,
        tags=_TASK_TAGS,
        attributes=_TASK_ATTRIBUTES,
        protocols={"http", "https", "mailto"},
        strip=True,
    )
    return {
        "task_id": int(task.task_id),
        "content_html": clean_html,
        "answer_type": str(spec.get("type") or "short_answer"),
        "prompt": bleach.clean(str(spec.get("prompt") or ""), tags=[], strip=True)[:1200],
        "options": _safe_options(spec),
        "starter_code": str(task.starter_code or "")[:12_000] if spec.get("type") == "code" else None,
        "difficulty": task.difficulty_label,
    }


def _select_binding(skill_id: int, user_id: int, mode: str, seen_ids: set[int]) -> SandboxSkillTaskBinding | None:
    bindings = _active_bindings(skill_id)
    if mode == "review_errors":
        incorrect_ids = {
            int(task_id)
            for (task_id,) in db.session.query(SandboxPracticeAttempt.task_id)
            .filter_by(student_user_id=int(user_id), skill_id=int(skill_id), is_correct=False)
            .distinct()
            .all()
        }
        candidates = [row for row in bindings if row.task_id in incorrect_ids and row.task_id not in seen_ids]
    else:
        seen_before = {
            int(task_id)
            for (task_id,) in db.session.query(SandboxPracticeAttempt.task_id)
            .filter_by(student_user_id=int(user_id), skill_id=int(skill_id))
            .distinct()
            .all()
        }
        candidates = [row for row in bindings if row.task_id not in seen_ids and row.task_id not in seen_before]
    return candidates[0] if candidates else None


def _session_payload(session: SandboxPracticeSession, *, include_task: bool = True) -> dict:
    task_payload = None
    latest_attempt = None
    feedback = None
    if include_task and session.current_task_id:
        binding = (
            SandboxSkillTaskBinding.query
            .filter_by(skill_id=session.skill_id, task_id=session.current_task_id, is_active=True)
            .first()
        )
        if binding and binding.task and binding.task_fingerprint == task_fingerprint(binding.task):
            task_payload = present_task(binding.task, binding)
            attempt = (
                SandboxPracticeAttempt.query
                .filter_by(session_id=session.id, task_id=session.current_task_id)
                .order_by(SandboxPracticeAttempt.attempt_number.desc())
                .first()
            )
            if attempt:
                latest_attempt = _attempt_payload(attempt)
                feedback = binding.feedback_text
    return {
        "session_id": session.id,
        "skill_id": int(session.skill_id),
        "skill_title": session.skill.title if session.skill else "Навык",
        "mode": session.mode,
        "status": session.status,
        "current_task": task_payload,
        "latest_attempt": latest_attempt,
        "feedback": feedback,
        "started_at": session.started_at.isoformat() if session.started_at else None,
        "last_activity_at": session.last_activity_at.isoformat() if session.last_activity_at else None,
    }


def list_skill_catalog(user_id: int) -> dict:
    bindings = (
        SandboxSkillTaskBinding.query
        .filter(SandboxSkillTaskBinding.is_active.is_(True))
        .order_by(SandboxSkillTaskBinding.skill_id.asc())
        .all()
    )
    available: dict[int, tuple[ExamSkill, set[int]]] = {}
    for binding in bindings:
        if not binding.task or binding.task_fingerprint != task_fingerprint(binding.task) or not checker_is_available(binding.task):
            continue
        skill = binding.skill
        if not skill or not skill.is_active:
            continue
        available.setdefault(int(skill.skill_id), (skill, set()))[1].add(int(binding.task_id))

    attempts = (
        SandboxPracticeAttempt.query
        .filter_by(student_user_id=int(user_id))
        .order_by(SandboxPracticeAttempt.created_at.desc())
        .all()
    )
    stats: dict[int, dict] = {}
    for attempt in attempts:
        row = stats.setdefault(int(attempt.skill_id), {"attempts": 0, "correct": 0, "independent_attempts": 0})
        row["attempts"] += 1
        row["correct"] += int(bool(attempt.is_correct))
        row["independent_attempts"] += int(bool(attempt.independent_evidence))
    active_sessions = (
        SandboxPracticeSession.query
        .filter_by(student_user_id=int(user_id), status="active")
        .order_by(SandboxPracticeSession.last_activity_at.desc())
        .all()
    )
    active_by_skill = {int(row.skill_id): row for row in active_sessions}
    skills = []
    for skill_id, (skill, task_ids) in available.items():
        stat = stats.get(skill_id, {"attempts": 0, "correct": 0, "independent_attempts": 0})
        skills.append({
            "skill_id": skill_id,
            "title": skill.title,
            "subject": skill.subject,
            "topic": skill.topic,
            "task_count": len(task_ids),
            "attempts": stat["attempts"],
            "correct": stat["correct"],
            "accuracy_percent": round(100 * stat["correct"] / stat["attempts"]) if stat["attempts"] else None,
            "active_session": _session_payload(active_by_skill[skill_id], include_task=False) if skill_id in active_by_skill else None,
        })
    history = [_attempt_payload(row) for row in attempts[:20]]
    return {
        "skills": sorted(skills, key=lambda row: (row["subject"] or "", row["title"])),
        "active_sessions": [_session_payload(row) for row in active_sessions],
        "history": history,
        "summary": {
            "attempts": len(attempts),
            "correct": sum(1 for row in attempts if row.is_correct),
            "independent_attempts": sum(1 for row in attempts if row.independent_evidence),
        },
    }


def _attempt_payload(attempt: SandboxPracticeAttempt) -> dict:
    return {
        "attempt_id": attempt.attempt_id,
        "session_id": attempt.session_id,
        "skill_id": int(attempt.skill_id),
        "skill_title": attempt.skill.title if attempt.skill else "Навык",
        "task_id": int(attempt.task_id),
        "attempt_number": int(attempt.attempt_number),
        "submitted_answer": attempt.submitted_answer[:2000],
        "is_correct": bool(attempt.is_correct),
        "score": attempt.score,
        "max_score": attempt.max_score,
        "independent_evidence": bool(attempt.independent_evidence),
        "answer_revealed": bool(attempt.answer_revealed),
        "created_at": attempt.created_at.isoformat() if attempt.created_at else None,
    }


def get_session(user_id: int, session_id: str) -> SandboxPracticeSession:
    session = SandboxPracticeSession.query.filter_by(id=str(session_id), student_user_id=int(user_id)).first()
    if not session:
        raise LookupError("Тренировка не найдена.")
    return session


def start_or_resume_session(user_id: int, skill_id: int, mode: str = "practice") -> tuple[SandboxPracticeSession, bool]:
    if mode not in {"practice", "review_errors"}:
        raise PracticeInputError("Неизвестный режим тренировки.")
    skill = db.session.get(ExamSkill, int(skill_id))
    if not skill or not skill.is_active:
        raise LookupError("Навык не найден.")
    active = SandboxPracticeSession.query.filter_by(
        student_user_id=int(user_id), skill_id=int(skill_id), status="active", mode=mode,
    ).order_by(SandboxPracticeSession.last_activity_at.desc()).first()
    if active:
        return active, False
    binding = _select_binding(skill_id, user_id, mode, set())
    if not binding:
        raise PracticeInputError("Пока нет проверенных заданий для этого навыка.")
    session = SandboxPracticeSession(
        id=str(uuid4()),
        student_user_id=int(user_id),
        skill_id=int(skill_id),
        mode=mode,
        status="active",
        current_task_id=int(binding.task_id),
        seen_task_ids=[int(binding.task_id)],
        started_at=moscow_now(),
        last_activity_at=moscow_now(),
    )
    db.session.add(session)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        concurrent = SandboxPracticeSession.query.filter_by(
            student_user_id=int(user_id), skill_id=int(skill_id), mode=mode, status="active",
        ).order_by(SandboxPracticeSession.last_activity_at.desc()).first()
        if concurrent:
            return concurrent, False
        raise
    return session, True


def advance_session(user_id: int, session_id: str) -> tuple[SandboxPracticeSession, bool]:
    session = get_session(user_id, session_id)
    if session.status != "active":
        raise PracticeInputError("Тренировка уже завершена.")
    current_attempt = None
    if session.current_task_id:
        current_attempt = SandboxPracticeAttempt.query.filter_by(
            session_id=session.id, task_id=session.current_task_id,
        ).order_by(SandboxPracticeAttempt.attempt_number.desc()).first()
    if session.current_task_id and not current_attempt:
        raise PracticeInputError("Сначала отправьте ответ на текущее задание.")
    seen = {int(value) for value in (session.seen_task_ids or []) if str(value).isdigit()}
    binding = _select_binding(session.skill_id, user_id, session.mode, seen)
    if not binding:
        session.status = "completed"
        session.current_task_id = None
        session.completed_at = moscow_now()
        session.last_activity_at = moscow_now()
        db.session.commit()
        return session, False
    session.current_task_id = int(binding.task_id)
    session.seen_task_ids = [*sorted(seen), int(binding.task_id)]
    session.last_activity_at = moscow_now()
    db.session.commit()
    return session, True


def submit_answer(
    user_id: int,
    session_id: str,
    raw_answer: object,
    idempotency_key: object,
    hints_used: object = 0,
) -> tuple[SandboxPracticeAttempt, str | None, bool]:
    key = str(idempotency_key or "").strip()
    if not _IDEMPOTENCY_RE.fullmatch(key):
        raise PracticeInputError("Некорректный ключ попытки.")
    if isinstance(raw_answer, dict):
        answer_object = raw_answer
        answer_text = str(raw_answer.get("value") if raw_answer.get("value") is not None else raw_answer.get("code") or "")
    elif isinstance(raw_answer, (str, int, float)):
        answer_object = {"value": str(raw_answer)}
        answer_text = str(raw_answer)
    else:
        raise PracticeInputError("Введите ответ.")
    if len(answer_text.encode("utf-8")) > MAX_ANSWER_LENGTH:
        raise PracticeInputError("Ответ слишком большой.")
    answer_json = json.dumps(answer_object, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    session = get_session(user_id, session_id)
    if session.status != "active" or not session.current_task_id:
        raise PracticeInputError("Нет активного задания.")
    request_fingerprint = hashlib.sha256(
        f"{session.id}\0{session.current_task_id}\0{answer_json}".encode("utf-8")
    ).hexdigest()
    prior = SandboxPracticeAttempt.query.filter_by(student_user_id=int(user_id), idempotency_key=key).first()
    if prior:
        if prior.request_fingerprint != request_fingerprint:
            raise PracticeInputError("Этот ключ уже использован для другой попытки.")
        binding = SandboxSkillTaskBinding.query.filter_by(skill_id=session.skill_id, task_id=prior.task_id, is_active=True).first()
        return prior, binding.feedback_text if binding else None, False

    binding = SandboxSkillTaskBinding.query.filter_by(
        skill_id=session.skill_id, task_id=session.current_task_id, is_active=True,
    ).first()
    task = db.session.get(Tasks, int(session.current_task_id))
    if not binding or not task or binding.task_fingerprint != task_fingerprint(task) or not checker_is_available(task):
        raise PracticeInputError("Задание больше не доступно для автоматической проверки.")

    seen_before = SandboxPracticeAttempt.query.filter_by(
        student_user_id=int(user_id), skill_id=session.skill_id, task_id=task.task_id,
    ).first() is not None
    spec = _answer_spec(task)
    value = str(answer_object.get("value") if answer_object.get("value") is not None else answer_text)
    code = str(answer_object.get("code") or (value if spec.get("type") == "code" else ""))
    answer_adapter = SimpleNamespace(value=value, student_code=code)
    assignment_task_adapter = SimpleNamespace(task=task, answer_override=None, max_score=float(task.max_score or 1))
    try:
        from app.assignments.routes import auto_grade_answer
        correct, score = auto_grade_answer(answer_adapter, assignment_task_adapter)
    except Exception as error:
        raise PracticeInputError("Штатная проверка сейчас недоступна. Ответ не записан.") from error
    if correct is None or score is None:
        raise PracticeInputError("Для этого задания не удалось выполнить автоматическую проверку. Ответ не записан.")

    try:
        hints = max(0, min(50, int(hints_used or 0)))
    except (TypeError, ValueError):
        hints = 0
    prior_attempts = SandboxPracticeAttempt.query.filter_by(session_id=session.id, task_id=task.task_id).count()
    attempt = SandboxPracticeAttempt(
        attempt_id=str(uuid4()),
        session_id=session.id,
        student_user_id=int(user_id),
        skill_id=int(session.skill_id),
        task_id=int(task.task_id),
        attempt_number=int(prior_attempts) + 1,
        submitted_answer=answer_text,
        is_correct=bool(correct),
        score=float(score or 0),
        max_score=float(task.max_score or score or 1),
        hints_used=hints,
        answer_revealed=bool(binding.feedback_text),
        independent_evidence=not seen_before,
        checker_id=str(binding.checker_id),
        checker_version=str(binding.checker_version),
        task_fingerprint=str(binding.task_fingerprint),
        idempotency_key=key,
        request_fingerprint=request_fingerprint,
        created_at=moscow_now(),
    )
    session.last_activity_at = moscow_now()
    try:
        db.session.add(attempt)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        retry = SandboxPracticeAttempt.query.filter_by(student_user_id=int(user_id), idempotency_key=key).first()
        if retry and retry.request_fingerprint == request_fingerprint:
            return retry, binding.feedback_text, False
        raise PracticeInputError("Не удалось сохранить попытку. Повторите отправку с тем же ключом.")
    return attempt, binding.feedback_text, True


def history_for_user(user_id: int, skill_id: int | None = None, limit: int = 40) -> list[dict]:
    query = SandboxPracticeAttempt.query.filter_by(student_user_id=int(user_id))
    if skill_id is not None:
        query = query.filter_by(skill_id=int(skill_id))
    rows = query.order_by(SandboxPracticeAttempt.created_at.desc()).limit(max(1, min(100, int(limit)))).all()
    return [_attempt_payload(row) for row in rows]

