#!/usr/bin/env python3
"""
Экспорт всех заданий из продакшн-БД в JSON-файл.
Запускать НА СЕРВЕРЕ (где БД доступна по db:5432):

    cd /путь/к/проекту
    python scripts/export_tasks_from_prod.py

Результат: data/tasks_export.json
"""
import json
import os
import sys

OUTPUT_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data', 'tasks_export.json')


def main():
    db_url = os.environ.get('DATABASE_URL', '').strip()
    if not db_url:
        print("DATABASE_URL must be supplied through the environment")
        sys.exit(1)
    if os.environ.get('ALLOW_PRODUCTION_TASK_EXPORT') != '1':
        print("Set ALLOW_PRODUCTION_TASK_EXPORT=1 to authorize a production task export")
        sys.exit(1)

    try:
        import psycopg2
        import psycopg2.extras
    except ImportError:
        print("psycopg2 не установлен. Попробуй: pip install psycopg2-binary")
        sys.exit(1)

    print(f"Подключаюсь к БД...")
    try:
        conn = psycopg2.connect(db_url)
    except Exception:
        print("Ошибка подключения к БД; подробности подключения скрыты")
        sys.exit(1)

    cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    cur.execute("""
        SELECT
            task_id,
            task_number,
            task_group_id,
            site_task_id,
            source_url,
            content_html,
            answer,
            attached_files,
            difficulty_level,
            hints,
            source_prototype,
            course_id
        FROM "Tasks"
        ORDER BY task_number, task_id
    """)

    rows = cur.fetchall()
    cur.close()
    conn.close()

    tasks = []
    for row in rows:
        task = {}
        for key, value in row.items():
            if value is None:
                task[key] = None
            elif isinstance(value, (dict, list)):
                task[key] = value
            else:
                task[key] = str(value) if not isinstance(value, (int, float, bool)) else value
        tasks.append(task)

    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)

    with open(OUTPUT_PATH, 'w', encoding='utf-8') as f:
        json.dump(tasks, f, ensure_ascii=False, indent=2)

    by_number = {}
    for t in tasks:
        tn = t['task_number']
        by_number[tn] = by_number.get(tn, 0) + 1

    print(f"\nЭкспортировано {len(tasks)} заданий в {OUTPUT_PATH}")
    print(f"\nРаспределение по номерам:")
    for tn in sorted(by_number.keys()):
        print(f"  Задание {tn:2d}: {by_number[tn]:4d} шт.")


if __name__ == '__main__':
    main()
