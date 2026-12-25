"""Wave 3 functional upgrade endpoints for BooStudy Control Center v3.16.0.

Covers:
  - /admin/topics: linked tasks inspector, task search, link/unlink, safe merge, bulk delete, CSV export
  - /admin/tester-entities: details w/ AuditLog, duplicate, toggle is_active, JSON edit, CSV export
  - /admin/ai-lab: lightweight status telemetry (db.session.remove before network, <= 2s timeout, no secrets), preview drawer
"""
from __future__ import annotations

import csv
import io
import logging
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone

from flask import Response, jsonify, request
from flask_login import current_user, login_required
from sqlalchemy import and_, delete, func, insert, or_, select

from app.admin import admin_bp
from app.models import AuditLog, db
from core.audit_logger import audit_logger
from core.db_models import (
    AiLabCodeJudgeRun,
    AiLabCodeJudgeTestSet,
    AiLabExperiment,
    AiLabKnowledgeEntry,
    AiLabKnowledgeSource,
    AiLabKnowledgeVersion,
    AiLabPromptVersion,
    AiLabProviderAttempt,
    Tasks,
    Tester,
    Topic,
    task_topics,
)

logger = logging.getLogger(__name__)

_TAG_RE = re.compile(r'<[^>]+>')
_WS_RE = re.compile(r'\s+')


def _require_admin():
    if not (current_user.is_authenticated and (current_user.is_admin() or current_user.is_creator())):
        return jsonify({'ok': False, 'success': False, 'message': 'Доступ запрещён'}), 403
    return None


def _parse_int_list(raw) -> list[int]:
    if not isinstance(raw, list):
        return []
    out: list[int] = []
    seen = set()
    for item in raw:
        try:
            v = int(item)
        except (TypeError, ValueError):
            continue
        if v > 0 and v not in seen:
            seen.add(v)
            out.append(v)
    return out


def _snippet(html: str | None, limit: int = 160) -> str:
    txt = _WS_RE.sub(' ', _TAG_RE.sub(' ', html or '')).strip()
    if len(txt) <= limit:
        return txt
    return txt[:limit - 1].rstrip() + '…'


def _fmt_dt(dt) -> str:
    if not dt:
        return '—'
    try:
        return dt.strftime('%d.%m.%Y %H:%M')
    except Exception:
        return str(dt)


def _csv_response(filename: str, headers: list[str], rows: list[list]) -> Response:
    buf = io.StringIO()
    buf.write('\ufeff')
    writer = csv.writer(buf, delimiter=';')
    writer.writerow(headers)
    for row in rows:
        writer.writerow(row)
    return Response(
        buf.getvalue(),
        mimetype='text/csv; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )


def _topic_task_count(topic_id: int) -> int:
    return int(
        db.session.execute(
            select(func.count()).select_from(task_topics).where(task_topics.c.topic_id == topic_id)
        ).scalar() or 0
    )


# ===========================================================================
# 1. TOPICS — INSPECTOR, SEARCH, LINK/UNLINK, SAFE MERGE, BULK DELETE, CSV
# ===========================================================================

@admin_bp.route('/admin/topics/<int:topic_id>/tasks', methods=['GET'])
@login_required
def admin_topic_tasks(topic_id: int):
    denied = _require_admin()
    if denied:
        return denied

    topic = db.session.get(Topic, topic_id)
    if not topic:
        return jsonify({'ok': False, 'message': 'Тема не найдена'}), 404

    rows = (
        db.session.query(Tasks)
        .join(task_topics, task_topics.c.task_id == Tasks.task_id)
        .filter(task_topics.c.topic_id == topic_id)
        .order_by(Tasks.task_number.asc(), Tasks.task_id.desc())
        .limit(200)
        .all()
    )
    items = [
        {
            'task_id': int(t.task_id),
            'task_number': int(t.task_number or 0),
            'snippet': _snippet(t.content_html, 150) or '—',
            'is_active': bool(t.is_active),
            'answer_preview': _snippet(t.answer, 40) if t.answer else '',
        }
        for t in rows
    ]
    return jsonify({
        'ok': True,
        'topic': {
            'topic_id': int(topic.topic_id),
            'name': topic.name,
            'description': topic.description or '',
            'tasks_count': _topic_task_count(topic_id),
        },
        'tasks': items,
        'truncated': _topic_task_count(topic_id) > len(items),
    })


@admin_bp.route('/admin/topics/search-tasks', methods=['GET'])
@login_required
def admin_topics_search_tasks():
    denied = _require_admin()
    if denied:
        return denied

    q = (request.args.get('q') or '').strip()
    task_number_raw = (request.args.get('task_number') or '').strip()
    exclude_topic_id = request.args.get('exclude_topic_id', type=int)

    query = Tasks.query
    if task_number_raw.isdigit():
        query = query.filter(Tasks.task_number == int(task_number_raw))
    if q:
        if q.lstrip('#').isdigit():
            tid = int(q.lstrip('#'))
            query = query.filter(or_(Tasks.task_id == tid, Tasks.content_html.ilike(f'%{q}%')))
        else:
            query = query.filter(Tasks.content_html.ilike(f'%{q}%'))

    tasks = query.order_by(Tasks.task_id.desc()).limit(25).all()
    linked_ids: set[int] = set()
    if exclude_topic_id and tasks:
        tids = [int(t.task_id) for t in tasks]
        existing = db.session.execute(
            select(task_topics.c.task_id).where(
                and_(task_topics.c.topic_id == exclude_topic_id, task_topics.c.task_id.in_(tids))
            )
        ).scalars().all()
        linked_ids = {int(x) for x in existing}

    return jsonify({
        'ok': True,
        'tasks': [
            {
                'task_id': int(t.task_id),
                'task_number': int(t.task_number or 0),
                'snippet': _snippet(t.content_html, 130) or '—',
                'is_active': bool(t.is_active),
                'already_linked': int(t.task_id) in linked_ids,
            }
            for t in tasks
        ],
    })


@admin_bp.route('/admin/topics/<int:topic_id>/tasks/link', methods=['POST'])
@login_required
def admin_topic_link_task(topic_id: int):
    denied = _require_admin()
    if denied:
        return denied

    topic = db.session.get(Topic, topic_id)
    if not topic:
        return jsonify({'ok': False, 'success': False, 'message': 'Тема не найдена'}), 404

    data = request.get_json(silent=True) or {}
    task_ids = _parse_int_list(data.get('task_ids'))
    single_id = data.get('task_id')
    if single_id is not None:
        try:
            v = int(single_id)
            if v > 0 and v not in task_ids:
                task_ids.append(v)
        except (TypeError, ValueError):
            pass

    if not task_ids:
        return jsonify({'ok': False, 'success': False, 'message': 'Не указаны ID задач'}), 400

    valid_tasks = [int(r[0]) for r in db.session.query(Tasks.task_id).filter(Tasks.task_id.in_(task_ids)).all()]
    if not valid_tasks:
        return jsonify({'ok': False, 'success': False, 'message': 'Задачи не найдены'}), 404

    try:
        already = set(
            int(x) for x in db.session.execute(
                select(task_topics.c.task_id).where(
                    and_(task_topics.c.topic_id == topic_id, task_topics.c.task_id.in_(valid_tasks))
                )
            ).scalars().all()
        )
        added = []
        for tid in valid_tasks:
            if tid not in already:
                db.session.execute(insert(task_topics).values(task_id=tid, topic_id=topic_id))
                added.append(tid)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Link task to topic failed topic_id=%s: %s', topic_id, exc)
        return jsonify({'ok': False, 'success': False, 'message': 'Ошибка привязки задачи'}), 500

    new_count = _topic_task_count(topic_id)
    if added:
        audit_logger.log(
            action='topic_task_link',
            entity='Topic',
            entity_id=topic_id,
            status='success',
            metadata={'topic_name': topic.name, 'added_task_ids': added, 'tasks_count': new_count},
        )
    return jsonify({
        'ok': True,
        'success': True,
        'added': added,
        'tasks_count': new_count,
        'message': f'Привязано задач: {len(added)}' if added else 'Задачи уже привязаны',
    })


@admin_bp.route('/admin/topics/<int:topic_id>/tasks/unlink', methods=['POST'])
@login_required
def admin_topic_unlink_task(topic_id: int):
    denied = _require_admin()
    if denied:
        return denied

    topic = db.session.get(Topic, topic_id)
    if not topic:
        return jsonify({'ok': False, 'success': False, 'message': 'Тема не найдена'}), 404

    data = request.get_json(silent=True) or {}
    try:
        task_id = int(data.get('task_id') or 0)
    except (TypeError, ValueError):
        task_id = 0
    if task_id <= 0:
        return jsonify({'ok': False, 'success': False, 'message': 'Некорректный ID задачи'}), 400

    try:
        res = db.session.execute(
            delete(task_topics).where(and_(task_topics.c.topic_id == topic_id, task_topics.c.task_id == task_id))
        )
        db.session.commit()
        removed = int(res.rowcount or 0)
    except Exception as exc:
        db.session.rollback()
        logger.error('Unlink task from topic failed topic_id=%s task_id=%s: %s', topic_id, task_id, exc)
        return jsonify({'ok': False, 'success': False, 'message': 'Ошибка отвязки задачи'}), 500

    new_count = _topic_task_count(topic_id)
    if removed:
        audit_logger.log(
            action='topic_task_unlink',
            entity='Topic',
            entity_id=topic_id,
            status='success',
            metadata={'topic_name': topic.name, 'task_id': task_id, 'tasks_count': new_count},
        )
    return jsonify({
        'ok': True,
        'success': True,
        'removed': removed,
        'tasks_count': new_count,
        'message': f'Задача #{task_id} отвязана' if removed else 'Связь не найдена',
    })


@admin_bp.route('/admin/topics/merge', methods=['POST'])
@login_required
def admin_topics_merge():
    denied = _require_admin()
    if denied:
        return denied

    data = request.get_json(silent=True) or {}
    try:
        source_id = int(data.get('source_topic_id') or 0)
        target_id = int(data.get('target_topic_id') or 0)
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'success': False, 'message': 'Некорректные ID тем'}), 400

    if source_id <= 0 or target_id <= 0 or source_id == target_id:
        return jsonify({'ok': False, 'success': False, 'message': 'Выберите две разные темы для объединения'}), 400

    src = db.session.get(Topic, source_id)
    tgt = db.session.get(Topic, target_id)
    if not src or not tgt:
        return jsonify({'ok': False, 'success': False, 'message': 'Одна из тем не найдена'}), 404

    src_name = src.name
    tgt_name = tgt.name
    try:
        src_tasks = set(
            int(x) for x in db.session.execute(
                select(task_topics.c.task_id).where(task_topics.c.topic_id == source_id)
            ).scalars().all()
        )
        tgt_tasks = set(
            int(x) for x in db.session.execute(
                select(task_topics.c.task_id).where(task_topics.c.topic_id == target_id)
            ).scalars().all()
        )
        to_move = sorted(src_tasks - tgt_tasks)
        for tid in to_move:
            db.session.execute(insert(task_topics).values(task_id=tid, topic_id=target_id))
        db.session.execute(delete(task_topics).where(task_topics.c.topic_id == source_id))
        db.session.delete(src)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Merge topics failed src=%s tgt=%s: %s', source_id, target_id, exc)
        return jsonify({'ok': False, 'success': False, 'message': 'Ошибка слияния тем'}), 500

    target_count = _topic_task_count(target_id)
    audit_logger.log(
        action='topics_merge',
        entity='Topic',
        entity_id=target_id,
        status='success',
        metadata={
            'source_topic_id': source_id,
            'source_name': src_name,
            'target_topic_id': target_id,
            'target_name': tgt_name,
            'moved_tasks_count': len(to_move),
            'deduped_count': len(src_tasks & tgt_tasks),
            'target_tasks_count': target_count,
        },
    )
    return jsonify({
        'ok': True,
        'success': True,
        'moved_count': len(to_move),
        'deduped_count': len(src_tasks & tgt_tasks),
        'target_topic_id': target_id,
        'target_tasks_count': target_count,
        'message': f'Тема «{src_name}» объединена с «{tgt_name}» (перенесено {len(to_move)} связей)',
    })


@admin_bp.route('/admin/topics/bulk-delete', methods=['POST'])
@login_required
def admin_topics_bulk_delete():
    denied = _require_admin()
    if denied:
        return denied

    data = request.get_json(silent=True) or {}
    topic_ids = _parse_int_list(data.get('topic_ids'))
    if not topic_ids:
        return jsonify({'ok': False, 'success': False, 'message': 'Не выбраны темы'}), 400

    try:
        topics = Topic.query.filter(Topic.topic_id.in_(topic_ids)).all()
        deleted_ids = [int(t.topic_id) for t in topics]
        deleted_names = [t.name for t in topics]
        if deleted_ids:
            db.session.execute(delete(task_topics).where(task_topics.c.topic_id.in_(deleted_ids)))
            for t in topics:
                db.session.delete(t)
            db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Bulk delete topics failed: %s', exc)
        return jsonify({'ok': False, 'success': False, 'message': 'Ошибка массового удаления тем'}), 500

    if deleted_ids:
        audit_logger.log(
            action='topics_bulk_delete',
            entity='Topic',
            status='success',
            metadata={'deleted_ids': deleted_ids, 'names': deleted_names[:20]},
        )
    return jsonify({
        'ok': True,
        'success': True,
        'deleted_ids': deleted_ids,
        'deleted': len(deleted_ids),
        'message': f'Удалено тем: {len(deleted_ids)}',
    })


@admin_bp.route('/admin/topics/export.csv', methods=['GET'])
@login_required
def admin_topics_export_csv():
    denied = _require_admin()
    if denied:
        return denied

    ids_raw = (request.args.get('ids') or '').strip()
    q = Topic.query
    if ids_raw:
        id_list = [int(x) for x in ids_raw.split(',') if x.strip().isdigit()]
        if id_list:
            q = q.filter(Topic.topic_id.in_(id_list))
    topics = q.order_by(Topic.topic_id.asc()).all()
    count_rows = (
        db.session.query(task_topics.c.topic_id, func.count(task_topics.c.task_id))
        .group_by(task_topics.c.topic_id)
        .all()
    )
    counts = {int(tid): int(cnt) for tid, cnt in count_rows}
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')
    rows = [
        [
            t.topic_id,
            t.name,
            (t.description or '').replace('\n', ' '),
            t.subject_id or '',
            counts.get(int(t.topic_id), 0),
            t.updated_at.strftime('%Y-%m-%d %H:%M:%S') if t.updated_at else '',
        ]
        for t in topics
    ]
    return _csv_response(
        f'boostudy_topics_{stamp}.csv',
        ['topic_id', 'name', 'description', 'subject_id', 'tasks_count', 'updated_at'],
        rows,
    )


# ===========================================================================
# 2. TESTER ENTITIES — DETAILS, DUPLICATE, TOGGLE, JSON EDIT, CSV EXPORT
# ===========================================================================

def _tester_to_dict(t: Tester, logs_count: int = 0) -> dict:
    return {
        'tester_id': t.tester_id,
        'name': t.name,
        'ip_address': t.ip_address or '',
        'user_agent': t.user_agent or '',
        'session_id': t.session_id or '',
        'is_active': bool(t.is_active),
        'first_seen': _fmt_dt(t.first_seen),
        'last_seen': _fmt_dt(t.last_seen),
        'logs_count': int(logs_count),
    }


@admin_bp.route('/admin/tester-entities/<tester_id>/details', methods=['GET'])
@login_required
def admin_tester_entity_details(tester_id: str):
    denied = _require_admin()
    if denied:
        return denied

    tester = db.session.get(Tester, tester_id)
    if not tester:
        return jsonify({'ok': False, 'message': 'Сущность не найдена'}), 404

    logs_count = int(AuditLog.query.filter_by(tester_id=tester_id).count())
    recent_logs = (
        AuditLog.query.filter_by(tester_id=tester_id)
        .order_by(AuditLog.id.desc())
        .limit(10)
        .all()
    )
    return jsonify({
        'ok': True,
        'entity': _tester_to_dict(tester, logs_count=logs_count),
        'audit_logs': [
            {
                'id': int(l.id),
                'action': str(l.action or ''),
                'entity': str(l.entity or '—'),
                'status': str(l.status or 'SUCCESS').upper(),
                'when': _fmt_dt(l.timestamp),
                'ip': str(l.ip_address or '—'),
            }
            for l in recent_logs
        ],
    })


@admin_bp.route('/admin/tester-entities/<tester_id>/update', methods=['POST'])
@login_required
def admin_tester_entity_update_json(tester_id: str):
    denied = _require_admin()
    if denied:
        return denied

    tester = db.session.get(Tester, tester_id)
    if not tester:
        return jsonify({'ok': False, 'success': False, 'message': 'Сущность не найдена'}), 404

    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    if not name:
        return jsonify({'ok': False, 'success': False, 'message': 'Название обязательно'}), 400
    if len(name) > 100:
        return jsonify({'ok': False, 'success': False, 'message': 'Название длиннее 100 символов'}), 400

    dup = Tester.query.filter(Tester.name == name, Tester.tester_id != tester_id).first()
    if dup:
        return jsonify({'ok': False, 'success': False, 'message': 'Сущность с таким названием уже существует'}), 400

    before = {'name': tester.name, 'ip_address': tester.ip_address, 'is_active': bool(tester.is_active)}
    try:
        tester.name = name
        tester.ip_address = (data.get('ip_address') or '').strip()[:45] or None
        tester.session_id = (data.get('session_id') or '').strip()[:100] or None
        tester.user_agent = (data.get('user_agent') or '').strip()[:1000] or None
        if 'is_active' in data:
            tester.is_active = bool(data.get('is_active'))
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Update tester failed id=%s: %s', tester_id, exc)
        return jsonify({'ok': False, 'success': False, 'message': 'Ошибка обновления сущности'}), 500

    logs_count = int(AuditLog.query.filter_by(tester_id=tester_id).count())
    audit_logger.log(
        action='update_tester_entity',
        entity='Tester',
        status='success',
        metadata={
            'tester_id': tester_id,
            'before': before,
            'after': {'name': tester.name, 'ip_address': tester.ip_address, 'is_active': bool(tester.is_active)},
        },
    )
    return jsonify({
        'ok': True,
        'success': True,
        'entity': _tester_to_dict(tester, logs_count=logs_count),
        'message': f'Сущность «{tester.name}» обновлена',
    })


@admin_bp.route('/admin/tester-entities/<tester_id>/duplicate', methods=['POST'])
@login_required
def admin_tester_entity_duplicate(tester_id: str):
    denied = _require_admin()
    if denied:
        return denied

    src = db.session.get(Tester, tester_id)
    if not src:
        return jsonify({'ok': False, 'success': False, 'message': 'Сущность не найдена'}), 404

    base_name = f'{src.name} (копия)'[:100]
    candidate = base_name
    idx = 2
    while Tester.query.filter_by(name=candidate).first():
        suffix = f' (копия {idx})'
        candidate = f'{src.name[:100 - len(suffix)]}{suffix}'
        idx += 1

    try:
        copy_ent = Tester(
            tester_id=str(uuid.uuid4()),
            name=candidate,
            ip_address=src.ip_address,
            user_agent=src.user_agent,
            session_id=None,
            is_active=bool(src.is_active),
        )
        db.session.add(copy_ent)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Duplicate tester failed id=%s: %s', tester_id, exc)
        return jsonify({'ok': False, 'success': False, 'message': 'Ошибка клонирования сущности'}), 500

    audit_logger.log(
        action='duplicate_tester_entity',
        entity='Tester',
        status='success',
        metadata={'source_tester_id': tester_id, 'new_tester_id': copy_ent.tester_id, 'name': copy_ent.name},
    )
    return jsonify({
        'ok': True,
        'success': True,
        'entity': _tester_to_dict(copy_ent, logs_count=0),
        'message': f'Создана копия «{copy_ent.name}»',
    })


@admin_bp.route('/admin/tester-entities/<tester_id>/toggle', methods=['POST'])
@login_required
def admin_tester_entity_toggle(tester_id: str):
    denied = _require_admin()
    if denied:
        return denied

    tester = db.session.get(Tester, tester_id)
    if not tester:
        return jsonify({'ok': False, 'success': False, 'message': 'Сущность не найдена'}), 404

    data = request.get_json(silent=True) or {}
    old_val = bool(tester.is_active)
    new_val = bool(data['is_active']) if 'is_active' in data else (not old_val)
    try:
        tester.is_active = new_val
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Toggle tester failed id=%s: %s', tester_id, exc)
        return jsonify({'ok': False, 'success': False, 'message': 'Ошибка переключения статуса'}), 500

    audit_logger.log(
        action='toggle_tester_entity',
        entity='Tester',
        status='success',
        metadata={'tester_id': tester_id, 'name': tester.name, 'before': {'is_active': old_val}, 'after': {'is_active': new_val}},
    )
    return jsonify({
        'ok': True,
        'success': True,
        'tester_id': tester_id,
        'is_active': new_val,
        'message': f'«{tester.name}»: {"активен" if new_val else "отключён"}',
    })


@admin_bp.route('/admin/tester-entities/export.csv', methods=['GET'])
@login_required
def admin_tester_entities_export_csv():
    denied = _require_admin()
    if denied:
        return denied

    rows_q = (
        db.session.query(Tester, func.count(AuditLog.id).label('logs_count'))
        .outerjoin(AuditLog, Tester.tester_id == AuditLog.tester_id)
        .filter(Tester.name != 'Anonymous')
        .group_by(Tester.tester_id)
        .order_by(Tester.last_seen.desc())
        .all()
    )
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')
    rows = [
        [
            t.tester_id,
            t.name,
            'active' if t.is_active else 'inactive',
            t.ip_address or '',
            t.session_id or '',
            (t.user_agent or '').replace('\n', ' ')[:300],
            int(cnt or 0),
            t.first_seen.strftime('%Y-%m-%d %H:%M:%S') if t.first_seen else '',
            t.last_seen.strftime('%Y-%m-%d %H:%M:%S') if t.last_seen else '',
        ]
        for t, cnt in rows_q
    ]
    return _csv_response(
        f'boostudy_tester_entities_{stamp}.csv',
        ['tester_id', 'name', 'status', 'ip_address', 'session_id', 'user_agent', 'logs_count', 'first_seen', 'last_seen'],
        rows,
    )


# ===========================================================================
# 3. AI LAB — LIGHTWEIGHT STATUS (NO SECRETS, db.session.remove, <= 2.0s)
# ===========================================================================

def _safe_count(model) -> int | None:
    try:
        return int(model.query.count())
    except Exception:
        db.session.rollback()
        return None


def _env_present(name: str) -> bool:
    return bool((os.environ.get(name) or '').strip())


@admin_bp.route('/admin/ai-lab/status', methods=['GET'])
@login_required
def admin_ai_lab_status():
    denied = _require_admin()
    if denied:
        return denied

    do_probe = (request.args.get('probe') or '').strip() in {'1', 'true', 'yes'}

    from app.ai_lab.config import setting
    from app.ai_lab.provider import is_local_ai_lab_enabled
    from app.ai_lab.service import get_provider_card

    lab_enabled = bool(is_local_ai_lab_enabled())
    card = get_provider_card()
    # Strictly boolean presence — NEVER expose secret values!
    providers_presence = {
        'gigachat_auth_key': 'configured' if bool(setting('GIGACHAT_AUTH_KEY', '')) else 'missing',
        'openai_api_key': 'configured' if _env_present('OPENAI_API_KEY') else 'missing',
        'gemini_api_key': 'configured' if _env_present('GEMINI_API_KEY') else 'missing',
        'code_judge_runner_url': 'configured' if bool(setting('AI_LAB_CODE_JUDGE_RUNNER_URL', '')) else 'missing',
    }
    runner_url = (setting('AI_LAB_CODE_JUDGE_RUNNER_URL', '') or '').strip().rstrip('/')
    t0_db = time.monotonic()
    counts = {
        'prompt_versions': _safe_count(AiLabPromptVersion),
        'experiments': _safe_count(AiLabExperiment),
        'knowledge_sources': _safe_count(AiLabKnowledgeSource),
        'knowledge_entries': _safe_count(AiLabKnowledgeEntry),
        'knowledge_versions': _safe_count(AiLabKnowledgeVersion),
        'code_judge_test_sets': _safe_count(AiLabCodeJudgeTestSet),
        'code_judge_runs': _safe_count(AiLabCodeJudgeRun),
        'provider_attempts': _safe_count(AiLabProviderAttempt),
    }
    db_ms = round((time.monotonic() - t0_db) * 1000.0, 2)

    # CRITICAL: Release DB session BEFORE any external network probe!
    db.session.remove()

    probe_result: dict = {
        'requested': do_probe,
        'status': 'locked_423' if not lab_enabled else 'idle',
        'latency_ms': None,
        'message': (
            'Защитный замок активен (AI_LAB_ENABLED=false → HTTP 423 на экспериментальных API).'
            if not lab_enabled
            else 'Локальный режим включён. Нажмите «Проверить подключение» для замера.'
        ),
    }
    if do_probe and lab_enabled:
        if runner_url:
            t0 = time.monotonic()
            req = urllib.request.Request(f'{runner_url}/health', method='GET', headers={'User-Agent': 'BooStudyAiLabDiag/1.0'})
            try:
                with urllib.request.urlopen(req, timeout=1.8) as resp:
                    ms = round((time.monotonic() - t0) * 1000.0, 1)
                    probe_result = {
                        'requested': True,
                        'status': 'up' if resp.status < 500 else 'down',
                        'http_code': resp.status,
                        'latency_ms': ms,
                        'message': f'Code Judge Runner ответил HTTP {resp.status} за {ms} мс.',
                    }
            except urllib.error.HTTPError as e:
                ms = round((time.monotonic() - t0) * 1000.0, 1)
                e.close()
                probe_result = {
                    'requested': True,
                    'status': 'up' if e.code < 500 else 'down',
                    'http_code': e.code,
                    'latency_ms': ms,
                    'message': f'Code Judge Runner ответил HTTP {e.code} за {ms} мс.',
                }
            except Exception as exc:
                ms = round((time.monotonic() - t0) * 1000.0, 1)
                probe_result = {
                    'requested': True,
                    'status': 'down',
                    'http_code': None,
                    'latency_ms': ms,
                    'error': type(exc).__name__,
                    'message': f'Runner недоступен ({type(exc).__name__}, {ms} мс).',
                }
        elif card.get('configured'):
            probe_result = {
                'requested': True,
                'status': 'configured',
                'latency_ms': db_ms,
                'message': 'GigaChat настроен. Запустите POST /admin/ai-lab/api/diagnostics для полного запроса к каталогу моделей.',
            }
        else:
            probe_result = {
                'requested': True,
                'status': 'missing_keys',
                'latency_ms': db_ms,
                'message': 'Внешние ключи провайдера не заданы (GIGACHAT_AUTH_KEY / AI_LAB_CODE_JUDGE_RUNNER_URL).',
            }

    return jsonify({
        'ok': True,
        'ai_lab_enabled': lab_enabled,
        'lock_mode': 'unlocked' if lab_enabled else 'locked_423',
        'db_latency_ms': db_ms,
        'provider': {
            'name': 'GigaChat',
            'configured': bool(card.get('configured')),
            'scope': card.get('scope') or '—',
            'default_model': card.get('default_model') or '—',
            'state': card.get('state') or '—',
        },
        'env_providers': providers_presence,
        'counts': counts,
        'probe': probe_result,
        'timestamp_utc': datetime.now(timezone.utc).isoformat(),
    })


@admin_bp.route('/admin/ai-lab/preview', methods=['GET'])
@login_required
def admin_ai_lab_preview():
    denied = _require_admin()
    if denied:
        return denied

    kind = (request.args.get('kind') or '').strip().lower()
    raw_id = (request.args.get('id') or '').strip()

    if kind == 'prompt':
        from app.ai_lab.prompts import DEFAULT_PROMPT_TEXT
        if raw_id.isdigit():
            ver = AiLabPromptVersion.query.filter_by(version_no=int(raw_id)).first()
            if ver:
                return jsonify({
                    'ok': True,
                    'kind': 'prompt',
                    'title': f'Инструкция v0.{ver.version_no}',
                    'subtitle': _fmt_dt(ver.created_at),
                    'content': ver.content or '',
                })
        return jsonify({
            'ok': True,
            'kind': 'prompt',
            'title': 'Базовый шаблон инструкции',
            'subtitle': 'По умолчанию (только чтение)',
            'content': DEFAULT_PROMPT_TEXT,
        })

    if kind == 'experiment' and raw_id.isdigit():
        exp = db.session.get(AiLabExperiment, int(raw_id))
        if not exp:
            return jsonify({'ok': False, 'message': 'Эксперимент не найден'}), 404
        snap = exp.scenario_snapshot if isinstance(exp.scenario_snapshot, dict) else {}
        return jsonify({
            'ok': True,
            'kind': 'experiment',
            'title': snap.get('title') or f'Эксперимент #{exp.id}',
            'subtitle': f'{exp.model or "—"} · v0.{exp.prompt_version_no or "—"} · {_fmt_dt(exp.created_at)}',
            'status': exp.status,
            'result': exp.result_json if isinstance(exp.result_json, dict) else None,
            'error_message': exp.error_message or '',
        })

    return jsonify({'ok': False, 'message': 'Некорректный тип предпросмотра'}), 400
