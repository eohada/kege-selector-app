"""
Скрипт для поиска дубликатов уроков в базе данных
Находит совпадения по студенту, времени до минуты и теме урока
"""
import sys
import os
import json
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app, db
from app.models import Lesson, Student

def get_lesson_fill_score(lesson):
    """
    Вычисляет "оценку заполненности" урока
    Чем больше заполнено полей, тем выше оценка
    
    Returns:
        int: Оценка заполненности (0-100)
    """
    score = 0
    
    if lesson.status == 'completed':
        score += 40
    elif lesson.status == 'in_progress':
        score += 20
    elif lesson.status == 'planned':
        score += 5
    
    if lesson.topic and lesson.topic.strip():
        score += 15
    
    if lesson.notes and lesson.notes.strip():
        score += 15
    
    if lesson.homework and lesson.homework.strip():
        score += 15
    
    if lesson.homework_status and lesson.homework_status != 'not_assigned':
        score += 10
    
    if lesson.homework_result_percent is not None:
        score += 5
    
    return score

def _serialize_lesson(lesson):
    result = {}
    for column in Lesson.__table__.columns:
        value = getattr(lesson, column.name)
        result[column.name] = value.isoformat() if hasattr(value, 'isoformat') else value
    return result


def find_duplicate_lessons(
    dry_run=True,
    same_day_only=True,
    confirm_target=None,
    max_delete=10,
    lesson_ids=None,
    confirm_ids=None,
):
    """
    Находит дубликаты уроков
    
    Args:
        dry_run: Если True, только показывает дубликаты, не удаляет их
        same_day_only: Сохранён для совместимости; удаление всегда использует точный fingerprint.
    """
    if max_delete < 1 or max_delete > 10:
        print('max_delete must be between 1 and 10.', file=sys.stderr)
        return 2

    app = create_app()
    from safety_gate import require_disposable_database
    target_identity = require_disposable_database(
        app.config.get('SQLALCHEMY_DATABASE_URI', ''),
        script_name='find_duplicate_lessons.py',
        apply=not dry_run,
        confirm_target=confirm_target,
    )
    print(f"Target: {target_identity}; mode={'dry-run' if dry_run else 'apply'}")
    
    with app.app_context():
        lessons = Lesson.query.order_by(Lesson.student_id, Lesson.lesson_date).all()
        
        duplicates = []
        seen = {}  # {(student_id, minute, normalized_topic): [lesson_ids]}
        
        for lesson in lessons:
            if not lesson.lesson_date:
                continue
            exact_start = lesson.lesson_date
            normalized_topic = ' '.join((lesson.topic or '').casefold().split())
            key = (lesson.student_id, exact_start, normalized_topic)
            
            if key not in seen:
                seen[key] = []
            seen[key].append(lesson)
        
        for key, lesson_list in seen.items():
            if len(lesson_list) > 1:
                student_id, lesson_date, _normalized_topic = key
                student = Student.query.get(student_id)
                student_name = student.name if student else f"ID {student_id}"
                
                duplicates.append({
                    'student_id': student_id,
                    'student_name': student_name,
                    'lesson_date': lesson_date,
                    'lessons': lesson_list,
                    'count': len(lesson_list)
                })
        
        deletion_candidates = {}
        if duplicates:
            print(f"\n🔍 Найдено {len(duplicates)} групп дубликатов:\n")

            for dup in duplicates:
                print(f"👤 Студент: {dup['student_name']} (ID: {dup['student_id']})")
                print(f"   📅 Дата: {dup['lesson_date']}")
                print(f"   📚 Количество дубликатов: {dup['count']}")
                print(f"   🆔 ID уроков: {[l.lesson_id for l in dup['lessons']]}")
                print(f"   ⏰ Время уроков: {[l.lesson_date.strftime('%Y-%m-%d %H:%M') for l in dup['lessons']]}")
                print(f"   📊 Статусы: {[l.status for l in dup['lessons']]}")
                print()

                lessons_with_scores = [
                    (lesson, get_lesson_fill_score(lesson))
                    for lesson in dup['lessons']
                ]
                lessons_with_scores.sort(key=lambda item: (item[1], item[0].lesson_id), reverse=True)
                keep_lesson, keep_score = lessons_with_scores[0]
                candidates = [lesson for lesson, _score in lessons_with_scores[1:]]
                for lesson in candidates:
                    deletion_candidates[lesson.lesson_id] = lesson
                print(f"   ✅ Оставляем урок ID: {keep_lesson.lesson_id} (оценка заполненности: {keep_score})")
                print(f"      Время: {keep_lesson.lesson_date.strftime('%Y-%m-%d %H:%M:%S')}")
                print(f"      Статус: {keep_lesson.status}")
                print(f"      Тема: {keep_lesson.topic or 'нет'}")
                if candidates:
                    print("   ❌ Кандидаты на удаление (удаляются только после ручного выбора ID):")
                    for lesson, score in lessons_with_scores[1:]:
                        print(f"      ID: {lesson.lesson_id} (оценка: {score}, время: {lesson.lesson_date.strftime('%Y-%m-%d %H:%M:%S')}, статус: {lesson.status})")

                print("-" * 60)

            if dry_run:
                print(f"\n⚠️  Режим dry-run: дубликаты не удалены")
        else:
            print("\n✅ Дубликатов не найдено")

        if dry_run:
            print('   Для применения нужны --apply, точный --confirm-target и явные --lesson-id values.')
            return 0

        provided_ids = list(lesson_ids or [])
        selected_ids = sorted(set(provided_ids))
        if (
            not selected_ids
            or len(selected_ids) != len(provided_ids)
            or len(selected_ids) > max_delete
            or not set(selected_ids).issubset(deletion_candidates)
        ):
            print('Apply requires 1–max_delete exact candidate lesson IDs from this preview.', file=sys.stderr)
            return 2

        expected_confirmation = ','.join(str(value) for value in selected_ids)
        if confirm_ids != expected_confirmation:
            print(f'Pass --confirm-ids {expected_confirmation!r} to confirm this exact deletion batch.', file=sys.stderr)
            return 2

        selected = [deletion_candidates[lesson_id] for lesson_id in selected_ids]
        try:
            with tempfile.NamedTemporaryFile(
                mode='w', encoding='utf-8', prefix='boostudy-duplicate-lessons-', suffix='.json', delete=False
            ) as backup:
                json.dump([_serialize_lesson(lesson) for lesson in selected], backup, ensure_ascii=False, indent=2)
                backup_path = backup.name
        except Exception as exc:
            print(f'Could not create recovery snapshot ({type(exc).__name__}); no lessons deleted.', file=sys.stderr)
            return 1

        try:
            for lesson in selected:
                db.session.delete(lesson)
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            print(f'Deletion failed ({type(exc).__name__}); recovery snapshot retained at {backup_path}.', file=sys.stderr)
            return 1

        print(f"\n✅ Успешно удалено {len(selected)} дубликатов уроков")
        print(f'Recovery snapshot: {backup_path}')
        return 0

if __name__ == '__main__':
    import argparse
    
    parser = argparse.ArgumentParser(description='Поиск и удаление дубликатов уроков')
    parser.add_argument('--apply', action='store_true', help='Удалить только точные совпадения в allowlisted test database')
    parser.add_argument('--confirm-target', help='Точная database identity из dry-run')
    parser.add_argument('--lesson-id', type=int, action='append', dest='lesson_ids')
    parser.add_argument('--confirm-ids', help='Comma-separated exact lesson IDs from the preview')
    parser.add_argument('--max-delete', type=int, default=10, help='Максимум удалений в одном запуске')
    args = parser.parse_args()
    
    if args.max_delete < 1 or args.max_delete > 10:
        parser.error('--max-delete must be between 1 and 10')
    raise SystemExit(find_duplicate_lessons(
        dry_run=not args.apply,
        confirm_target=args.confirm_target,
        max_delete=args.max_delete,
        lesson_ids=args.lesson_ids,
        confirm_ids=args.confirm_ids,
    ))

