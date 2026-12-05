#!/usr/bin/env python3
"""
Импорт эталонного прототипа в банк заданий (таблица Tasks).

Если в JSON есть series_task_numbers (напр. [19, 20, 21]), создаёт или обновляет **три отдельных задания**
в БД. Повторный запуск обновляет те же задания (upsert по source_prototype).

Запуск:
  python scripts/import_prototype_to_tasks.py <path-to-prototype.json> [--apply --confirm-target IDENTITY]
"""
import os
import sys
import json
import argparse

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
PROTOTYPES_DIR = os.path.join(REPO_ROOT, 'data', 'reference_prototypes')


def main():
    parser = argparse.ArgumentParser(description='Импорт эталона в Tasks (серия 19–21 → три задания)')
    parser.add_argument('json_path', help='Путь к JSON эталонного прототипа')
    parser.add_argument('--apply', action='store_true', help='Записать только в allowlisted test database')
    parser.add_argument('--dry-run', action='store_true', help='Только показать план (режим по умолчанию)')
    parser.add_argument('--confirm-target', help='Точная database identity из dry-run')
    args = parser.parse_args()
    if args.apply and args.dry_run:
        parser.error('--apply and --dry-run cannot be combined')

    path = os.path.abspath(args.json_path)
    if not os.path.isfile(path):
        print(f'Файл не найден: {path}', file=sys.stderr)
        sys.exit(1)

    with open(path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    if not data.get('prototype') or not (data.get('prototype').get('text') or data.get('answer')):
        print('В JSON нужны prototype.text и answer.', file=sys.stderr)
        sys.exit(1)

    # Относительный путь от reference_prototypes для upsert
    try:
        rel = os.path.relpath(path, PROTOTYPES_DIR).replace('\\', '/')
    except ValueError:
        rel = os.path.basename(path)

    from app import create_app
    from app.models import db
    from core.db_models import Subject
    from app.utils.reference_import import run_import
    from safety_gate import require_disposable_database

    app = create_app()
    identity = require_disposable_database(
        app.config.get('SQLALCHEMY_DATABASE_URI', ''),
        script_name='import_prototype_to_tasks.py',
        apply=args.apply,
        confirm_target=args.confirm_target,
    )
    print(f"Target: {identity}; mode={'apply' if args.apply else 'dry-run'}")
    with app.app_context():
        subject = Subject.query.filter_by(slug='kege').first()
        if not subject:
            print('Предмет kege не найден. Запустите seed_analytics_kege.py.', file=sys.stderr)
            sys.exit(1)
        created, updated = run_import(data, rel, dry_run=not args.apply, db=db, subject=subject)
        if args.apply:
            db.session.commit()
        print(f'Создано: {created}, обновлено: {updated}')
        if not args.apply:
            print('(dry-run: в БД ничего не записано)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
