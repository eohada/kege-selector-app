"""Wave 2 functional upgrade endpoints for BooStudy Control Center v3.15.0.

Covers:
  - /admin/tariffs: duplicate plan, bulk actions, CSV export, quick-adjust subscription
  - /admin/promocodes: details with real PromoCodeUsage history, duplicate, bulk, CSV export
  - /admin/audit: live tail since_id, filtered CSV/JSON export (<= 5000 rows)
  - /admin/diagnostics: unified lightweight telemetry probe (PostgreSQL, Redis, Sandbox, SocketIO, process)
"""
from __future__ import annotations

import csv
import io
import json
import logging
import os
import secrets
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flask import Response, current_app, jsonify, request
from flask_login import current_user, login_required
from sqlalchemy import text

from app.admin import admin_bp
from app.models import (
    AuditLog,
    Lesson,
    PromoCode,
    PromoCodeUsage,
    TariffPlan,
    User,
    UserSubscription,
    db,
)
from core.audit_logger import audit_logger

logger = logging.getLogger(__name__)

VERSION_FILE = Path(__file__).resolve().parents[2] / 'VERSION'
_PROCESS_STARTED_AT = time.monotonic()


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


def _fmt_dt(dt) -> str:
    if not dt:
        return '—'
    try:
        return dt.strftime('%d.%m.%Y %H:%M:%S')
    except Exception:
        return str(dt)


def _read_version() -> str:
    try:
        if VERSION_FILE.exists():
            return VERSION_FILE.read_text(encoding='utf-8').strip() or '3.15.0'
    except Exception:
        pass
    return '3.15.0'


def _gen_promo_code() -> str:
    alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
    for _ in range(30):
        code = 'BOO-' + ''.join(secrets.choice(alphabet) for _ in range(6))
        if not PromoCode.query.filter_by(code=code).first():
            return code
    return 'BOO-' + secrets.token_hex(4).upper()


def _plan_to_dict(plan: TariffPlan) -> dict:
    return {
        'plan_id': plan.plan_id,
        'title': plan.title,
        'description': plan.description or '',
        'exam': plan.exam or 'ege',
        'subject': plan.subject or 'inf',
        'format': plan.format or 'solo',
        'level': plan.level or '',
        'price_rub': plan.price_rub or 0,
        'price_per_lesson_rub': plan.price_per_lesson_rub,
        'period_days': plan.period_days or 30,
        'lessons_count': plan.lessons_count or 0,
        'badge': plan.badge or '',
        'order_index': plan.order_index or 0,
        'allow_trainer': bool(plan.allow_trainer),
        'allow_lessons': bool(plan.allow_lessons),
        'allow_promocode': bool(plan.allow_promocode),
        'allow_referral': bool(plan.allow_referral),
        'is_active': bool(plan.is_active),
        'features': plan.features if isinstance(plan.features, list) else [],
    }


def _apply_audit_filters(query, args):
    user_id_filter = args.get('user_id', type=int)
    status_filter = (args.get('status') or '').strip()
    action_filter = (args.get('action') or '').strip()
    role_filter = (args.get('role') or '').strip().lower()
    period = (args.get('period') or '').strip().lower()
    date_from = (args.get('date_from') or '').strip()
    date_to = (args.get('date_to') or '').strip()

    if user_id_filter:
        query = query.filter(AuditLog.user_id == user_id_filter)
    if status_filter:
        query = query.filter(AuditLog.status.ilike(status_filter))
    if action_filter:
        query = query.filter(AuditLog.action.ilike(f'%{action_filter}%'))
    if role_filter:
        role_user_ids = db.session.query(User.id).filter(User.role == role_filter)
        query = query.filter(AuditLog.user_id.in_(role_user_ids))

    now_naive = datetime.utcnow()
    if period == '1h':
        query = query.filter(AuditLog.timestamp >= now_naive - timedelta(hours=1))
    elif period == '24h':
        query = query.filter(AuditLog.timestamp >= now_naive - timedelta(hours=24))
    elif period == '7d':
        query = query.filter(AuditLog.timestamp >= now_naive - timedelta(days=7))
    elif period == '30d':
        query = query.filter(AuditLog.timestamp >= now_naive - timedelta(days=30))

    if date_from:
        try:
            dt_from = datetime.fromisoformat(date_from)
            query = query.filter(AuditLog.timestamp >= dt_from)
        except ValueError:
            pass
    if date_to:
        try:
            dt_to = datetime.fromisoformat(date_to)
            if len(date_to) == 10:
                dt_to = dt_to + timedelta(days=1)
            query = query.filter(AuditLog.timestamp < dt_to)
        except ValueError:
            pass
    return query


# ===========================================================================
# 1. TARIFFS & SUBSCRIPTIONS
# ===========================================================================

@admin_bp.route('/admin/tariffs/<int:plan_id>/duplicate', methods=['POST'])
@login_required
def admin_tariffs_duplicate(plan_id: int):
    denied = _require_admin()
    if denied:
        return denied

    src = db.session.get(TariffPlan, plan_id)
    if not src:
        return jsonify({'ok': False, 'success': False, 'message': 'Тариф не найден'}), 404

    try:
        copy_plan = TariffPlan(
            title=f'{src.title} (копия)'[:200],
            description=src.description,
            group_id=src.group_id,
            order_index=int(src.order_index or 0) + 1,
            price_rub=src.price_rub,
            price_per_lesson_rub=src.price_per_lesson_rub,
            period_days=src.period_days,
            lessons_count=src.lessons_count,
            allow_lessons=src.allow_lessons,
            allow_trainer=src.allow_trainer,
            allow_referral=src.allow_referral,
            allow_promocode=src.allow_promocode,
            exam=src.exam,
            subject=src.subject,
            format=src.format,
            level=src.level,
            badge=src.badge,
            features=list(src.features) if isinstance(src.features, list) else [],
            is_active=False,  # hidden from showcase by default
        )
        db.session.add(copy_plan)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Duplicate tariff failed plan_id=%s: %s', plan_id, exc)
        return jsonify({'ok': False, 'success': False, 'message': 'Ошибка клонирования тарифа'}), 500

    audit_logger.log(
        action='duplicate_tariff',
        entity='TariffPlan',
        entity_id=copy_plan.plan_id,
        status='success',
        metadata={'source_plan_id': plan_id, 'title': copy_plan.title},
    )
    return jsonify({
        'ok': True,
        'success': True,
        'plan': _plan_to_dict(copy_plan),
        'message': f'Создана скрытая копия «{copy_plan.title}»',
    })


@admin_bp.route('/admin/tariffs/bulk', methods=['POST'])
@login_required
def admin_tariffs_bulk():
    denied = _require_admin()
    if denied:
        return denied

    data = request.get_json(silent=True) or {}
    action = str(data.get('action') or '').strip().lower()
    plan_ids = _parse_int_list(data.get('plan_ids'))

    if action not in {'publish', 'archive'}:
        return jsonify({'ok': False, 'success': False, 'message': 'Недопустимое действие'}), 400
    if not plan_ids:
        return jsonify({'ok': False, 'success': False, 'message': 'Не выбраны тарифы'}), 400

    target_active = action == 'publish'
    try:
        plans = TariffPlan.query.filter(TariffPlan.plan_id.in_(plan_ids)).all()
        affected_ids = []
        for p in plans:
            p.is_active = target_active
            affected_ids.append(p.plan_id)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Bulk tariff action failed: %s', exc)
        return jsonify({'ok': False, 'success': False, 'message': 'Ошибка массового обновления тарифов'}), 500

    audit_logger.log(
        action=f'tariffs_bulk_{action}',
        entity='TariffPlan',
        status='success',
        metadata={'affected_ids': affected_ids, 'is_active': target_active},
    )
    return jsonify({
        'ok': True,
        'success': True,
        'action': action,
        'affected': len(affected_ids),
        'affected_ids': affected_ids,
        'is_active': target_active,
        'message': f'{"Опубликовано" if target_active else "Скрыто в архив"}: {len(affected_ids)}',
    })


@admin_bp.route('/admin/tariffs/export.csv', methods=['GET'])
@login_required
def admin_tariffs_export_csv():
    denied = _require_admin()
    if denied:
        return denied

    ids_raw = (request.args.get('ids') or '').strip()
    q = TariffPlan.query
    if ids_raw:
        id_list = [int(x) for x in ids_raw.split(',') if x.strip().isdigit()]
        if id_list:
            q = q.filter(TariffPlan.plan_id.in_(id_list))
    plans = q.order_by(TariffPlan.order_index.asc(), TariffPlan.plan_id.asc()).all()

    buf = io.StringIO()
    buf.write('\ufeff')
    w = csv.writer(buf, delimiter=';')
    w.writerow(['plan_id', 'title', 'exam', 'subject', 'format', 'price_rub', 'period_days', 'lessons_count', 'is_active'])
    for p in plans:
        w.writerow([
            p.plan_id, p.title, p.exam or '', p.subject or '', p.format or '',
            p.price_rub or 0, p.period_days or 0, p.lessons_count or 0,
            'active' if p.is_active else 'archived',
        ])
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')
    return Response(
        buf.getvalue(),
        mimetype='text/csv; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="boostudy_tariffs_{stamp}.csv"'},
    )


@admin_bp.route('/admin/tariffs/subscriptions/<int:subscription_id>/quick-adjust', methods=['POST'])
@login_required
def admin_subscription_quick_adjust(subscription_id: int):
    denied = _require_admin()
    if denied:
        return denied

    sub = db.session.get(UserSubscription, subscription_id)
    if not sub:
        return jsonify({'ok': False, 'success': False, 'message': 'Подписка не найдена'}), 404

    data = request.get_json(silent=True) or {}
    try:
        lessons_delta = int(data.get('lessons_delta') or 0)
        days_delta = int(data.get('days_delta') or 0)
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'success': False, 'message': 'Некорректное значение изменения'}), 400

    note = str(data.get('note') or '').strip()
    if lessons_delta == 0 and days_delta == 0:
        return jsonify({'ok': False, 'success': False, 'message': 'Укажите изменение уроков или дней'}), 400
    if abs(lessons_delta) > 200 or abs(days_delta) > 365:
        return jsonify({'ok': False, 'success': False, 'message': 'Слишком большой шаг корректировки'}), 400

    old_lessons = int(sub.lessons_remaining or 0)
    new_lessons = old_lessons + lessons_delta
    if new_lessons < 0:
        return jsonify({
            'ok': False,
            'success': False,
            'message': f'Нельзя уйти в минус: сейчас осталось {old_lessons} ур.',
        }), 400

    old_ends = sub.ends_at
    new_ends = old_ends
    if days_delta != 0:
        base_dt = old_ends if old_ends and old_ends > datetime.utcnow() else datetime.utcnow()
        new_ends = base_dt + timedelta(days=days_delta)

    try:
        sub.lessons_remaining = new_lessons
        if days_delta != 0:
            sub.ends_at = new_ends
            if sub.status == 'expired' and new_ends > datetime.utcnow():
                sub.status = 'active'
        if note:
            sub.note = (f'{sub.note} | {note}' if sub.note else note)[:1000]
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Quick adjust subscription failed id=%s: %s', subscription_id, exc)
        return jsonify({'ok': False, 'success': False, 'message': 'Ошибка корректировки баланса'}), 500

    audit_logger.log(
        action='subscription_quick_adjust',
        entity='UserSubscription',
        entity_id=sub.subscription_id,
        status='success',
        metadata={
            'user_id': sub.user_id,
            'lessons_delta': lessons_delta,
            'days_delta': days_delta,
            'before': {'lessons_remaining': old_lessons, 'ends_at': old_ends.isoformat() if old_ends else None},
            'after': {'lessons_remaining': new_lessons, 'ends_at': new_ends.isoformat() if new_ends else None},
            'note': note or None,
        },
    )
    return jsonify({
        'ok': True,
        'success': True,
        'subscription_id': sub.subscription_id,
        'lessons_remaining': new_lessons,
        'ends_at': new_ends.strftime('%d.%m.%Y') if new_ends else 'Бессрочно',
        'ends_at_iso': new_ends.isoformat() if new_ends else '',
        'status': sub.status,
        'message': f'Подписка #{sub.subscription_id}: уроки {old_lessons} -> {new_lessons}' + (f', срок обновлен' if days_delta else ''),
    })


@admin_bp.route('/admin/tariffs/subscriptions/export.csv', methods=['GET'])
@login_required
def admin_subscriptions_export_csv():
    denied = _require_admin()
    if denied:
        return denied

    subs = UserSubscription.query.order_by(UserSubscription.created_at.desc()).limit(2000).all()
    buf = io.StringIO()
    buf.write('\ufeff')
    w = csv.writer(buf, delimiter=';')
    w.writerow(['subscription_id', 'user_id', 'username', 'plan_title', 'status', 'lessons_remaining', 'started_at', 'ends_at', 'note'])
    for s in subs:
        w.writerow([
            s.subscription_id,
            s.user_id,
            s.user.username if s.user else '',
            s.plan.title if s.plan else 'Индивидуальный доступ',
            s.status,
            s.lessons_remaining if s.lessons_remaining is not None else 0,
            s.started_at.strftime('%Y-%m-%d') if s.started_at else '',
            s.ends_at.strftime('%Y-%m-%d') if s.ends_at else '',
            (s.note or '').replace('\n', ' '),
        ])
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')
    return Response(
        buf.getvalue(),
        mimetype='text/csv; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="boostudy_subscriptions_{stamp}.csv"'},
    )


# ===========================================================================
# 2. PROMOCODES
# ===========================================================================

@admin_bp.route('/admin/promocodes/<int:promo_id>/details', methods=['GET'])
@login_required
def admin_promocodes_details(promo_id: int):
    denied = _require_admin()
    if denied:
        return denied

    promo = db.session.get(PromoCode, promo_id)
    if not promo:
        return jsonify({'ok': False, 'message': 'Промокод не найден'}), 404

    usages_rows = (
        PromoCodeUsage.query.filter_by(promocode_id=promo.id)
        .order_by(PromoCodeUsage.applied_at.desc())
        .limit(50)
        .all()
    )
    usages = []
    for urow in usages_rows:
        plan_title = '—'
        if urow.subscription and urow.subscription.plan:
            plan_title = urow.subscription.plan.title
        usages.append({
            'id': urow.id,
            'user_id': urow.user_id,
            'username': urow.user.username if urow.user else f'#{urow.user_id}',
            'plan_title': plan_title,
            'applied_at': _fmt_dt(urow.applied_at),
        })

    exhausted = bool(promo.usage_limit is not None and promo.usage_limit > 0 and (promo.usage_count or 0) >= promo.usage_limit)
    return jsonify({
        'ok': True,
        'promo': {
            'id': promo.id,
            'code': promo.code,
            'discount_percent': promo.discount_percent or 0,
            'discount_rub': promo.discount_rub or 0,
            'bonus_lessons': promo.bonus_lessons or 0,
            'bonus_days': promo.bonus_days or 0,
            'usage_count': promo.usage_count or 0,
            'usage_limit': promo.usage_limit,
            'is_active': bool(promo.is_active),
            'exhausted': exhausted,
            'plan_id': promo.plan_id,
            'plan_title': promo.plan.title if promo.plan else 'Любой тариф',
            'note': promo.note or '',
            'created_at': _fmt_dt(promo.created_at),
        },
        'usages': usages,
    })


@admin_bp.route('/admin/promocodes/<int:promo_id>/duplicate', methods=['POST'])
@login_required
def admin_promocodes_duplicate(promo_id: int):
    denied = _require_admin()
    if denied:
        return denied

    src = db.session.get(PromoCode, promo_id)
    if not src:
        return jsonify({'ok': False, 'success': False, 'message': 'Промокод не найден'}), 404

    new_code = _gen_promo_code()
    try:
        copy_promo = PromoCode(
            code=new_code,
            discount_percent=src.discount_percent or 0,
            discount_rub=src.discount_rub or 0,
            bonus_lessons=src.bonus_lessons or 0,
            bonus_days=src.bonus_days or 0,
            plan_id=src.plan_id,
            is_active=True,
            usage_limit=src.usage_limit,
            usage_count=0,
            note=(f'{src.note} (копия {src.code})' if src.note else f'Копия {src.code}')[:500],
        )
        db.session.add(copy_promo)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Duplicate promo failed id=%s: %s', promo_id, exc)
        return jsonify({'ok': False, 'success': False, 'message': 'Ошибка дублирования промокода'}), 500

    audit_logger.log(
        action='duplicate_promocode',
        entity='PromoCode',
        entity_id=copy_promo.id,
        status='success',
        metadata={'source_id': promo_id, 'new_code': new_code},
    )
    return jsonify({
        'ok': True,
        'success': True,
        'promo': {
            'id': copy_promo.id,
            'code': copy_promo.code,
            'discount_percent': copy_promo.discount_percent or 0,
            'discount_rub': copy_promo.discount_rub or 0,
            'bonus_lessons': copy_promo.bonus_lessons or 0,
            'bonus_days': copy_promo.bonus_days or 0,
            'usage_limit': copy_promo.usage_limit if copy_promo.usage_limit is not None else '',
            'plan_id': copy_promo.plan_id if copy_promo.plan_id is not None else '',
            'is_active': bool(copy_promo.is_active),
            'note': copy_promo.note or '',
        },
        'message': f'Создан дубликат {new_code}',
    })


@admin_bp.route('/admin/promocodes/bulk', methods=['POST'])
@login_required
def admin_promocodes_bulk():
    denied = _require_admin()
    if denied:
        return denied

    data = request.get_json(silent=True) or {}
    action = str(data.get('action') or '').strip().lower()
    promo_ids = _parse_int_list(data.get('promo_ids'))

    if action not in {'enable', 'disable', 'delete'}:
        return jsonify({'ok': False, 'success': False, 'message': 'Недопустимое действие'}), 400
    if not promo_ids:
        return jsonify({'ok': False, 'success': False, 'message': 'Не выбраны промокоды'}), 400

    affected_ids = []
    deactivated_instead = []
    try:
        promos = PromoCode.query.filter(PromoCode.id.in_(promo_ids)).all()
        for p in promos:
            if action == 'enable':
                p.is_active = True
                affected_ids.append(p.id)
            elif action == 'disable':
                p.is_active = False
                affected_ids.append(p.id)
            elif action == 'delete':
                if PromoCodeUsage.query.filter_by(promocode_id=p.id).first():
                    p.is_active = False
                    deactivated_instead.append(p.id)
                else:
                    db.session.delete(p)
                    affected_ids.append(p.id)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.error('Bulk promo action error: %s', exc)
        return jsonify({'ok': False, 'success': False, 'message': 'Ошибка массового действия с промокодами'}), 500

    audit_logger.log(
        action=f'promocodes_bulk_{action}',
        entity='PromoCode',
        status='success',
        metadata={'affected_ids': affected_ids, 'deactivated_instead': deactivated_instead},
    )
    msg = f'Обработано: {len(affected_ids)}'
    if deactivated_instead:
        msg += f' · деактивировано (есть история): {len(deactivated_instead)}'
    return jsonify({
        'ok': True,
        'success': True,
        'action': action,
        'affected_ids': affected_ids,
        'deactivated_instead': deactivated_instead,
        'message': msg,
    })


@admin_bp.route('/admin/promocodes/export.csv', methods=['GET'])
@login_required
def admin_promocodes_export_csv():
    denied = _require_admin()
    if denied:
        return denied

    ids_raw = (request.args.get('ids') or '').strip()
    q = PromoCode.query
    if ids_raw:
        id_list = [int(x) for x in ids_raw.split(',') if x.strip().isdigit()]
        if id_list:
            q = q.filter(PromoCode.id.in_(id_list))
    promos = q.order_by(PromoCode.id.desc()).all()

    buf = io.StringIO()
    buf.write('\ufeff')
    w = csv.writer(buf, delimiter=';')
    w.writerow(['id', 'code', 'discount_percent', 'discount_rub', 'bonus_lessons', 'bonus_days', 'usage_count', 'usage_limit', 'is_active', 'note'])
    for p in promos:
        w.writerow([
            p.id, p.code, p.discount_percent or 0, p.discount_rub or 0,
            p.bonus_lessons or 0, p.bonus_days or 0,
            p.usage_count or 0, p.usage_limit if p.usage_limit is not None else '',
            'active' if p.is_active else 'disabled',
            (p.note or '').replace('\n', ' '),
        ])
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')
    return Response(
        buf.getvalue(),
        mimetype='text/csv; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="boostudy_promocodes_{stamp}.csv"'},
    )


# ===========================================================================
# 3. AUDIT LOG EXPLORER — LIVE TAIL & FILTERED EXPORT
# ===========================================================================

@admin_bp.route('/admin/audit/tail', methods=['GET'])
@login_required
def admin_audit_tail():
    denied = _require_admin()
    if denied:
        return denied

    since_id = request.args.get('since_id', default=0, type=int) or 0
    query = _apply_audit_filters(AuditLog.query, request.args)
    if since_id > 0:
        query = query.filter(AuditLog.id > since_id)
    rows = query.order_by(AuditLog.id.desc()).limit(50).all()
    items = [
        {
            'id': r.id,
            'user_id': r.user_id,
            'user': f'User #{r.user_id}' if r.user_id else 'System',
            'action': str(r.action or ''),
            'entity': str(r.entity or '—'),
            'ip': str(r.ip_address or '—'),
            'status': str(r.status or 'SUCCESS').upper(),
            'when': _fmt_dt(r.timestamp),
            'meta': str(r.meta_data or ''),
        }
        for r in rows
    ]
    max_id = max((r.id for r in rows), default=since_id)
    return jsonify({'ok': True, 'items': items, 'max_id': max_id})


@admin_bp.route('/admin/audit/export.csv', methods=['GET'])
@login_required
def admin_audit_export_csv():
    denied = _require_admin()
    if denied:
        return denied

    fmt = (request.args.get('format') or 'csv').strip().lower()
    query = _apply_audit_filters(AuditLog.query, request.args)
    rows = query.order_by(AuditLog.id.desc()).limit(5000).all()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')

    if fmt == 'json':
        payload = [
            {
                'id': r.id,
                'timestamp': r.timestamp.isoformat() if r.timestamp else None,
                'user_id': r.user_id,
                'action': r.action,
                'entity': r.entity,
                'entity_id': r.entity_id,
                'status': r.status,
                'ip_address': r.ip_address,
                'meta_data': r.meta_data,
            }
            for r in rows
        ]
        return Response(
            json.dumps(payload, ensure_ascii=False, indent=2),
            mimetype='application/json; charset=utf-8',
            headers={'Content-Disposition': f'attachment; filename="boostudy_audit_{stamp}.json"'},
        )

    buf = io.StringIO()
    buf.write('\ufeff')
    w = csv.writer(buf, delimiter=';')
    w.writerow(['id', 'timestamp', 'user_id', 'action', 'entity', 'entity_id', 'status', 'ip_address', 'meta_data'])
    for r in rows:
        w.writerow([
            r.id,
            r.timestamp.strftime('%Y-%m-%d %H:%M:%S') if r.timestamp else '',
            r.user_id or '',
            r.action or '',
            r.entity or '',
            r.entity_id or '',
            r.status or '',
            r.ip_address or '',
            (r.meta_data or '').replace('\n', ' ')[:1000],
        ])
    return Response(
        buf.getvalue(),
        mimetype='text/csv; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="boostudy_audit_{stamp}.csv"'},
    )


# ===========================================================================
# 4. SYSTEM DIAGNOSTICS TELEMETRY (DB hygiene: remove session before HTTP!)
# ===========================================================================

def _get_rss_mb() -> float | None:
    try:
        with open('/proc/self/status', 'r', encoding='utf-8') as f:
            for line in f:
                if line.startswith('VmRSS:'):
                    kb = int(line.split()[1])
                    return round(kb / 1024.0, 1)
    except Exception:
        pass
    try:
        import resource
        rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(rss_kb / 1024.0, 1)
    except Exception:
        return None


def _http_probe(url: str, timeout: float = 1.2) -> dict:
    t0 = time.monotonic()
    req = urllib.request.Request(url, method='GET', headers={'User-Agent': 'BooStudyDiag/1.0'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ms = round((time.monotonic() - t0) * 1000.0, 1)
            return {'status': 'UP' if resp.status < 500 else 'DOWN', 'http_code': resp.status, 'latency_ms': ms}
    except urllib.error.HTTPError as e:
        ms = round((time.monotonic() - t0) * 1000.0, 1)
        e.close()
        return {'status': 'UP' if e.code < 500 else 'DOWN', 'http_code': e.code, 'latency_ms': ms}
    except Exception as exc:
        ms = round((time.monotonic() - t0) * 1000.0, 1)
        return {'status': 'DOWN', 'http_code': None, 'latency_ms': ms, 'error': type(exc).__name__}


@admin_bp.route('/admin/diagnostics/telemetry', methods=['GET'])
@login_required
def admin_diagnostics_telemetry():
    denied = _require_admin()
    if denied:
        return denied

    # Capture env/config strings BEFORE closing DB session
    redis_url = (current_app.config.get('REDIS_URL') or os.environ.get('REDIS_URL') or '').strip()
    sandbox_url = (os.environ.get('PYTHON_TASK_SANDBOX_URL') or '').strip().rstrip('/')
    socketio_url = (os.environ.get('SOCKETIO_INTERNAL_URL') or '').strip().rstrip('/')

    # 1) PostgreSQL / SQLite telemetry
    db_info: dict = {
        'engine': 'unknown',
        'status': 'DOWN',
        'latency_ms': None,
        'connections_total': 0,
        'connections_active': 0,
        'idle_in_transaction': 0,
        'lock_waits': 0,
        'db_size_bytes': None,
        'db_size_human': '—',
        'top_tables': [],
        'lessons_in_progress_total': 0,
        'lessons_in_progress_24h': 0,
    }
    try:
        engine_name = db.engine.name.lower()
        db_info['engine'] = 'PostgreSQL' if 'postgres' in engine_name else ('SQLite' if 'sqlite' in engine_name else engine_name)
        t0 = time.monotonic()
        db.session.execute(text('SELECT 1')).scalar()
        db_info['latency_ms'] = round((time.monotonic() - t0) * 1000.0, 2)
        db_info['status'] = 'UP'

        try:
            db_info['lessons_in_progress_total'] = int(
                Lesson.query.filter(Lesson.status == 'in_progress').count()
            )
            day_ago = datetime.now(timezone.utc) - timedelta(hours=24)
            db_info['lessons_in_progress_24h'] = int(
                Lesson.query.filter(Lesson.status == 'in_progress', Lesson.lesson_date >= day_ago).count()
            )
        except Exception:
            db.session.rollback()

        if 'postgres' in engine_name:
            conn_row = db.session.execute(text("""
                SELECT
                    count(*)::int AS total,
                    count(*) FILTER (WHERE state = 'active')::int AS active,
                    count(*) FILTER (WHERE state = 'idle in transaction' AND now() - xact_start > interval '5 seconds')::int AS idle_tx,
                    count(*) FILTER (WHERE wait_event_type = 'Lock')::int AS lock_waits
                FROM pg_stat_activity
                WHERE datname = current_database()
            """)).mappings().first()
            if conn_row:
                db_info['connections_total'] = int(conn_row['total'] or 0)
                db_info['connections_active'] = int(conn_row['active'] or 0)
                db_info['idle_in_transaction'] = int(conn_row['idle_tx'] or 0)
                db_info['lock_waits'] = int(conn_row['lock_waits'] or 0)

            sz_row = db.session.execute(text(
                "SELECT pg_database_size(current_database())::bigint, pg_size_pretty(pg_database_size(current_database()))"
            )).first()
            if sz_row:
                db_info['db_size_bytes'] = int(sz_row[0] or 0)
                db_info['db_size_human'] = str(sz_row[1] or '—')

            tbl_rows = db.session.execute(text("""
                SELECT
                    c.relname AS name,
                    pg_total_relation_size(c.oid)::bigint AS total_bytes,
                    pg_size_pretty(pg_total_relation_size(c.oid)) AS size_human,
                    GREATEST(c.reltuples::bigint, 0) AS est_rows
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relkind = 'r'
                ORDER BY pg_total_relation_size(c.oid) DESC
                LIMIT 6
            """)).mappings().all()
            db_info['top_tables'] = [
                {
                    'name': str(r['name']),
                    'size_bytes': int(r['total_bytes'] or 0),
                    'size_human': str(r['size_human']),
                    'est_rows': int(r['est_rows'] or 0),
                }
                for r in tbl_rows
            ]
        else:
            # SQLite fallback for local/test runs
            tables = [r[0] for r in db.session.execute(text("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")).fetchall()]
            top_sqlite = []
            for tname in tables[:20]:
                try:
                    cnt = int(db.session.execute(text(f'SELECT count(*) FROM "{tname}"')).scalar() or 0)
                    top_sqlite.append({'name': tname, 'size_bytes': cnt, 'size_human': f'{cnt} rows', 'est_rows': cnt})
                except Exception:
                    continue
            top_sqlite.sort(key=lambda x: x['est_rows'], reverse=True)
            db_info['top_tables'] = top_sqlite[:6]
            db_info['db_size_human'] = f'{len(tables)} tables'
    except Exception as exc:
        logger.warning('Telemetry DB probe failed: %s', exc)
        db_info['error'] = str(exc)[:160]
    finally:
        # CRITICAL: Always release DB session/connection BEFORE any network probe!
        db.session.remove()

    # 2) Redis probe (timeout 1.2s, no DB connection held)
    redis_info: dict = {'status': 'N/A', 'latency_ms': None, 'used_memory_human': '—', 'connected_clients': None, 'dbsize': None}
    if redis_url:
        try:
            import redis as redis_lib
            t0 = time.monotonic()
            rclient = redis_lib.from_url(redis_url, socket_connect_timeout=1.2, socket_timeout=1.2)
            rclient.ping()
            redis_info['latency_ms'] = round((time.monotonic() - t0) * 1000.0, 2)
            redis_info['status'] = 'UP'
            try:
                mem = rclient.info('memory') or {}
                cli = rclient.info('clients') or {}
                redis_info['used_memory_human'] = str(mem.get('used_memory_human') or '—')
                redis_info['connected_clients'] = int(cli.get('connected_clients') or 0)
                redis_info['dbsize'] = int(rclient.dbsize())
            except Exception:
                pass
            try:
                rclient.close()
            except Exception:
                pass
        except Exception as exc:
            redis_info['status'] = 'DOWN'
            redis_info['error'] = type(exc).__name__

    # 3) Python Sandbox probe (timeout 1.2s)
    sandbox_info: dict = {'status': 'N/A', 'latency_ms': None}
    if sandbox_url:
        sandbox_info = _http_probe(f'{sandbox_url}/health', timeout=1.2)

    # 4) Socket.IO probe (timeout 1.2s, honest N/A when unconfigured)
    socketio_info: dict = {'status': 'N/A', 'latency_ms': None}
    if socketio_url:
        socketio_info = _http_probe(f'{socketio_url}/ready', timeout=1.2)

    # 5) Web process telemetry
    uptime_sec = int(time.monotonic() - _PROCESS_STARTED_AT)
    process_info = {
        'version': _read_version(),
        'environment': os.environ.get('ENVIRONMENT', 'local'),
        'python_version': sys.version.split()[0],
        'pid': os.getpid(),
        'rss_mb': _get_rss_mb(),
        'uptime_sec': uptime_sec,
        'server_time_utc': datetime.now(timezone.utc).isoformat(),
    }

    return jsonify({
        'ok': True,
        'database': db_info,
        'redis': redis_info,
        'sandbox': sandbox_info,
        'socketio': socketio_info,
        'process': process_info,
    })
