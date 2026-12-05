"""
Скрипт для поиска дубликатов уроков в базе данных
Находит совпадения по студенту, времени до минуты и теме урока
"""
import sys
import os
from datetime import timedelta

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

def find_duplicate_lessons(dry_run=True, same_day_only=True, confirm_target=None, max_delete=10):
    """
    Находит дубликаты уроков
    
    Args:
        dry_run: Если True, только показывает дубликаты, не удаляет их
        same_day_only: Сохранён для совместимости; удаление всегда использует точный fingerprint.
    """
    app = create_app()
    from safety_gate import require_disposable_database
    target_identity = require_disposable_database(
        app.config.get('SQLALCHEMY_DATABASE_URI', ''),
        script_name='find_duplicate_lessons.py',
        apply=not dry_run,
        confirm_target=confirm_target,
    )
    if not dry_run:
        print(f'Applying exact-match cleanup to allowlisted target: {target_identity}')
    
    with app.app_context():
        lessons = Lesson.query.order_by(Lesson.student_id, Lesson.lesson_date).all()
        
        duplicates = []
        seen = {}  # {(student_id, minute, normalized_topic): [lesson_ids]}
        
        for lesson in lessons:
            if not lesson.lesson_date:
                continue
            lesson_minute = lesson.lesson_date.replace(second=0, microsecond=0)
            normalized_topic = ' '.join((lesson.topic or '').casefold().split())
            key = (lesson.student_id, lesson_minute, normalized_topic)
            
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
        
        if duplicates:
            print(f"\n🔍 Найдено {len(duplicates)} групп дубликатов:\n")
            
            total_duplicates = 0
            for dup in duplicates:
                print(f"👤 Студент: {dup['student_name']} (ID: {dup['student_id']})")
                print(f"   📅 Дата: {dup['lesson_date']}")
                print(f"   📚 Количество дубликатов: {dup['count']}")
                print(f"   🆔 ID уроков: {[l.lesson_id for l in dup['lessons']]}")
                print(f"   ⏰ Время уроков: {[l.lesson_date.strftime('%Y-%m-%d %H:%M') for l in dup['lessons']]}")
                print(f"   📊 Статусы: {[l.status for l in dup['lessons']]}")
                print()
                
                if not dry_run:
                    lessons_with_scores = []
                    for lesson in dup['lessons']:
                        fill_score = get_lesson_fill_score(lesson)
                        lessons_with_scores.append((lesson, fill_score))
                    
                    lessons_with_scores.sort(key=lambda x: (x[1], x[0].lesson_id), reverse=True)
                    
                    keep_lesson, keep_score = lessons_with_scores[0]
                    to_delete = [l for l, _ in lessons_with_scores[1:]]
                    
                    print(f"   ✅ Оставляем урок ID: {keep_lesson.lesson_id} (оценка заполненности: {keep_score})")
                    print(f"      Время: {keep_lesson.lesson_date.strftime('%Y-%m-%d %H:%M')}")
                    print(f"      Статус: {keep_lesson.status}")
                    print(f"      Тема: {keep_lesson.topic or 'нет'}")
                    print(f"   ❌ Удаляем уроки:")
                    for lesson, score in lessons_with_scores[1:]:
                        print(f"      ID: {lesson.lesson_id} (оценка: {score}, время: {lesson.lesson_date.strftime('%Y-%m-%d %H:%M')}, статус: {lesson.status})")
                    
                    for lesson in to_delete:
                        db.session.delete(lesson)
                        total_duplicates += 1
                
                print("-" * 60)
            
            if not dry_run:
                if total_duplicates > max_delete:
                    db.session.rollback()
                    print(f'Отказ: найдено {total_duplicates} кандидатов, предел пакета {max_delete}.')
                    return
                try:
                    db.session.commit()
                    print(f"\n✅ Успешно удалено {total_duplicates} дубликатов уроков")
                except Exception as e:
                    db.session.rollback()
                    print(f"\n❌ Ошибка при удалении дубликатов ({type(e).__name__})")
            else:
                print(f"\n⚠️  Режим dry-run: дубликаты не удалены")
                print(f"   Для применения нужен --apply и точное --confirm-target.")
        else:
            print("\n✅ Дубликатов не найдено")

if __name__ == '__main__':
    import argparse
    
    parser = argparse.ArgumentParser(description='Поиск и удаление дубликатов уроков')
    parser.add_argument('--apply', action='store_true', help='Удалить только точные совпадения в allowlisted test database')
    parser.add_argument('--confirm-target', help='Точная database identity из dry-run')
    parser.add_argument('--max-delete', type=int, default=10, help='Максимум удалений в одном запуске')
    args = parser.parse_args()
    
    if args.max_delete < 1 or args.max_delete > 10:
        parser.error('--max-delete must be between 1 and 10')
    find_duplicate_lessons(
        dry_run=not args.apply,
        confirm_target=args.confirm_target,
        max_delete=args.max_delete,
    )

