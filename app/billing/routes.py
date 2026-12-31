from __future__ import annotations

import logging
from datetime import datetime, timedelta

from flask import render_template, request, redirect, url_for, flash, abort, current_app, jsonify
from flask_login import login_required, current_user

from app.billing import billing_bp
from app.models import db, TariffGroup, TariffPlan, UserSubscription, User
from app.auth.rbac_utils import has_permission
from core.audit_logger import audit_logger
from app import csrf

logger = logging.getLogger(__name__)


def _require_admin():
    if not has_permission(current_user, 'billing.manage'):
        abort(403)


def _build_dynamic_pricing() -> dict | None:
    """Загружает активные тарифы из БД для публичной страницы биллинга."""
    try:
        active_plans = (
            TariffPlan.query
            .filter_by(is_active=True)
            .order_by(TariffPlan.order_index.asc(), TariffPlan.plan_id.asc())
            .all()
        )
        if not active_plans:
            return None

        pricing: dict[str, dict[str, list]] = {}
        for p in active_plans:
            if p.exam == 'oge':
                db_key = 'oge'
            elif p.exam == 'ege':
                if p.subject == 'math':
                    db_key = 'ege_prof' if (p.level == 'prof') else 'ege_base'
                else:
                    db_key = 'ege'
            else:
                db_key = p.exam or 'oge'

            fmt = p.format or 'solo'
            if db_key not in pricing:
                pricing[db_key] = {}
            if fmt not in pricing[db_key]:
                pricing[db_key][fmt] = []

            pricing[db_key][fmt].append({
                'id': p.plan_id,
                'label': p.title,
                'price': p.price_rub or 0,
                'desc': p.description or '',
                'hot': bool(p.badge),
                'badge': p.badge,
                'lessons_count': p.lessons_count,
                'allow_trainer': p.allow_trainer,
                'allow_lessons': p.allow_lessons,
                'allow_referral': p.allow_referral,
                'allow_promocode': p.allow_promocode,
                'features': p.features or [],
            })
        return pricing
    except Exception as e:
        logger.warning(f"Could not load dynamic pricing from DB: {e}")
        return None


@billing_bp.route('/billing/plans/public')
def billing_plans_public():
    """Публичная страница тарифов (без авторизации). Подгружает динамические цены из БД с fallback."""
    dynamic_pricing = _build_dynamic_pricing()
    return render_template('billing_plans_public.html', dynamic_pricing=dynamic_pricing)


@billing_bp.route('/billing/plans')
@login_required
def billing_plans():
    _require_admin()
    groups = TariffGroup.query.filter_by(is_active=True).order_by(TariffGroup.order_index.asc(), TariffGroup.group_id.asc()).all()
    plans = TariffPlan.query.order_by(
        TariffPlan.is_active.desc(),
        TariffPlan.group_id.asc().nullsfirst(),
        TariffPlan.order_index.asc(),
        TariffPlan.updated_at.desc(),
        TariffPlan.plan_id.desc(),
    ).all()
    plans_by_group: list[tuple[TariffGroup, list[TariffPlan]]] = []
    for g in groups:
        items = [p for p in plans if p.group_id == g.group_id]
        plans_by_group.append((g, items))
    ungrouped_plans = [p for p in plans if not p.group_id]
    return render_template('billing_plans.html', groups=groups, plans_by_group=plans_by_group, ungrouped_plans=ungrouped_plans)


@billing_bp.route('/billing/plans/new', methods=['POST'])
@login_required
def billing_plan_create():
    _require_admin()
    title = (request.form.get('title') or '').strip()
    if not title:
        flash('Название тарифа обязательно.', 'danger')
        return redirect(url_for('billing.billing_plans'))

    plan = TariffPlan(
        title=title,
        description=(request.form.get('description') or '').strip() or None,
        group_id=request.form.get('group_id', type=int) or None,
        order_index=request.form.get('order_index', type=int) or 0,
        price_rub=request.form.get('price_rub', type=int),
        price_per_lesson_rub=request.form.get('price_per_lesson_rub', type=int),
        period_days=request.form.get('period_days', type=int),
        lessons_count=request.form.get('lessons_count', type=int),
        allow_lessons=True if (request.form.get('allow_lessons') or 'off') == 'on' else False,
        allow_trainer=True if (request.form.get('allow_trainer') or 'off') == 'on' else False,
        is_active=True,
    )
    db.session.add(plan)
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='billing_plan_create', entity='TariffPlan', error=str(e))
        flash('Не удалось создать тариф.', 'danger')
        return redirect(url_for('billing.billing_plans'))

    try:
        audit_logger.log(action='billing_plan_create', entity='TariffPlan', entity_id=plan.plan_id, status='success')
    except Exception:
        pass
    flash('Тариф создан.', 'success')
    return redirect(url_for('billing.billing_plans'))


@billing_bp.route('/billing/plans/<int:plan_id>/toggle', methods=['POST'])
@login_required
def billing_plan_toggle(plan_id: int):
    _require_admin()
    plan = TariffPlan.query.get_or_404(plan_id)
    plan.is_active = not bool(plan.is_active)
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='billing_plan_toggle', entity='TariffPlan', entity_id=plan_id, error=str(e))
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json:
            return jsonify({'success': False, 'error': 'Не удалось изменить статус тарифа.'}), 500
        flash('Не удалось изменить статус тарифа.', 'danger')
        return redirect(url_for('billing.billing_plans'))
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json:
        return jsonify({
            'success': True,
            'plan_id': plan.plan_id,
            'is_active': plan.is_active,
            'message': f'Статус тарифа «{plan.title}» изменён: {"активен" if plan.is_active else "неактивен"}.'
        })
    flash('Статус тарифа обновлён.', 'success')
    return redirect(url_for('billing.billing_plans'))


@billing_bp.route('/billing/plans/<int:plan_id>/update', methods=['POST'])
@login_required
def billing_plan_update(plan_id: int):
    _require_admin()
    plan = TariffPlan.query.get_or_404(plan_id)
    title = (request.form.get('title') or '').strip()
    if title:
        plan.title = title
    plan.description = (request.form.get('description') or '').strip() or None
    plan.price_rub = request.form.get('price_rub', type=int)
    plan.price_per_lesson_rub = request.form.get('price_per_lesson_rub', type=int)
    plan.period_days = request.form.get('period_days', type=int)
    plan.lessons_count = request.form.get('lessons_count', type=int)
    plan.group_id = request.form.get('group_id', type=int) or None
    plan.order_index = request.form.get('order_index', type=int) or 0
    plan.allow_lessons = True if (request.form.get('allow_lessons') or 'off') == 'on' else False
    plan.allow_trainer = True if (request.form.get('allow_trainer') or 'off') == 'on' else False
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='billing_plan_update', entity='TariffPlan', entity_id=plan_id, error=str(e))
        flash('Не удалось обновить тариф.', 'danger')
        return redirect(url_for('billing.billing_plans'))
    flash('Тариф обновлён.', 'success')
    return redirect(url_for('billing.billing_plans'))


@billing_bp.route('/billing/groups/new', methods=['POST'])
@login_required
def billing_group_create():
    _require_admin()
    title = (request.form.get('title') or '').strip()
    if not title:
        flash('Название группы обязательно.', 'danger')
        return redirect(url_for('billing.billing_plans'))
    g = TariffGroup(
        title=title,
        order_index=request.form.get('order_index', type=int) or 0,
        is_active=True,
    )
    db.session.add(g)
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='billing_group_create', entity='TariffGroup', error=str(e))
        flash('Не удалось создать группу.', 'danger')
        return redirect(url_for('billing.billing_plans'))
    flash('Группа создана.', 'success')
    return redirect(url_for('billing.billing_plans'))


@billing_bp.route('/billing/groups/<int:group_id>/toggle', methods=['POST'])
@login_required
def billing_group_toggle(group_id: int):
    _require_admin()
    g = TariffGroup.query.get_or_404(group_id)
    g.is_active = not bool(g.is_active)
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='billing_group_toggle', entity='TariffGroup', entity_id=group_id, error=str(e))
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json:
            return jsonify({'success': False, 'error': 'Не удалось изменить статус группы.'}), 500
        flash('Не удалось изменить статус группы.', 'danger')
        return redirect(url_for('billing.billing_plans'))
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json:
        return jsonify({
            'success': True,
            'group_id': g.group_id,
            'is_active': g.is_active,
            'message': f'Статус группы «{g.title}» обновлён.'
        })
    flash('Статус группы обновлён.', 'success')
    return redirect(url_for('billing.billing_plans'))


@billing_bp.route('/billing/subscriptions')
@login_required
def billing_subscriptions():
    _require_admin()
    preselect_plan_id = request.args.get('plan_id', type=int)
    subs = UserSubscription.query.options(db.joinedload(UserSubscription.user), db.joinedload(UserSubscription.plan)).order_by(UserSubscription.updated_at.desc(), UserSubscription.subscription_id.desc()).limit(300).all()
    groups = TariffGroup.query.filter_by(is_active=True).order_by(TariffGroup.order_index.asc(), TariffGroup.group_id.asc()).all()
    plans = TariffPlan.query.filter_by(is_active=True).order_by(
        TariffPlan.group_id.asc().nullsfirst(),
        TariffPlan.order_index.asc(),
        TariffPlan.title.asc(),
        TariffPlan.plan_id.asc(),
    ).all()
    plans_by_group: list[tuple[TariffGroup, list[TariffPlan]]] = []
    for g in groups:
        items = [p for p in plans if p.group_id == g.group_id]
        if items:
            plans_by_group.append((g, items))
    ungrouped_plans = [p for p in plans if not p.group_id]
    q = (request.args.get('q') or '').strip()
    users_q = User.query
    if q:
        like = f"%{q}%"
        users_q = users_q.filter(User.username.ilike(like))
    users = users_q.order_by(User.id.desc()).limit(200).all()
    return render_template('billing_subscriptions.html', subs=subs, groups=groups, plans=plans, plans_by_group=plans_by_group, ungrouped_plans=ungrouped_plans, users=users, q=q, preselect_plan_id=preselect_plan_id)


@billing_bp.route('/billing/subscriptions/assign', methods=['POST'])
@login_required
def billing_subscription_assign():
    """Назначить/продлить подписку пользователю (upsert)."""
    _require_admin()
    user_id = request.form.get('user_id', type=int)
    plan_id = request.form.get('plan_id', type=int)
    days = request.form.get('days', type=int)
    lessons = request.form.get('lessons', type=int)
    note = (request.form.get('note') or '').strip() or None
    if not user_id:
        flash('Выберите пользователя.', 'danger')
        return redirect(url_for('billing.billing_subscriptions'))

    now = datetime.utcnow()
    plan = TariffPlan.query.get(plan_id) if plan_id else None
    if plan_id and not plan:
        flash('Выбранный тариф не найден.', 'danger')
        return redirect(url_for('billing.billing_subscriptions'))

    active = (
        UserSubscription.query
        .filter_by(user_id=user_id, status='active')
        .order_by(UserSubscription.ends_at.desc().nullslast(), UserSubscription.subscription_id.desc())
        .all()
    )

    def subscription_course(subscription):
        linked_plan = subscription.plan
        return (
            subscription.exam or (linked_plan.exam if linked_plan else None),
            subscription.subject or (linked_plan.subject if linked_plan else None),
            subscription.level or (linked_plan.level if linked_plan else None),
        )

    if plan:
        target_course = (plan.exam, plan.subject, plan.level)
        if any(target_course):
            sub = next((item for item in active if subscription_course(item) == target_course), None)
        else:
            sub = next((item for item in active if item.plan_id == plan.plan_id), None)
    else:
        sub = next((item for item in active if not any(subscription_course(item))), None)

    before_lessons = sub.lessons_remaining if sub else None
    if sub:
        if days:
            base_end = sub.ends_at or now
            if base_end < now:
                base_end = now
            sub.ends_at = base_end + timedelta(days=int(days))
        if lessons:
            current_lessons = sub.lessons_remaining or 0
            sub.lessons_remaining = current_lessons + int(lessons)
        sub.plan_id = plan_id or sub.plan_id
        if plan:
            sub.exam = plan.exam
            sub.subject = plan.subject
            sub.level = plan.level
        sub.started_at = sub.started_at or now
        if note:
            sub.note = note
    else:
        sub = UserSubscription(
            user_id=user_id,
            plan_id=plan_id or None,
            status='active',
            started_at=now,
            ends_at=(now + timedelta(days=int(days))) if days else None,
            lessons_remaining=lessons,
            exam=plan.exam if plan else None,
            subject=plan.subject if plan else None,
            level=plan.level if plan else None,
            note=note,
        )
        db.session.add(sub)

    if lessons and int(lessons) > 0:
        try:
            from app.models import Student
            from app.billing.balance_ledger import record_balance_transaction
            st = Student.query.filter_by(user_id=user_id).first()
            if st:
                plan_title = plan.title if plan else 'Подписка'
                record_balance_transaction(
                    st.student_id,
                    delta=int(lessons),
                    balance_after=int(sub.lessons_remaining if sub.lessons_remaining is not None else (st.lessons_balance or 0)),
                    reason=f'Начисление по тарифу: {plan_title}',
                    kind='topup',
                    actor_user_id=getattr(current_user, 'id', None),
                )
        except Exception:
            pass

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='billing_subscription_assign', entity='UserSubscription', error=str(e))
        flash('Не удалось назначить подписку.', 'danger')
        return redirect(url_for('billing.billing_subscriptions'))

    try:
        if sub and sub.lessons_remaining is not None and (lessons is not None or before_lessons is not None):
            from app.telegram.notifications import notify_lesson_balance_changed
            notify_lesson_balance_changed(
                student_user_id=int(user_id),
                before=before_lessons,
                after=sub.lessons_remaining,
                reason=note or ('Назначение тарифа' if not sub.note else sub.note),
                source='tariff',
            )
    except Exception:
        logger.warning('Failed to notify lesson balance after billing_subscription_assign for user %s', user_id, exc_info=True)

    try:
        audit_logger.log(action='billing_subscription_assign', entity='UserSubscription', entity_id=sub.subscription_id, status='success', metadata={'user_id': user_id, 'plan_id': plan_id, 'days': days, 'lessons': lessons})
    except Exception:
        pass
    flash('Подписка назначена.', 'success')
    return redirect(url_for('billing.billing_subscriptions', plan_id=plan_id or None))


@billing_bp.route('/billing/subscriptions/new', methods=['POST'])
@login_required
def billing_subscription_create():
    _require_admin()
    user_id = request.form.get('user_id', type=int)
    plan_id = request.form.get('plan_id', type=int)
    days = request.form.get('days', type=int)
    note = (request.form.get('note') or '').strip() or None

    if not user_id:
        flash('Выберите пользователя.', 'danger')
        return redirect(url_for('billing.billing_subscriptions'))

    sub = UserSubscription(
        user_id=user_id,
        plan_id=plan_id or None,
        status='active',
        started_at=datetime.utcnow(),
        ends_at=(datetime.utcnow() + timedelta(days=int(days or 30))),
        note=note,
    )
    db.session.add(sub)
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='billing_subscription_create', entity='UserSubscription', error=str(e))
        flash('Не удалось создать подписку.', 'danger')
        return redirect(url_for('billing.billing_subscriptions'))

    try:
        audit_logger.log(action='billing_subscription_create', entity='UserSubscription', entity_id=sub.subscription_id, status='success', metadata={'user_id': user_id, 'plan_id': plan_id})
    except Exception:
        pass
    flash('Подписка создана.', 'success')
    return redirect(url_for('billing.billing_subscriptions'))


@billing_bp.route('/billing/subscriptions/<int:subscription_id>/cancel', methods=['POST'])
@login_required
def billing_subscription_cancel(subscription_id: int):
    _require_admin()
    sub = UserSubscription.query.get_or_404(subscription_id)
    sub.status = 'cancelled'
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='billing_subscription_cancel', entity='UserSubscription', entity_id=subscription_id, error=str(e))
        flash('Не удалось отменить подписку.', 'danger')
        return redirect(url_for('billing.billing_subscriptions'))
    flash('Подписка отменена.', 'success')
    return redirect(url_for('billing.billing_subscriptions'))


@billing_bp.route('/billing/plans/buy_simulate', methods=['POST'])
@login_required
def billing_plans_buy_simulate():
    """Legacy test route. Real subscriptions may not be created from browser data."""
    if not current_app.config.get('TESTING'):
        abort(404)
    if not current_user.is_creator():
        abort(403)

    from datetime import datetime, timedelta
    import re
    from flask import request, redirect, url_for, flash
    from flask_login import current_user
    from app.models import PromoCode, PromoCodeUsage

    goal = request.form.get('goal', 'ege')
    fmt = request.form.get('format', 'solo')
    volume = request.form.get('volume', 'Junior')
    price_str = request.form.get('price', '15000')
    promocode_str = (request.form.get('promocode') or '').strip().upper()

    plan_title = f"{fmt.capitalize()} ({goal.upper()}) - {volume}"
    
    try:
        # Ищем существующий тариф или создаем его
        plan = TariffPlan.query.filter_by(title=plan_title).first()
        if not plan:
            # Извлекаем кол-во уроков из лейбла, например "Junior (8 уроков)" -> 8
            lessons_match = re.search(r'(\d+)\s*урок', volume, re.IGNORECASE)
            lessons_count = int(lessons_match.group(1)) if lessons_match else 8
            if 'solo' in fmt.lower():
                lessons_count = 0 # В solo уроков может не быть, это доступ к тренажеру

            plan = TariffPlan(
                title=plan_title,
                description=f"Имитационный тариф для {goal.upper()} {fmt.capitalize()} ({volume})",
                price_rub=int(price_str),
                lessons_count=lessons_count,
                allow_lessons=True,
                allow_trainer=True,
                is_active=True
            )
            db.session.add(plan)
            db.session.commit()

        # Применяем промокод
        promocode = None
        discount_percent = 0
        discount_rub = 0
        bonus_lessons = 0
        bonus_days = 0
        
        if promocode_str:
            promocode = PromoCode.query.filter_by(code=promocode_str).first()
            if not promocode:
                flash(f"Промокод '{promocode_str}' не существует.", "danger")
                return redirect(url_for('billing.billing_plans_public'))
            
            if not promocode.is_active:
                flash(f"Промокод '{promocode_str}' неактивен.", "danger")
                return redirect(url_for('billing.billing_plans_public'))
                
            now = datetime.utcnow()
            if promocode.starts_at and promocode.starts_at > now:
                flash(f"Промокод '{promocode_str}' еще не действует.", "danger")
                return redirect(url_for('billing.billing_plans_public'))
                
            if promocode.expires_at and promocode.expires_at < now:
                flash(f"Срок действия промокода '{promocode_str}' истек.", "danger")
                return redirect(url_for('billing.billing_plans_public'))
                
            if promocode.usage_limit is not None and promocode.usage_count >= promocode.usage_limit:
                flash(f"Промокод '{promocode_str}' исчерпал лимит использований.", "danger")
                return redirect(url_for('billing.billing_plans_public'))
                
            # Промокод валиден! Собираем бонусы
            discount_percent = promocode.discount_percent or 0
            discount_rub = promocode.discount_rub or 0
            bonus_lessons = promocode.bonus_lessons or 0
            bonus_days = promocode.bonus_days or 0

        # Рассчитываем итоговую цену и параметры подписки
        price_val = int(price_str)
        if discount_percent:
            price_val = int(price_val * (100 - discount_percent) / 100)
        if discount_rub:
            price_val = max(0, price_val - discount_rub)

        subscription_days = 30 + bonus_days
        total_lessons = plan.lessons_count + bonus_lessons

        # Создаем подписку
        sub = UserSubscription(
            user_id=current_user.id,
            plan_id=plan.plan_id,
            status='active',
            started_at=datetime.utcnow(),
            ends_at=datetime.utcnow() + timedelta(days=subscription_days),
            lessons_remaining=total_lessons,
            note=f"Имитация покупки тарифа на сайте. Цена: {price_val} руб. (промокод: {promocode_str or 'нет'})"
        )
        db.session.add(sub)
        db.session.commit()

        # Логируем использование промокода
        if promocode:
            promocode.usage_count += 1
            usage = PromoCodeUsage(
                promocode_id=promocode.id,
                user_id=current_user.id,
                subscription_id=sub.subscription_id
            )
            db.session.add(usage)
            db.session.commit()

        msg = f"Оплата проведена успешно! Начислен тариф: {plan_title}. Доступно уроков: {total_lessons}"
        if promocode_str:
            msg += f" (применен промокод {promocode_str})"
        flash(msg, "success")
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error simulating purchase: {e}", exc_info=True)
        flash(f"Ошибка при обработке платежа: {str(e)}", "danger")

    return redirect(url_for('main.dashboard'))


@billing_bp.route('/billing/promocode/validate-public', methods=['POST'])
@csrf.exempt
def billing_promocode_validate_public():
    """Публичная проверка промокода для корзины (работает для гостей и авторизованных)."""
    data = request.get_json(silent=True) or request.form
    raw_code = (data.get('code') or '').strip().upper()
    if not raw_code:
        return jsonify({'success': False, 'message': 'Введите промокод.'}), 400

    try:
        cart_total = max(0, int(data.get('cart_total') or 0))
    except (TypeError, ValueError):
        cart_total = 0

    from app.models import PromoCode, PromoCodeUsage

    promo = PromoCode.query.filter_by(code=raw_code).first()
    if not promo or not promo.is_active:
        return jsonify({'success': False, 'message': f'Промокод «{raw_code}» не найден или неактивен.'}), 404

    now = datetime.utcnow()
    if promo.starts_at and promo.starts_at > now:
        return jsonify({'success': False, 'message': 'Срок действия промокода ещё не начался.'}), 400
    if promo.expires_at and promo.expires_at < now:
        return jsonify({'success': False, 'message': 'Срок действия промокода истёк.'}), 400
    if promo.usage_limit is not None and int(promo.usage_count or 0) >= promo.usage_limit:
        return jsonify({'success': False, 'message': 'Лимит использований промокода исчерпан.'}), 400

    if current_user.is_authenticated:
        if PromoCodeUsage.query.filter_by(promocode_id=promo.id, user_id=current_user.id).first():
            return jsonify({'success': False, 'message': 'Этот промокод уже был использован вашим аккаунтом.'}), 400

    discount_percent = min(100, max(0, int(promo.discount_percent or 0)))
    discount_rub = max(0, int(promo.discount_rub or 0))

    percent_discount_amount = (cart_total * discount_percent) // 100 if discount_percent else 0
    total_discount = min(cart_total, percent_discount_amount + discount_rub)
    final_total = max(0, cart_total - total_discount)

    return jsonify({
        'success': True,
        'code': promo.code,
        'discount_percent': discount_percent,
        'discount_rub': discount_rub,
        'discount_amount': total_discount,
        'final_total': final_total,
        'bonus_lessons': promo.bonus_lessons or 0,
        'bonus_days': promo.bonus_days or 0,
        'message': f'Промокод «{promo.code}» успешно применён!'
    })


@billing_bp.route('/billing/promocode/check', methods=['POST'])
@login_required
def billing_promocode_check():
    from app.billing.promo_service import PromoCodeError, get_eligible_promo_code, get_final_price

    data = request.get_json(silent=True) or request.form
    try:
        plan_id = int(data.get('plan_id'))
    except (TypeError, ValueError):
        plan_id = None
    if not plan_id:
        return jsonify({'success': False, 'message': 'Сначала выберите тариф.'}), 400
    plan = TariffPlan.query.filter_by(plan_id=plan_id, is_active=True).first()
    if not plan:
        return jsonify({'success': False, 'message': 'Тариф недоступен.'}), 404
    try:
        promocode = get_eligible_promo_code(data.get('code'), current_user.id, plan)
    except PromoCodeError as error:
        return jsonify({'success': False, 'message': str(error)}), 400

    return jsonify({
        'success': True,
        'code': promocode.code,
        'discount_percent': promocode.discount_percent,
        'discount_rub': promocode.discount_rub,
        'bonus_lessons': promocode.bonus_lessons,
        'bonus_days': promocode.bonus_days,
        'final_price_rub': get_final_price(plan, promocode),
        'can_redeem_without_payment': get_final_price(plan, promocode) == 0,
    })


@billing_bp.route('/billing/promocode/redeem', methods=['POST'])
@login_required
def billing_promocode_redeem():
    """Redeem only a zero-price promo; paid orders require a verified provider webhook."""
    from app.billing.promo_service import PromoCodeError, redeem_free_promo

    data = request.get_json(silent=True) or request.form
    try:
        plan_id = int(data.get('plan_id'))
    except (TypeError, ValueError):
        plan_id = None
    if not plan_id:
        return jsonify({'success': False, 'message': 'Сначала выберите тариф.'}), 400
    try:
        subscription = redeem_free_promo(data.get('code'), current_user.id, plan_id)
        db.session.commit()
    except PromoCodeError as error:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(error)}), 400
    except Exception:
        db.session.rollback()
        logger.exception('Failed to redeem promo code for user_id=%s', current_user.id)
        return jsonify({'success': False, 'message': 'Не удалось применить промокод.'}), 500

    try:
        audit_logger.log(
            action='billing_promocode_redeem',
            entity='UserSubscription',
            entity_id=subscription.subscription_id,
            status='success',
            metadata={'user_id': current_user.id, 'plan_id': plan_id},
        )
    except Exception:
        logger.warning('Could not audit promo redemption subscription_id=%s', subscription.subscription_id, exc_info=True)
    return jsonify({'success': True, 'subscription_id': subscription.subscription_id})
