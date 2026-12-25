"""Single authoritative contract for student study directions, subjects, and balances."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy.orm import joinedload

from app.models import (
    Course,
    Enrollment,
    Student,
    StudentCourseEnrollment,
    User,
    UserSubscription,
    db,
)
from app.utils.relationship_scope import is_creator_or_admin


_GENERIC_ENROLLMENT_MARKERS = {"general", "ege", "oge", "егэ", "огэ", "all", ""}
_TRIAL_LESSON_TYPES = {"introductory", "trial", "free"}

_EXAM_LABELS = {"ege": "ЕГЭ", "oge": "ОГЭ"}
_SUBJECT_LABELS = {"inf": "Информатика", "math": "Математика"}
_LEVEL_LABELS = {"prof": "Профиль", "base": "База"}


def _now_utc_naive() -> datetime:
    return datetime.utcnow().replace(tzinfo=None)


def normalize_direction_tokens(
    *,
    exam: str | None = None,
    subject: str | None = None,
    level: str | None = None,
    title: str | None = None,
    slug: str | None = None,
) -> tuple[str, str, str, str]:
    """Normalize raw exam/subject/level/course labels into canonical tokens.

    Returns:
        (exam, subject_code, level, canonical_subject_name)
    """
    raw_exam = (exam or "").strip().lower()
    raw_subj = (subject or "").strip()
    raw_level = (level or "").strip().lower()
    combined = " ".join(
        p for p in (raw_exam, raw_subj, raw_level, (title or ""), (slug or "")) if p
    ).lower().replace("ё", "е")

    norm_exam = ""
    if raw_exam in {"ege", "oge"}:
        norm_exam = raw_exam
    elif "огэ" in combined or "oge" in combined:
        norm_exam = "oge"
    elif "егэ" in combined or "ege" in combined or "кегэ" in combined or "kege" in combined:
        norm_exam = "ege"

    norm_subj = ""
    subj_lower = raw_subj.lower().replace("ё", "е")
    if subj_lower in {"inf", "informatics", "информатика", "кегэ", "информатика кегэ", "python", "программирование"}:
        norm_subj = "inf"
    elif subj_lower in {"math", "mathematics", "математика"}:
        norm_subj = "math"
    elif any(k in combined for k in ("информат", "informatics", "kege", "кегэ", "python", "программир")):
        norm_subj = "inf"
    elif any(k in combined for k in ("математ", "math")):
        norm_subj = "math"

    norm_level = ""
    if raw_level in {"prof", "base"}:
        norm_level = raw_level
    elif any(k in combined for k in ("профил", "profile", "prof")):
        norm_level = "prof"
    elif any(k in combined for k in ("баз", "base")):
        norm_level = "base"

    if norm_subj == "inf":
        canonical_name = "Информатика"
    elif norm_subj == "math":
        canonical_name = "Математика"
    elif raw_subj and raw_subj.lower() not in _GENERIC_ENROLLMENT_MARKERS:
        canonical_name = raw_subj
    elif title:
        canonical_name = title.strip()
    else:
        canonical_name = "Информатика"

    return norm_exam, norm_subj, norm_level, canonical_name


def format_direction_label(
    exam: str,
    subject_code: str,
    level: str = "",
    fallback_name: str | None = None,
) -> str:
    """Build clean Russian direction label, e.g. 'ЕГЭ — Математика'."""
    subj_label = _SUBJECT_LABELS.get(subject_code) or (fallback_name or "").strip()
    exam_label = _EXAM_LABELS.get(exam, "")
    level_label = _LEVEL_LABELS.get(level, "")
    if exam_label and subj_label:
        base = f"{exam_label} — {subj_label}"
    elif subj_label:
        base = subj_label
    elif exam_label:
        base = exam_label
    else:
        base = "Информатика"
    if level_label and level_label.lower() not in base.lower():
        return f"{base} ({level_label})"
    return base


def _format_balance_label(lessons_remaining: int | None, is_unlimited: bool) -> str | None:
    if is_unlimited:
        return "Без лимита"
    if lessons_remaining is not None:
        return f"{int(lessons_remaining)} ур."
    return None


def _build_course_lookup() -> list[tuple[Course, tuple[str, str, str, str]]]:
    try:
        courses = Course.query.filter_by(is_active=True).order_by(Course.id.asc()).all()
    except Exception:
        return []
    out = []
    for c in courses:
        tokens = normalize_direction_tokens(title=c.title, slug=c.slug)
        out.append((c, tokens))
    return out


def _match_exam_course_for_direction(
    exam: str,
    subject_code: str,
    level: str,
    enrolled_courses: list[tuple[Course, tuple[str, str, str, str]]],
    all_courses: list[tuple[Course, tuple[str, str, str, str]]],
) -> Optional[Course]:
    """Find best ExamCourses match prioritizing student's active StudentCourseEnrollment."""
    for pool in (enrolled_courses, all_courses):
        best = None
        best_score = -1
        for course_obj, (c_exam, c_subj, c_lvl, _c_name) in pool:
            if not subject_code or c_subj != subject_code:
                continue
            if exam and c_exam and c_exam != exam:
                continue
            score = 1
            if exam and c_exam == exam:
                score += 4
            if level and c_lvl == level:
                score += 2
            if "qa" in (course_obj.slug or "").lower():
                score -= 1
            if score > best_score:
                best = course_obj
                best_score = score
        if best is not None:
            return best
    return None


def _is_tutor_specific_subject(raw_subject: str | None) -> bool:
    s = (raw_subject or "").strip()
    if not s:
        return False
    return s.lower() not in _GENERIC_ENROLLMENT_MARKERS


def get_student_direction_options(
    student: Optional[Student],
    *,
    actor_user: Optional[User] = None,
    target_teacher_id: Optional[int] = None,
    preloaded_enrs: Optional[list[Enrollment]] = None,
    preloaded_subs: Optional[list[UserSubscription]] = None,
    preloaded_course_enrs: Optional[list[StudentCourseEnrollment]] = None,
    preloaded_courses: Optional[dict[str, Course]] = None,
) -> list[dict[str, Any]]:
    """Return all authoritative study directions available for scheduling this student.

    Combines active UserSubscriptions (tariff balances), active StudentCourseEnrollments
    (ExamCourses), and non-archived tutor Enrollments without allowing unauthorized tutors
    or arbitrary free-text subjects.
    """
    if not student:
        return []

    eff_teacher_id: Optional[int] = int(target_teacher_id) if target_teacher_id else None
    if eff_teacher_id is None and actor_user is not None and getattr(actor_user, "is_authenticated", False):
        if getattr(actor_user, "is_tutor", None) and actor_user.is_tutor():
            eff_teacher_id = int(actor_user.id)
        elif is_creator_or_admin(actor_user):
            eff_teacher_id = int(actor_user.id)

    # 1. Inspect tutor enrollments for tutor-specific subject scoping
    all_enrs: list[Enrollment] = []
    if preloaded_enrs is not None:
        all_enrs = preloaded_enrs
    elif student.user_id:
        all_enrs = (
            Enrollment.query.filter(
                Enrollment.student_id == student.user_id,
                Enrollment.status != "archived",
            )
            .order_by(Enrollment.enrollment_id.asc())
            .all()
        )

    teacher_specific_subjects: set[str] = set()
    teacher_specific_codes: set[str] = set()
    is_mentor_for_student = bool(
        eff_teacher_id and student.mentor_id and int(student.mentor_id) == int(eff_teacher_id)
    )
    is_admin_or_creator_actor = bool(actor_user and is_creator_or_admin(actor_user))
    if eff_teacher_id:
        for e in all_enrs:
            if e.tutor_id and int(e.tutor_id) == int(eff_teacher_id) and _is_tutor_specific_subject(e.subject):
                _ex, _sc, _lv, _nm = normalize_direction_tokens(subject=e.subject)
                teacher_specific_subjects.add(_nm)
                if _sc:
                    teacher_specific_codes.add(_sc)

    # 2. Active non-expired UserSubscriptions (lessons-capable or unspecified allow_lessons)
    now = _now_utc_naive()
    sub_grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
    if student.user_id:
        if preloaded_subs is not None:
            subs = preloaded_subs
        else:
            subs = (
                UserSubscription.query.options(joinedload(UserSubscription.plan))
                .filter_by(user_id=student.user_id, status="active")
                .order_by(UserSubscription.ends_at.desc().nullslast(), UserSubscription.subscription_id.desc())
                .all()
            )
        for sub in subs:
            if sub.ends_at and sub.ends_at < now:
                continue
            plan = sub.plan if sub.plan_id else None
            if plan is not None and plan.allow_lessons is False:
                continue
            raw_exam = (sub.exam or (plan.exam if plan else "") or "").strip()
            raw_subj = (sub.subject or (plan.subject if plan else "") or "").strip()
            raw_level = (sub.level or (plan.level if plan else "") or "").strip()
            if not raw_exam and not raw_subj:
                # General balance subscription without explicit direction metadata
                continue
            norm_exam, norm_subj, norm_level, canonical_name = normalize_direction_tokens(
                exam=raw_exam, subject=raw_subj, level=raw_level
            )
            key_tuple = (norm_exam, norm_subj, norm_level)
            entry = sub_grouped.setdefault(
                key_tuple,
                {
                    "exam": norm_exam,
                    "subject_code": norm_subj,
                    "level": norm_level,
                    "subject": canonical_name,
                    "lessons_remaining": 0,
                    "is_unlimited": False,
                    "subscription_ids": [],
                },
            )
            entry["subscription_ids"].append(int(sub.subscription_id))
            if sub.lessons_remaining is None:
                entry["is_unlimited"] = True
            else:
                entry["lessons_remaining"] += max(0, int(sub.lessons_remaining))

    # 3. Active StudentCourseEnrollments
    all_courses = preloaded_courses if preloaded_courses is not None else _build_course_lookup()
    if preloaded_course_enrs is not None:
        enrolled_rows = preloaded_course_enrs
    else:
        enrolled_rows = (
            StudentCourseEnrollment.query.options(joinedload(StudentCourseEnrollment.course))
            .filter(
                StudentCourseEnrollment.student_id == student.student_id,
                StudentCourseEnrollment.is_active.is_(True),
            )
            .order_by(StudentCourseEnrollment.id.asc())
            .all()
        )
    enrolled_courses: list[tuple[Course, tuple[str, str, str, str]]] = []
    for sce in enrolled_rows:
        if sce.course and sce.course.is_active:
            enrolled_courses.append((sce.course, normalize_direction_tokens(title=sce.course.title, slug=sce.course.slug)))

    options_map: dict[tuple[str, str, str], dict[str, Any]] = {}

    # Seed from active paid subscriptions first
    for key_tuple, sdata in sub_grouped.items():
        exam, subj_code, lvl = key_tuple
        matched_course = _match_exam_course_for_direction(exam, subj_code, lvl, enrolled_courses, all_courses)
        course_key = "|".join((exam, subj_code, lvl))
        label = format_direction_label(exam, subj_code, lvl, fallback_name=sdata["subject"])
        rem = None if sdata["is_unlimited"] else int(sdata["lessons_remaining"])
        options_map[key_tuple] = {
            "key": course_key,
            "subject": sdata["subject"],
            "label": label,
            "exam": exam,
            "subject_code": subj_code,
            "level": lvl,
            "exam_course_id": int(matched_course.id) if matched_course else None,
            "course_title": matched_course.title if matched_course else None,
            "lessons_remaining": rem,
            "is_unlimited": bool(sdata["is_unlimited"]),
            "balance_label": _format_balance_label(rem, bool(sdata["is_unlimited"])),
            "source": "subscription",
        }

    # Add/merge from active StudentCourseEnrollment
    for course_obj, (c_exam, c_subj, c_lvl, c_name) in enrolled_courses:
        already_covered = any(
            (ok_subj == c_subj and (not ok_ex or not c_exam or ok_ex == c_exam))
            for (ok_ex, ok_subj, _ok_lv) in options_map
        )
        if already_covered:
            # Attach exam_course_id if existing subscription entry lacked one
            for (ok_ex, ok_subj, ok_lv), existing in options_map.items():
                if ok_subj == c_subj and (not ok_ex or not c_exam or ok_ex == c_exam):
                    if existing["exam_course_id"] is None:
                        existing["exam_course_id"] = int(course_obj.id)
                        existing["course_title"] = course_obj.title
            continue

        # Do not clutter subscription-managed student with unbilled "Программирование" if ege|inf already exists;
        # otherwise include enrolled course cleanly.
        if (course_obj.slug or "").lower() == "programming" and any(k[1] == "inf" for k in options_map):
            continue

        key_tuple = (c_exam, c_subj, c_lvl)
        course_key = "|".join(key_tuple)
        label = format_direction_label(c_exam, c_subj, c_lvl, fallback_name=course_obj.title)
        options_map[key_tuple] = {
            "key": course_key,
            "subject": c_name,
            "label": label,
            "exam": c_exam,
            "subject_code": c_subj,
            "level": c_lvl,
            "exam_course_id": int(course_obj.id),
            "course_title": course_obj.title,
            "lessons_remaining": None,
            "is_unlimited": False,
            "balance_label": None,
            "source": "course_enrollment",
        }

    # Merge explicit Enrollment contracts (preserves legacy multi-teacher setups without subscriptions)
    relevant_enrs = (
        [e for e in all_enrs if e.tutor_id and int(e.tutor_id) == int(eff_teacher_id)]
        if (eff_teacher_id and not is_admin_or_creator_actor and not is_mentor_for_student)
        else all_enrs
    )
    for enr in relevant_enrs:
        if not _is_tutor_specific_subject(enr.subject):
            continue
        e_exam, e_subj, e_lvl, e_name = normalize_direction_tokens(subject=enr.subject)
        already_covered = any(
            (ok_subj == e_subj and (not ok_ex or not e_exam or ok_ex == e_exam))
            or opt["subject"].lower() == e_name.lower()
            for (ok_ex, ok_subj, _ok_lv), opt in options_map.items()
        )
        if not already_covered:
            key_tuple = (e_exam, e_subj or e_name.lower(), e_lvl)
            matched_course = _match_exam_course_for_direction(e_exam, e_subj, e_lvl, enrolled_courses, all_courses)
            options_map[key_tuple] = {
                "key": "|".join(key_tuple),
                "subject": e_name,
                "label": format_direction_label(e_exam, e_subj, e_lvl, fallback_name=e_name)
                if e_subj
                else e_name,
                "exam": e_exam,
                "subject_code": e_subj,
                "level": e_lvl,
                "exam_course_id": int(matched_course.id) if matched_course else None,
                "course_title": matched_course.title if matched_course else None,
                "lessons_remaining": None,
                "is_unlimited": False,
                "balance_label": None,
                "source": "enrollment",
            }

    options = list(options_map.values())

    # If a specific non-mentor non-admin tutor has explicit subject contracts (e.g., CS tutor vs Math tutor),
    # restrict options strictly to that tutor's contracted subjects.
    if eff_teacher_id and not is_admin_or_creator_actor and not is_mentor_for_student and teacher_specific_subjects:
        filtered = [
            opt
            for opt in options
            if opt["subject"] in teacher_specific_subjects
            or (opt["subject_code"] and opt["subject_code"] in teacher_specific_codes)
        ]
        if filtered:
            options = filtered

    # Final fallback for legacy student cards without subscriptions/courses/enrollments
    if not options:
        cat = (student.category or "").strip()
        f_exam, f_subj, f_lvl, f_name = normalize_direction_tokens(title=cat or "Информатика")
        if not f_subj:
            f_subj = "inf"
            f_name = "Информатика"
        matched_course = _match_exam_course_for_direction(f_exam, f_subj, f_lvl, enrolled_courses, all_courses)
        bal = int(student.lessons_balance) if student.lessons_balance is not None else None
        options.append({
            "key": "|".join((f_exam, f_subj, f_lvl)),
            "subject": f_name,
            "label": format_direction_label(f_exam, f_subj, f_lvl, fallback_name=f_name),
            "exam": f_exam,
            "subject_code": f_subj,
            "level": f_lvl,
            "exam_course_id": int(matched_course.id) if matched_course else None,
            "course_title": matched_course.title if matched_course else None,
            "lessons_remaining": bal,
            "is_unlimited": False,
            "balance_label": _format_balance_label(bal, False),
            "source": "fallback",
        })

    options.sort(key=lambda o: ({"inf": 0, "math": 1}.get(o["subject_code"], 2), o["label"]))
    return options


def resolve_lesson_direction(
    student: Optional[Student],
    *,
    actor_user: Optional[User] = None,
    target_teacher_id: Optional[int] = None,
    requested_subject: Optional[str] = None,
    requested_exam_course_id: Optional[int] = None,
    requested_course_key: Optional[str] = None,
    lesson_type: Optional[str] = None,
) -> dict[str, Any]:
    """Validate and resolve a requested direction against allowed student/teacher options.

    Raises ValueError with user-friendly Russian message when direction/course is invalid.
    """
    options = get_student_direction_options(
        student,
        actor_user=actor_user,
        target_teacher_id=target_teacher_id,
    )
    if not options:
        raise ValueError("Для ученика не найдены доступные учебные направления.")

    req_subj = (requested_subject or "").strip()
    req_key = (requested_course_key or "").strip()
    req_cid: Optional[int] = None
    if requested_exam_course_id not in (None, "", 0, "0"):
        try:
            req_cid = int(requested_exam_course_id)
        except (TypeError, ValueError) as exc:
            raise ValueError("Некорректный идентификатор учебного направления.") from exc
        if req_cid <= 0:
            raise ValueError("Некорректный идентификатор учебного направления.")

    # 1. Exact course_key match
    if req_key:
        for opt in options:
            if opt["key"] == req_key:
                if req_cid is not None and opt["exam_course_id"] is not None and int(opt["exam_course_id"]) != req_cid:
                    raise ValueError("Переданный курс не соответствует выбранному направлению ученика.")
                return opt
        available = ", ".join(o["label"] for o in options)
        raise ValueError(f"Выбранное направление недоступно для данного ученика (доступно: {available}).")

    # 2. Exact exam_course_id match
    if req_cid is not None:
        course_obj = db.session.get(Course, req_cid)
        if not course_obj or not course_obj.is_active:
            raise ValueError("Выбранное учебное направление не найдено или неактивно.")
        for opt in options:
            if opt["exam_course_id"] is not None and int(opt["exam_course_id"]) == req_cid:
                return opt
        c_exam, c_subj, c_lvl, c_name = normalize_direction_tokens(title=course_obj.title, slug=course_obj.slug)
        for opt in options:
            if opt["subject_code"] and opt["subject_code"] == c_subj and (not opt["exam"] or not c_exam or opt["exam"] == c_exam):
                resolved = dict(opt)
                resolved["exam_course_id"] = int(course_obj.id)
                resolved["course_title"] = course_obj.title
                return resolved
        available = ", ".join(o["label"] for o in options)
        raise ValueError(
            f"Направление «{course_obj.title}» недоступно для данного ученика (доступно: {available})."
        )

    # 3. Requested subject string matching (supports canonical name, full label, or course title)
    if req_subj:
        req_lower = req_subj.lower().replace("ё", "е")
        for opt in options:
            candidates = {
                opt["subject"].lower().replace("ё", "е"),
                opt["label"].lower().replace("ё", "е"),
                opt["key"].lower(),
                (opt.get("course_title") or "").lower().replace("ё", "е"),
            }
            if req_lower in candidates:
                return opt

        # Try normalized exam/subject match (e.g. "ЕГЭ Математика" -> "ЕГЭ — Математика")
        r_exam, r_subj, r_lvl, r_name = normalize_direction_tokens(subject=req_subj, title=req_subj)
        if r_subj:
            for opt in options:
                if opt["subject_code"] == r_subj and (not r_exam or not opt["exam"] or opt["exam"] == r_exam):
                    return opt

        # Explicit trial / introductory / free lesson may pick an active official platform subject
        lt = (lesson_type or "").strip().lower()
        if lt in _TRIAL_LESSON_TYPES and r_subj in _SUBJECT_LABELS:
            all_courses = _build_course_lookup()
            matched = _match_exam_course_for_direction(r_exam, r_subj, r_lvl, [], all_courses)
            if matched is not None:
                return {
                    "key": "|".join((r_exam, r_subj, r_lvl)),
                    "subject": r_name,
                    "label": format_direction_label(r_exam, r_subj, r_lvl, fallback_name=r_name),
                    "exam": r_exam,
                    "subject_code": r_subj,
                    "level": r_lvl,
                    "exam_course_id": int(matched.id),
                    "course_title": matched.title,
                    "lessons_remaining": None,
                    "is_unlimited": False,
                    "balance_label": None,
                    "source": "trial",
                }

        available = ", ".join(o["label"] for o in options)
        raise ValueError(
            f"Предмет «{req_subj}» недоступен для данного ученика (доступно: {available})."
        )

    # 4. No explicit subject requested: auto-select single option (or primary option for legacy callers)
    return options[0]
