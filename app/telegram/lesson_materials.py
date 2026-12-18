"""Resolve registered lesson files without accepting client supplied paths."""
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from flask import current_app


def _file(root, name):
    if not name or name in {'.', '..'} or '/' in name or '\\' in name or '\x00' in name:
        return None
    root = Path(root).resolve()
    path = (root / name).resolve()
    return path if path.parent == root and path.is_file() else None


def _label(value):
    return ''.join(c for c in str(value).replace('\\', '/').rsplit('/', 1)[-1] if c.isprintable())[:180] or 'Материал'


def registered_files(lesson):
    configured = (current_app.config.get('LESSON_UPLOAD_ROOT') or '').strip()
    base = Path(configured) if configured else Path(current_app.root_path).parent / 'uploads' / 'lessons'
    legacy = Path(current_app.root_path) / 'static' / 'uploads' / 'lessons' / str(lesson.lesson_id)
    rows = lesson.materials or []
    if isinstance(rows, str):
        try:
            rows = json.loads(rows)
        except ValueError:
            rows = []
    result = []
    for index, row in enumerate(rows if isinstance(rows, list) else []):
        if not isinstance(row, dict):
            continue
        stored = str(row.get('storage_path') or '').replace('\\', '/').rsplit('/', 1)[-1]
        if not stored:
            stored = urlsplit(str(row.get('url') or '')).path.rsplit('/', 1)[-1]
        path = _file(base / str(lesson.lesson_id), stored) or _file(legacy, stored)
        if path:
            result.append((f'm:{index}', _label(row.get('name') or stored), path))
    for attachment in lesson.attachments:
        # Course files can be inherited by a cloned lesson. Only accept the
        # exact platform course storage layout recorded on the attachment.
        match = re.fullmatch(r'/static/uploads/courses/(\d+)/lessons/(\d+)/([^/\\]+)', attachment.file_path or '')
        if not match:
            continue
        course_id, lesson_id, name = match.groups()
        root = Path(current_app.root_path) / 'static' / 'uploads' / 'courses' / course_id / 'lessons' / lesson_id
        path = _file(root, name)
        if path:
            result.append((f'a:{attachment.id}', _label(attachment.file_name or name), path))
    return result


def public_files(lesson):
    return [{'id': key, 'name': name} for key, name, _ in registered_files(lesson)]


def find_file(lesson, key):
    if not isinstance(key, str) or not re.fullmatch(r'[ma]:\d{1,12}', key):
        return None
    return next(((path, name) for ident, name, path in registered_files(lesson) if ident == key), None)
