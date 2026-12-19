"""Serve only registered local task attachments within an authorized submission."""
from pathlib import Path

from flask import current_app

from app.utils.jinja_filters import normalize_task_attachments


def entries(task):
    return [{'index': i, 'name': str(entry['name'])[:180]}
            for i, entry in enumerate(normalize_task_attachments(task.attached_files))
            if entry['is_local'] and entry.get('name') and local_file(task, i)]


def local_file(task, index):
    rows = normalize_task_attachments(task.attached_files)
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(rows):
        return None
    entry = rows[index]
    if not entry.get('is_local'):
        return None
    path = str(entry.get('path') or '').replace('\\', '/').split('?', 1)[0]
    name = path.rsplit('/', 1)[-1]
    if not name or name in {'.', '..'} or '\x00' in name:
        return None
    root = Path(current_app.config.get('TASK_ATTACHMENTS_ROOT') or
                (Path(current_app.root_path) / 'uploads' / 'task_attachments')).resolve()
    folder = (root / str(task.task_id)).resolve()
    file = (folder / name).resolve()
    if folder.parent != root or file.parent != folder or not file.is_file():
        return None
    display = ''.join(c for c in str(entry.get('name') or name).replace('\\', '/').rsplit('/', 1)[-1] if c.isprintable())
    return file, display[:180] or name
