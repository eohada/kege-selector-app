"""Private answer attachments shared by the website and Telegram."""
from __future__ import annotations

import hashlib
import os
import uuid
from pathlib import Path

from flask import current_app

from app.models import Answer, db
from app.assignments.answer_drafts import DraftError, owned_submission
from app.utils.timezone import utc_now

MAX_BYTES = 10 * 1024 * 1024
_MAGIC = {'.pdf': (b'%PDF-',), '.png': (b'\x89PNG\r\n\x1a\n',), '.jpg': (b'\xff\xd8\xff',),
          '.jpeg': (b'\xff\xd8\xff',), '.docx': (b'PK\x03\x04',), '.xlsx': (b'PK\x03\x04',)}
_TEXT = {'.txt', '.csv', '.json', '.py', '.tsv', '.dat', '.in', '.out'}


def attachment_root():
    configured = current_app.config.get('ANSWER_ATTACHMENTS_ROOT')
    return Path(configured or (Path(current_app.root_path) / 'uploads' / 'answer_attachments')).resolve()


def store_upload(actor, submission_id, raw_task_id, file):
    from app.assignments.routes import _can_student_edit_submission_task
    from app.telegram.assignment_access import positive_id
    sub = owned_submission(actor, submission_id)
    tid = positive_id(raw_task_id)
    task = next((t for t in sub.assignment.tasks if t.assignment_task_id == tid), None)
    if not task or not _can_student_edit_submission_task(sub, tid):
        raise DraftError('Задание недоступно для загрузки.', 403)
    raw_name = str(getattr(file, 'filename', '') or '').replace('\\', '/').split('/')[-1]
    name = ''.join(c for c in raw_name if c.isprintable())[:180]
    ext = Path(name).suffix.lower()
    if ext not in _MAGIC and ext not in _TEXT:
        raise DraftError('Тип файла не поддерживается.')
    content = file.stream.read(MAX_BYTES + 1)
    if not content or len(content) > MAX_BYTES:
        raise DraftError('Файл должен быть не больше 10 МБ.')
    if ext in _MAGIC and not content.startswith(_MAGIC[ext]):
        raise DraftError('Содержимое файла не соответствует типу.')
    if ext in _TEXT:
        try:
            content.decode('utf-8-sig')
        except UnicodeDecodeError as exc:
            raise DraftError('Текстовый файл должен быть в UTF-8.') from exc
        if b'\x00' in content:
            raise DraftError('Некорректный текстовый файл.')
    digest = hashlib.sha256(content).hexdigest()
    answer = next((a for a in sub.answers if a.assignment_task_id == tid), None)
    if not answer:
        answer = Answer(submission_id=sub.submission_id, assignment_task_id=tid, max_score=task.max_score)
        db.session.add(answer)
    files = list(answer.files) if isinstance(answer.files, list) else []
    existing = next((f for f in files if isinstance(f, dict) and f.get('sha256') == digest), None)
    if existing:
        return existing, None
    if len(files) >= 10:
        raise DraftError('К заданию можно прикрепить не более 10 файлов.')
    folder = attachment_root() / f'submission_{sub.submission_id}'
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    stored = uuid.uuid4().hex + ext
    path = folder / stored
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(content)
        entry = {'filename': stored, 'original_name': name, 'assignment_task_id': tid, 'sha256': digest}
        answer.files = files + [entry]
        answer.updated_at = utc_now()
        return entry, path
    except Exception:
        path.unlink(missing_ok=True)
        raise


def commit_upload(actor, submission_id, task_id, file):
    path = None
    try:
        entry, path = store_upload(actor, submission_id, task_id, file)
        db.session.commit()
        return entry
    except Exception:
        db.session.rollback()
        if path:
            path.unlink(missing_ok=True)
        raise
