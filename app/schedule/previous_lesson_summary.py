"""Read-only helper returning the previous lesson summary for the EXACT same subject."""
from __future__ import annotations

from zoneinfo import ZoneInfo


def _norm_subject(value: str | None) -> str:
    return ' '.join(str(value or '').strip().lower().split())


def subjects_match(current_lesson, candidate_lesson) -> bool:
    """Strict subject matching so Informatics and Math summaries never mix."""
    cur_subj = _norm_subject(getattr(current_lesson, 'subject', None))
    cand_subj = _norm_subject(getattr(candidate_lesson, 'subject', None))
    if cur_subj and cand_subj:
        return cur_subj == cand_subj
    cur_cid = getattr(current_lesson, 'course_id', None) or getattr(current_lesson, 'exam_course_id', None)
    cand_cid = getattr(candidate_lesson, 'course_id', None) or getattr(candidate_lesson, 'exam_course_id', None)
    if cur_cid is not None and cand_cid is not None:
        return int(cur_cid) == int(cand_cid)
    return cur_subj == cand_subj and not cur_subj


def pick_previous_lesson_summary(current_lesson, candidates, tz_name: str = 'Europe/Moscow') -> dict | None:
    """Pick the most recent previous completed/past lesson with the SAME subject and non-empty notes."""
    cur_dt = getattr(current_lesson, 'lesson_date', None)
    cur_sid = getattr(current_lesson, 'student_id', None)
    cur_id = getattr(current_lesson, 'lesson_id', None)
    if not cur_dt or not cur_sid:
        return None
    eligible = []
    for cand in candidates:
        if getattr(cand, 'lesson_id', None) == cur_id:
            continue
        if getattr(cand, 'student_id', None) != cur_sid:
            continue
        status = str(getattr(cand, 'status', '') or '').strip().lower()
        if status in {'cancelled', 'canceled', 'canceled_student'}:
            continue
        cand_dt = getattr(cand, 'lesson_date', None)
        if not cand_dt or cand_dt >= cur_dt:
            continue
        if not subjects_match(current_lesson, cand):
            continue
        notes = str(getattr(cand, 'notes', None) or '').strip()
        hw_notes = str(getattr(cand, 'homework_result_notes', None) or '').strip()
        if not notes and not hw_notes:
            continue
        eligible.append(cand)
    if not eligible:
        return None
    eligible.sort(key=lambda x: x.lesson_date, reverse=True)
    best = eligible[0]
    try:
        dt = best.lesson_date
        if dt.tzinfo is not None:
            dt = dt.astimezone(ZoneInfo(tz_name))
        date_label = dt.strftime('%d.%m')
    except Exception:
        date_label = str(best.lesson_date)[:10]
    return {
        'lesson_id': getattr(best, 'lesson_id', None),
        'date_label': date_label,
        'subject': getattr(best, 'subject', None) or '',
        'topic': getattr(best, 'topic', None) or '',
        'notes': str(getattr(best, 'notes', None) or '').strip(),
        'homework_result_notes': str(getattr(best, 'homework_result_notes', None) or '').strip(),
    }


def get_previous_lesson_summary(lesson, tz_name: str = 'Europe/Moscow') -> dict | None:
    from app.models import Lesson
    if not lesson or not getattr(lesson, 'student_id', None) or not getattr(lesson, 'lesson_date', None):
        return None
    candidates = (
        Lesson.query.filter(
            Lesson.student_id == lesson.student_id,
            Lesson.lesson_date < lesson.lesson_date,
            Lesson.lesson_id != lesson.lesson_id,
        )
        .order_by(Lesson.lesson_date.desc())
        .limit(40)
        .all()
    )
    return pick_previous_lesson_summary(lesson, candidates, tz_name=tz_name)
