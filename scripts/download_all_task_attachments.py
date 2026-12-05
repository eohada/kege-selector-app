#!/usr/bin/env python3
"""
Скачивание всех вложений заданий с источника (kompege.ru) на хост.

Сохраняет файлы в uploads/task_attachments/<task_id>/<filename> и обновляет
attached_files в БД: добавляет path — локальный путь для скачивания.

Запуск:
  python scripts/download_all_task_attachments.py [--limit N] [--apply --confirm-target IDENTITY]
"""
from __future__ import annotations

import json
import os
import re
import sys
import time

import requests

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

ATTACHMENTS_DIR = 'uploads/task_attachments'
# URL path для локальных вложений (маршрут /attachments/task/<task_id>/<filename>)
ATTACHMENTS_URL_PREFIX = '/attachments/task'
USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/118.0.0.0 Safari/537.36'


def _safe_filename(name: str) -> str:
    """Безопасное имя файла."""
    if not name:
        return 'file'
    name = re.sub(r'[^\w\s.\-]', '_', name)
    return name.strip() or 'file'


def main():
    import argparse
    parser = argparse.ArgumentParser(description='Скачивание вложений заданий на хост')
    parser.add_argument('--limit', type=int, default=50, help='Макс. число заданий (1–100)')
    parser.add_argument('--apply', action='store_true', help='Скачать и записать только в allowlisted test database')
    parser.add_argument('--dry-run', action='store_true', help='Только показать план (режим по умолчанию)')
    parser.add_argument('--confirm-target', help='Точная database identity из dry-run')
    args = parser.parse_args()
    if args.apply and args.dry_run:
        parser.error('--apply and --dry-run cannot be combined')
    if args.limit < 1 or args.limit > 100:
        parser.error('--limit must be between 1 and 100')
    dry_run = not args.apply

    from app import create_app
    from app.models import db, Tasks
    from safety_gate import require_disposable_database

    app = create_app()
    target_identity = require_disposable_database(
        app.config.get('SQLALCHEMY_DATABASE_URI', ''),
        script_name='download_all_task_attachments.py',
        apply=args.apply,
        confirm_target=args.confirm_target,
    )
    print(f"Target: {target_identity}")
    with app.app_context():
        custom_root = (app.config.get('TASK_ATTACHMENTS_ROOT') or '').strip().rstrip(os.sep) or None
        if custom_root and os.path.isdir(custom_root):
            base_dir = custom_root
        else:
            root = app.root_path or os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
            base_dir = os.path.join(root, ATTACHMENTS_DIR.replace('/', os.sep))
        if args.apply:
            os.makedirs(base_dir, exist_ok=True)

        q = Tasks.query.filter(Tasks.attached_files.isnot(None)).order_by(Tasks.task_id.asc())
        q = q.limit(args.limit)
        tasks = q.all()

        total = len(tasks)
        if total == 0:
            print('Нет заданий с вложениями.')
            return 0

        downloaded = 0
        updated = 0
        errors = 0

        for i, task in enumerate(tasks):
            try:
                files = json.loads(task.attached_files or '[]')
            except Exception:
                files = []

            if not files:
                continue

            task_dir = os.path.join(base_dir, str(task.task_id))
            if args.apply:
                os.makedirs(task_dir, exist_ok=True)

            changed = False
            new_files = []
            files_created_for_task = []

            for f in files:
                if not isinstance(f, dict):
                    new_files.append(f)
                    continue
                url = (f.get('url') or f.get('href') or '').strip()
                if not url:
                    new_files.append(f)
                    continue
                if url.startswith('//'):
                    url = 'https:' + url
                elif url.startswith('/'):
                    url = 'https://kompege.ru' + url

                if not (url.startswith('https://kompege.ru') or url.startswith('http://kompege.ru')):
                    new_files.append(f)
                    continue

                name = (f.get('name') or f.get('text') or url.split('/')[-1].split('?')[0] or 'file').strip()
                safe_name = _safe_filename(name)
                if not safe_name:
                    safe_name = f"file_{hash(url) % 10**6}"
                local_path = os.path.join(task_dir, safe_name)
                rel_path = f"{ATTACHMENTS_URL_PREFIX}/{task.task_id}/{safe_name}"

                if f.get('path') and f.get('path').startswith(ATTACHMENTS_URL_PREFIX):
                    new_files.append(f)
                    continue

                if dry_run:
                    print(f'  [dry-run] task_id={task.task_id}: {url} -> {rel_path}')
                    downloaded += 1
                    changed = True
                    continue

                if os.path.exists(local_path):
                    print(f'  task_id={task.task_id} {safe_name}: existing file preserved; skipping', file=sys.stderr)
                    errors += 1
                    new_files.append(f)
                    continue

                try:
                    r = requests.get(url, stream=True, timeout=30, headers={'User-Agent': USER_AGENT})
                    r.raise_for_status()
                    with open(local_path, 'xb') as out:
                        files_created_for_task.append(local_path)
                        for chunk in r.iter_content(chunk_size=8192):
                            if chunk:
                                out.write(chunk)
                    new_entry = dict(f)
                    new_entry['path'] = rel_path
                    new_entry['url'] = url
                    new_entry['name'] = name
                    new_files.append(new_entry)
                    downloaded += 1
                    changed = True
                except Exception as e:
                    if os.path.exists(local_path) and local_path in files_created_for_task:
                        try:
                            os.remove(local_path)
                        except OSError:
                            pass
                    print(f'  task_id={task.task_id} {safe_name}: download failed ({type(e).__name__})', file=sys.stderr)
                    errors += 1
                    new_files.append(f)

                time.sleep(0.3)

            if changed and args.apply:
                task.attached_files = json.dumps(new_files, ensure_ascii=False)
                updated += 1
                try:
                    db.session.commit()
                except Exception as exc:
                    db.session.rollback()
                    for created_path in files_created_for_task:
                        try:
                            os.remove(created_path)
                        except OSError:
                            pass
                    updated -= 1
                    errors += 1
                    print(f'  task_id={task.task_id}: database update failed ({type(exc).__name__}); new files removed', file=sys.stderr)

            if (i + 1) % 20 == 0:
                print(f'  [{i+1}/{total}] downloaded={downloaded}, updated={updated}, errors={errors}')

        print(f'\n[OK] Скачано файлов: {downloaded}, обновлено заданий: {updated}, ошибок: {errors}')
        if dry_run:
            print('  (dry-run: файлы и БД не изменены)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
