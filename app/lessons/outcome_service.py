"""Canonical unified lesson outcome service (v3.50.3).

Single source of truth used by BOTH:
- `lesson_studio_finish` (lesson room finish modal)
- `POST /api/teacher/analytics/lessons/<id>/outcome` (Analytics 360° Lesson Drawer)

Public (visible to student & parent):
- completed (list[str])      — Освоено
- repeat (list[str])         — Повторить
- homework (str)             — Домашнее задание
- next_action (str)          — Следующий шаг / рекомендация
- mastery (str)              — Степень усвоения: confident | in_progress | needs_practice
- comprehension_score (int)  — Понимание материала: 1..5

Private (visible ONLY to teacher / admin):
- private_note (str)         — Личная заметка преподавателя
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm.attributes import flag_modified

from app.models import Lesson, LessonOutcome, db

STUDIO_OUTCOME_PREFIX = 'Итог индивидуального урока:'

MASTERY_CANONICAL_LABELS = {
    'confident': 'Уверенно',
    'in_progress': 'В процессе',
    'needs_practice': 'Нужна практика',
}

_MASTERY_LEGACY_MAP = {
    'high': 'confident',
    'good': 'confident',
    'confident': 'confident',
    'уверенно': 'confident',
    'medium': 'in_progress',
    'partial': 'in_progress',
    'in_progress': 'in_progress',
    'в процессе': 'in_progress',
    'low': 'needs_practice',
    'needs_work': 'needs_practice',
    'needs_practice': 'needs_practice',
    'нужна практика': 'needs_practice',
}


def normalize_mastery(raw: Any) -> str:
    v = str(raw or '').strip().lower()
    if not v:
        return ''
    return _MASTERY_LEGACY_MAP.get(v, '')


def mastery_label(raw: Any) -> str:
    key = normalize_mastery(raw)
    return MASTERY_CANONICAL_LABELS.get(key, '') if key else ''


def parse_text_list(val: Any, *, max_items: int = 30, max_len: int = 500) -> list[str] | None:
    if val is None:
        return None
    if isinstance(val, list):
        return [str(x).strip()[:max_len] for x in val if str(x).strip()][:max_items]
    text = str(val).replace('\r\n', '\n').replace('\r', '\n')
    parts = re.split(r'[\n;]+', text)
    return [p.strip()[:max_len] for p in parts if p.strip()][:max_items]


def strip_outcome_block_from_notes(notes_text: str) -> str:
    """Remove duplicate 'Итог индивидуального урока: ...' block(s) from Lesson.notes."""
    if not notes_text:
        return ''
    cleaned = re.sub(
        r'(?:^|\n{1,2})Итог индивидуального урока:.*?(?=(?:\n{2,}|\Z))',
        '',
        notes_text,
        flags=re.DOTALL,
    )
    return re.sub(r'\n{3,}', '\n\n', cleaned).strip()


def parse_legacy_outcome_block(notes_text: str) -> tuple[list[str], list[str], str, str]:
    """Parse completed/repeat/homework/next_action from legacy Lesson.notes text if _studio.outcome is absent."""
    if not notes_text or STUDIO_OUTCOME_PREFIX not in notes_text:
        return [], [], '', ''
    idx = notes_text.rfind(STUDIO_OUTCOME_PREFIX)
    block = notes_text[idx:].splitlines()
    completed: list[str] = []
    repeat: list[str] = []
    hw_parts: list[str] = []
    next_action = ''
    for ln in block[1:]:
        s = ln.strip()
        if not s:
            break
        low = s.lower()
        if low.startswith('освоено:'):
            completed = [x.strip() for x in re.split(r'[;,]', s.split(':', 1)[1]) if x.strip()]
        elif low.startswith('повторить:'):
            repeat = [x.strip() for x in re.split(r'[;,]', s.split(':', 1)[1]) if x.strip()]
        elif low.startswith('следующий шаг:'):
            next_action = s.split(':', 1)[1].strip()
        elif low.startswith('домашнее задание:'):
            hw_parts.append(s.split(':', 1)[1].strip())
        elif hw_parts:
            hw_parts.append(s)
    return completed, repeat, '\n'.join(hw_parts).strip(), next_action


def format_public_outcome_summary(outcome_dict: dict[str, Any]) -> str:
    completed = outcome_dict.get('completed') or []
    repeat = outcome_dict.get('repeat') or []
    homework = (outcome_dict.get('homework') or '').strip()
    next_action = (outcome_dict.get('next_action') or '').strip()
    m_lbl = mastery_label(outcome_dict.get('mastery'))
    comp_score = outcome_dict.get('comprehension_score')

    parts = [STUDIO_OUTCOME_PREFIX]
    if completed:
        parts.append('Освоено: ' + '; '.join(completed))
    if repeat:
        parts.append('Повторить: ' + '; '.join(repeat))
    if homework:
        parts.append('Домашнее задание: ' + homework)
    if next_action:
        parts.append('Следующий шаг: ' + next_action)
    if m_lbl:
        parts.append('Усвоение: ' + m_lbl)
    if comp_score:
        parts.append(f'Понимание: {comp_score}/5')
    return '\n'.join(parts)


def read_unified_lesson_outcome(lesson: Lesson, outcome_obj: LessonOutcome | None = None) -> dict[str, Any]:
    """Read the canonical expanded lesson outcome without duplicates or internal '_' garbage."""
    if outcome_obj is None:
        outcome_obj = LessonOutcome.query.filter_by(lesson_id=lesson.lesson_id).first()

    summaries = lesson.review_summaries if isinstance(lesson.review_summaries, dict) else {}
    studio = summaries.get('_studio') if isinstance(summaries.get('_studio'), dict) else {}
    st_outcome = studio.get('outcome') if isinstance(studio.get('outcome'), dict) else {}

    completed = [str(x).strip() for x in (st_outcome.get('completed') or []) if str(x).strip()]
    repeat = [str(x).strip() for x in (st_outcome.get('repeat') or []) if str(x).strip()]
    hw_text = str(st_outcome.get('homework') or '').strip()
    next_action = str(st_outcome.get('next_action') or '').strip()
    mastery_key = normalize_mastery(st_outcome.get('mastery'))
    comp_score = st_outcome.get('comprehension_score')
    studio_private_note = str(studio.get('teacher_private_note') or '').strip()

    raw_notes = (lesson.notes or '').strip()
    if not (completed or repeat or hw_text or next_action) and STUDIO_OUTCOME_PREFIX in raw_notes:
        p_comp, p_rep, p_hw, p_next = parse_legacy_outcome_block(raw_notes)
        completed = completed or p_comp
        repeat = repeat or p_rep
        hw_text = hw_text or p_hw
        next_action = next_action or p_next

    if outcome_obj:
        if not completed and outcome_obj.covered:
            cov = outcome_obj.covered
            if isinstance(cov, str) and cov.strip():
                completed = [cov.strip()]
            elif isinstance(cov, list):
                for item in cov:
                    if isinstance(item, str) and item.strip():
                        completed.append(item.strip())
                    elif isinstance(item, dict):
                        t = item.get('title') or item.get('topic') or item.get('name') or ''
                        if str(t).strip():
                            completed.append(str(t).strip())
        if not next_action and outcome_obj.next_action:
            next_action = str(outcome_obj.next_action).strip()
        if not mastery_key and outcome_obj.mastery:
            mastery_key = normalize_mastery(outcome_obj.mastery)
        if comp_score in (None, '') and outcome_obj.comprehension_score is not None:
            comp_score = int(outcome_obj.comprehension_score)

    try:
        comp_score_int = max(1, min(5, int(comp_score))) if comp_score not in (None, '') else None
    except (TypeError, ValueError):
        comp_score_int = None

    if not hw_text:
        hw_text = (lesson.homework or '').strip()

    outcome_private_note = (getattr(outcome_obj, 'teacher_note', None) or '').strip() if outcome_obj else ''
    private_parts: list[str] = []
    for candidate in (studio_private_note, outcome_private_note):
        if candidate and candidate not in private_parts:
            private_parts.append(candidate)
    private_note = '\n\n'.join(private_parts).strip()

    cleaned_lesson_notes = strip_outcome_block_from_notes(raw_notes)
    hw_result_notes = (lesson.homework_result_notes or '').strip()
    if hw_result_notes and STUDIO_OUTCOME_PREFIX in hw_result_notes:
        hw_result_notes = strip_outcome_block_from_notes(hw_result_notes)
    if hw_result_notes and hw_result_notes == cleaned_lesson_notes:
        hw_result_notes = ''

    published = bool(st_outcome.get('published')) or bool(
        completed or repeat or st_outcome.get('homework') or next_action or mastery_key or comp_score_int
    )

    return {
        'completed': completed,
        'completed_text': '; '.join(completed),
        'repeat': repeat,
        'repeat_text': '; '.join(repeat),
        'homework': hw_text,
        'next_action': next_action,
        'mastery': mastery_key,
        'mastery_label': MASTERY_CANONICAL_LABELS.get(mastery_key, ''),
        'comprehension_score': comp_score_int,
        'published': published,
        'private_note': private_note,
        'lesson_notes': cleaned_lesson_notes,
        'homework_result_notes': hw_result_notes,
        'homework_result_percent': lesson.homework_result_percent,
        'homework_status': (
            lesson.homework_status
            if lesson.homework_status and lesson.homework_status != 'not_assigned'
            else ''
        ),
    }


def save_unified_lesson_outcome(
    lesson: Lesson,
    payload: dict[str, Any],
    *,
    actor_user_id: int | None,
    save_content_snapshot: bool = False,
    deduplicate_notes: bool = True,
) -> tuple[LessonOutcome, dict[str, Any], str]:
    """Save the unified expanded lesson outcome synchronously into LessonOutcome + _studio.outcome + Lesson.homework."""
    completed = (
        parse_text_list(payload['completed'])
        if 'completed' in payload
        else (parse_text_list(payload['covered']) if 'covered' in payload else None)
    )
    repeat = parse_text_list(payload['repeat']) if 'repeat' in payload else None
    homework = str(payload.get('homework') or '').strip()[:10000] if 'homework' in payload else None
    next_action = str(payload.get('next_action') or '').strip()[:300] if 'next_action' in payload else None
    mastery_val = normalize_mastery(payload.get('mastery')) if 'mastery' in payload else None

    comp_score_set = 'comprehension_score' in payload
    comp_score_val: int | None = None
    if comp_score_set:
        raw_cs = payload.get('comprehension_score')
        if raw_cs not in (None, ''):
            try:
                comp_score_val = max(1, min(5, int(raw_cs)))
            except (TypeError, ValueError):
                comp_score_val = None

    private_note = (
        str(payload.get('private_note') or '').strip()[:10000]
        if 'private_note' in payload
        else (str(payload.get('teacher_note') or '').strip()[:10000] if 'teacher_note' in payload else None)
    )

    summaries = dict(lesson.review_summaries) if isinstance(lesson.review_summaries, dict) else {}
    studio = dict(summaries.get('_studio')) if isinstance(summaries.get('_studio'), dict) else {}
    st_outcome = dict(studio.get('outcome')) if isinstance(studio.get('outcome'), dict) else {}

    if completed is not None:
        st_outcome['completed'] = completed
    if repeat is not None:
        st_outcome['repeat'] = repeat
    if homework is not None:
        st_outcome['homework'] = homework
        if homework:
            lesson.homework = homework
    if next_action is not None:
        st_outcome['next_action'] = next_action
    if mastery_val is not None:
        st_outcome['mastery'] = mastery_val
    if comp_score_set:
        st_outcome['comprehension_score'] = comp_score_val

    has_public = bool(
        st_outcome.get('completed')
        or st_outcome.get('repeat')
        or st_outcome.get('homework')
        or st_outcome.get('next_action')
        or st_outcome.get('mastery')
        or st_outcome.get('comprehension_score')
    )
    st_outcome['published'] = has_public
    studio['outcome'] = st_outcome
    if private_note is not None:
        studio['teacher_private_note'] = private_note
    summaries['_studio'] = studio
    lesson.review_summaries = summaries
    flag_modified(lesson, 'review_summaries')

    if deduplicate_notes:
        base_raw = str(payload.get('lesson_notes')) if 'lesson_notes' in payload else (lesson.notes or '')
        cleaned = strip_outcome_block_from_notes(base_raw)
        lesson.notes = cleaned or None

    outcome_obj = LessonOutcome.query.filter_by(lesson_id=lesson.lesson_id).first()
    if not outcome_obj:
        outcome_obj = LessonOutcome(lesson_id=lesson.lesson_id, created_by_user_id=actor_user_id)
        db.session.add(outcome_obj)

    if completed is not None:
        outcome_obj.covered = completed
    if homework is not None:
        outcome_obj.homework_assigned = bool(homework)
    if next_action is not None:
        # LessonOutcome.next_action is VARCHAR(30) in schema — keep concise copy there, full string in _studio.outcome
        outcome_obj.next_action = next_action[:30] or None
    if mastery_val is not None:
        outcome_obj.mastery = mastery_val or None
    if comp_score_set:
        outcome_obj.comprehension_score = comp_score_val
    if private_note is not None:
        outcome_obj.teacher_note = private_note or None

    if save_content_snapshot:
        outcome_obj.content_snapshot = {
            'topic': lesson.topic,
            'content': lesson.content,
            'content_blocks': lesson.content_blocks,
            'materials': lesson.materials,
            'review_summaries': lesson.review_summaries,
            'task_ids': [item.task_id for item in lesson.homework_tasks],
        }

    db.session.flush()
    # Sync BooLinks from lesson outcome (public -> family_shared, private note -> private_teacher)
    if actor_user_id:
        try:
            from app.models import User
            from app.search.boolinks_service import sync_entity_links
            actor = db.session.get(User, int(actor_user_id))
            if actor:
                d_str = lesson.lesson_date.strftime('%d.%m.%Y') if lesson.lesson_date else ''
                lesson_title = f'Урок {d_str} · {lesson.topic or f"#{lesson.lesson_id}"}'.strip()
                lesson_url = f'/lesson/{lesson.lesson_id}/room'
                public_text = '\n'.join(
                    [
                        '\n'.join(st_outcome.get('completed') or []),
                        '\n'.join(st_outcome.get('repeat') or []),
                        str(st_outcome.get('homework') or ''),
                        str(st_outcome.get('next_action') or ''),
                    ]
                )
                sync_entity_links(
                    source_type='lesson',
                    source_id=str(lesson.lesson_id),
                    source_title=lesson_title,
                    source_url=lesson_url,
                    text=public_text,
                    actor_user=actor,
                    visibility='family_shared',
                    commit=False,
                )
                if private_note is not None:
                    sync_entity_links(
                        source_type='lesson_private',
                        source_id=str(lesson.lesson_id),
                        source_title=f'Личная заметка · {lesson_title}',
                        source_url=f'/teacher/analytics?mode=custom&student_ids={lesson.student_id}&tab=lessons&open_lesson={lesson.lesson_id}' if lesson.student_id else lesson_url,
                        text=private_note,
                        actor_user=actor,
                        visibility='private_teacher',
                        commit=False,
                    )
        except Exception:
            pass
    public_summary_text = format_public_outcome_summary(st_outcome) if has_public else ''
    return outcome_obj, st_outcome, public_summary_text
