"""Preview historical lesson candidates; delete only individually confirmed test records."""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import create_app, db
from core.db_models import Lesson
from safety_gate import require_disposable_database


def _candidate_query():
    return Lesson.query.filter(
        (
            (Lesson.lesson_date >= datetime(2024, 1, 1))
            & (Lesson.lesson_date < datetime(2025, 1, 1))
        )
        | (
            (Lesson.lesson_date >= datetime(2025, 9, 23))
            & (Lesson.lesson_date <= datetime(2025, 10, 5, 23, 59, 59))
        )
    ).order_by(Lesson.lesson_date, Lesson.lesson_id)


def _serialize_lesson(lesson):
    result = {}
    for column in Lesson.__table__.columns:
        value = getattr(lesson, column.name)
        result[column.name] = value.isoformat() if hasattr(value, 'isoformat') else value
    return result


def delete_wrong_lessons(*, apply=False, lesson_ids=None, confirm_target=None, confirm_ids=None):
    app = create_app()
    identity = require_disposable_database(
        app.config.get('SQLALCHEMY_DATABASE_URI', ''),
        script_name='delete_wrong_lessons.py',
        apply=apply,
        confirm_target=confirm_target,
    )
    selected_ids = sorted(set(lesson_ids or []))
    with app.app_context():
        candidates = _candidate_query().all()
        candidate_ids = {lesson.lesson_id for lesson in candidates}
        print(f'Target: {identity}; candidate count: {len(candidates)}')
        for lesson in candidates:
            print(f'candidate lesson_id={lesson.lesson_id} date={lesson.lesson_date.isoformat()}')
        if not apply:
            print('(dry-run: no lessons changed)')
            return 0
        if not selected_ids or len(selected_ids) > 10 or not set(selected_ids).issubset(candidate_ids):
            print('Apply requires 1–10 explicit lesson IDs from this preview.', file=sys.stderr)
            return 2
        confirmation = ','.join(str(value) for value in selected_ids)
        if confirm_ids != confirmation:
            print(f'Pass --confirm-ids {confirmation!r} to confirm this exact deletion batch.', file=sys.stderr)
            return 2

        selected = [lesson for lesson in candidates if lesson.lesson_id in set(selected_ids)]
        with tempfile.NamedTemporaryFile(
            mode='w', encoding='utf-8', prefix='boostudy-lesson-delete-', suffix='.json', delete=False
        ) as backup:
            json.dump([_serialize_lesson(lesson) for lesson in selected], backup, ensure_ascii=False, indent=2)
            backup_path = backup.name
        try:
            for lesson in selected:
                db.session.delete(lesson)
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            print(f'Deletion failed ({type(exc).__name__}); backup retained at {backup_path}.', file=sys.stderr)
            return 1
        print(f'Deleted {len(selected)} lessons. Recovery snapshot: {backup_path}')
        return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Preview and selectively remove historical lesson records')
    parser.add_argument('--apply', action='store_true', help='Delete an explicitly confirmed batch on a disposable test DB')
    parser.add_argument('--lesson-id', type=int, action='append', dest='lesson_ids')
    parser.add_argument('--confirm-target', help='Exact database identity from the preview')
    parser.add_argument('--confirm-ids', help='Comma-separated exact lesson IDs from the preview')
    args = parser.parse_args()
    raise SystemExit(delete_wrong_lessons(
        apply=args.apply,
        lesson_ids=args.lesson_ids,
        confirm_target=args.confirm_target,
        confirm_ids=args.confirm_ids,
    ))
