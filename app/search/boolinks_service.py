"""BooLinks & Backlinks service (v3.51.0).

Token syntax inside any text field (notes, family comments, lesson outcomes, checkpoints, assignments):
    [[<type>:<id>|<Label>]]

Examples:
    [[lesson:42|Урок 28.12 · Комбинаторика]]
    [[assignment_task:238:1827|ДЗ Геометрия · №1]]
    [[analytics_matrix:5:ec:1:7|Вика · Аналитика №7]]
    [[theory:15|Теория · Графы]]
    [[storage_file:9|Памятка по Python]]
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import or_

from app.models import EntityLink, User, db, utc_now
from app.search.universal_search import is_admin_viewer, is_teacher_like, resolve_entity_preview

BOOLINK_RE = re.compile(r'\[\[([a-z_]{2,40}):([^|\]]{1,128})\|([^\]]{1,255})\]\]')

ENTITY_META: dict[str, dict[str, str]] = {
    'page': {'icon': 'ph-compass', 'tone': 'slate', 'label': 'Раздел'},
    'student': {'icon': 'ph-user', 'tone': 'indigo', 'label': 'Ученик'},
    'group': {'icon': 'ph-users-three', 'tone': 'indigo', 'label': 'Группа'},
    'lesson': {'icon': 'ph-video-camera', 'tone': 'emerald', 'label': 'Урок'},
    'assignment': {'icon': 'ph-clipboard-text', 'tone': 'amber', 'label': 'Работа'},
    'assignment_task': {'icon': 'ph-file-text', 'tone': 'amber', 'label': 'Задача в работе'},
    'task': {'icon': 'ph-file-code', 'tone': 'violet', 'label': 'Задача банка'},
    'analytics_matrix': {'icon': 'ph-hash', 'tone': 'rose', 'label': 'Матрица'},
    'analytics_tab': {'icon': 'ph-chart-line-up', 'tone': 'rose', 'label': 'Аналитика'},
    'checkpoint': {'icon': 'ph-flag-checkered', 'tone': 'sky', 'label': 'Точка'},
    'theory': {'icon': 'ph-notebook', 'tone': 'teal', 'label': 'Теория'},
    'course': {'icon': 'ph-graduation-cap', 'tone': 'teal', 'label': 'Курс'},
    'library_material': {'icon': 'ph-folder-open', 'tone': 'slate', 'label': 'Материал'},
    'storage_file': {'icon': 'ph-folder-open', 'tone': 'slate', 'label': 'Файл'},
    'material_asset': {'icon': 'ph-paperclip', 'tone': 'slate', 'label': 'Библиотека'},
    'workspace_file': {'icon': 'ph-file', 'tone': 'slate', 'label': 'Файл'},
    'template': {'icon': 'ph-stack', 'tone': 'amber', 'label': 'Шаблон'},
    'note_item': {'icon': 'ph-lock-simple', 'tone': 'violet', 'label': 'Личная заметка'},
    'family_comment': {'icon': 'ph-chat-circle-text', 'tone': 'sky', 'label': 'Комментарий семье'},
    'call_request': {'icon': 'ph-tray', 'tone': 'amber', 'label': 'Обращение'},
}


def _target_type_aliases(target_type: str) -> list[str]:
    t = str(target_type or '').strip().lower()
    if t in {'library_material', 'storage_file'}:
        return ['library_material', 'storage_file']
    return [t]


def parse_boolinks(text: str | None) -> list[dict[str, str]]:
    """Extract deduplicated BooLink tokens preserving appearance order."""
    if not text:
        return []
    found: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for m in BOOLINK_RE.finditer(str(text)):
        etype = m.group(1).strip().lower()
        eid = m.group(2).strip()
        label = m.group(3).strip()
        if not etype or not eid:
            continue
        key = (etype, eid)
        if key in seen:
            continue
        seen.add(key)
        found.append({
            'raw': m.group(0),
            'type': etype,
            'id': eid,
            'label': label[:255],
        })
    return found


def delete_entity_links(source_type: str, source_id: str | int, *, commit: bool = False) -> int:
    """Remove all outgoing EntityLink rows for a deleted/revoked source entity."""
    st = str(source_type or '').strip().lower()[:40]
    sid = str(source_id or '').strip()[:64]
    if not st or not sid:
        return 0
    count = EntityLink.query.filter_by(source_type=st, source_id=sid).delete(synchronize_session=False)
    if commit:
        db.session.commit()
    return int(count or 0)


def sync_entity_links(
    *,
    source_type: str,
    source_id: str | int,
    source_title: str,
    source_url: str,
    text: str | None,
    actor_user: User | None,
    visibility: str = 'private_teacher',
    commit: bool = False,
) -> list[EntityLink]:
    """Atomically sync EntityLink rows from text for `(source_type, source_id)`.

    Only links pointing to entities the author is actually allowed to access are stored.
    """
    st = str(source_type or '').strip().lower()[:40]
    sid = str(source_id or '').strip()[:64]
    if not st or not sid or not actor_user or not getattr(actor_user, 'is_active', False):
        return []

    vis = 'family_shared' if str(visibility or '').strip().lower() == 'family_shared' else 'private_teacher'
    tokens = parse_boolinks(text)

    EntityLink.query.filter_by(source_type=st, source_id=sid).delete(synchronize_session=False)
    db.session.flush()
    created: list[EntityLink] = []
    now = utc_now()
    for tok in tokens:
        preview = resolve_entity_preview(actor_user, tok['type'], tok['id'])
        if not preview:
            # Skip unauthorized or nonexistent target (never leak/forge links)
            continue
        link = EntityLink(
            source_type=st,
            source_id=sid,
            source_title=str(source_title or '')[:255],
            source_url=str(source_url or '')[:500],
            target_type=tok['type'][:40],
            target_id=tok['id'][:128],
            target_label=(tok['label'] or preview.get('title') or '')[:255],
            created_by_user_id=int(actor_user.id),
            visibility=vis,
            created_at=now,
            updated_at=now,
        )
        db.session.add(link)
        created.append(link)

    if commit:
        db.session.commit()
    return created


def resolve_links_for_viewer(text: str | None, viewer_user: User | None) -> dict[str, dict[str, Any]]:
    """Batch-resolve every `[[type:id|label]]` token inside text strictly under viewer RBAC."""
    tokens = parse_boolinks(text)
    if not tokens:
        return {}
    resolved: dict[str, dict[str, Any]] = {}
    for tok in tokens:
        key = f'{tok["type"]}:{tok["id"]}'
        meta = ENTITY_META.get(tok['type'], {'icon': 'ph-link', 'tone': 'slate', 'label': 'Ссылка'})
        preview = resolve_entity_preview(viewer_user, tok['type'], tok['id'])
        if preview:
            resolved[key] = {
                'key': key,
                'type': tok['type'],
                'id': tok['id'],
                'label': tok['label'] or preview['title'],
                'target_title': preview['title'],
                'url': preview['url'],
                'icon': preview.get('icon') or meta['icon'],
                'tone': meta['tone'],
                'badge': meta['label'],
                'accessible': True,
            }
        else:
            resolved[key] = {
                'key': key,
                'type': tok['type'],
                'id': tok['id'],
                'label': 'Недоступно',
                'target_title': '',
                'url': None,
                'icon': 'ph-lock-simple',
                'tone': 'slate',
                'badge': 'Ограничено',
                'accessible': False,
            }
    return resolved


def get_backlinks(
    target_type: str,
    target_id: str | int,
    viewer_user: User | None,
    *,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Return 'Упомянуто в…' backlinks pointing to `(target_type, target_id)` with strict RBAC."""
    if not viewer_user or not getattr(viewer_user, 'is_active', False):
        return []
    tt_aliases = _target_type_aliases(target_type)
    tid = str(target_id or '').strip()
    if not tt_aliases or not tid:
        return []

    # Verify viewer can even access the target entity itself
    target_accessible = False
    for alias in tt_aliases:
        if resolve_entity_preview(viewer_user, alias, tid) is not None:
            target_accessible = True
            break
    if not target_accessible:
        return []

    is_admin = is_admin_viewer(viewer_user)
    is_teacher = is_teacher_like(viewer_user)
    viewer_id = int(viewer_user.id)

    rows = (
        EntityLink.query
        .join(User, User.id == EntityLink.created_by_user_id)
        .filter(
            User.is_active.is_(True),
            EntityLink.target_type.in_(tt_aliases),
            EntityLink.target_id == tid,
        )
        .order_by(EntityLink.updated_at.desc(), EntityLink.id.desc())
        .limit(limit * 2)
        .all()
    )

    out: list[dict[str, Any]] = []
    seen_sources: set[tuple[str, str]] = set()
    for row in rows:
        if row.visibility == 'private_teacher':
            if not is_admin and row.created_by_user_id != viewer_id:
                continue
        else:
            # family_shared: admin/author always see; otherwise verify viewer can access source entity
            if not is_admin and row.created_by_user_id != viewer_id:
                if resolve_entity_preview(viewer_user, row.source_type, row.source_id) is None:
                    continue
        # Never expose teacher private note items to students/parents regardless of visibility flag
        if not is_teacher and row.source_type == 'note_item':
            continue

        skey = (row.source_type, row.source_id)
        if skey in seen_sources:
            continue
        seen_sources.add(skey)

        smeta = ENTITY_META.get(row.source_type, {'icon': 'ph-link', 'tone': 'slate', 'label': 'Запись'})
        out.append({
            'id': row.id,
            'source_type': row.source_type,
            'source_id': row.source_id,
            'source_title': row.source_title or smeta['label'],
            'source_url': row.source_url or '#',
            'source_label': smeta['label'],
            'icon': smeta['icon'],
            'tone': smeta['tone'],
            'visibility': row.visibility,
            'created_at': row.created_at.isoformat() if row.created_at else None,
            'target_label': row.target_label,
        })
        if len(out) >= limit:
            break
    return out
