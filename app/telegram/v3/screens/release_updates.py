"""Telegram V3 screen & callbacks for Creator-only Release Notes Inbox (/updates)."""
from __future__ import annotations

import html
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from app.models import db
from app.telegram.release_updates import (
    RECIPIENTS_PAGE_SIZE,
    ReleaseUpdateProposal,
    dispatch_proposal,
    format_tomsk,
    get_linked_recipients,
    is_creator_user,
    parse_tomsk_schedule_input,
    quick_schedule_time,
    render_proposal_card,
)
from app.telegram.v3.identity import resolve_user_identity

logger = logging.getLogger(__name__)


def _to_markup(markup_dict: dict) -> InlineKeyboardMarkup:
    rows = []
    for row in (markup_dict or {}).get('inline_keyboard', []):
        out_row = []
        for btn in row:
            if btn.get('url'):
                out_row.append(InlineKeyboardButton(btn['text'], url=btn['url']))
            else:
                out_row.append(InlineKeyboardButton(btn['text'], callback_data=btn['callback_data']))
        rows.append(out_row)
    return InlineKeyboardMarkup(rows)


def _render_list_view() -> tuple[str, InlineKeyboardMarkup]:
    items = (
        ReleaseUpdateProposal.query
        .order_by(ReleaseUpdateProposal.id.desc())
        .limit(10)
        .all()
    )
    if not items:
        return (
            '<b>Предложка обновлений</b>\n\nПока нет черновиков или отправленных релизов.',
            InlineKeyboardMarkup([]),
        )
    status_ru = {
        'draft': 'черновик',
        'scheduled': 'запланировано',
        'sending': 'отправляется',
        'sent': 'отправлено',
        'cancelled': 'отклонено',
    }
    lines = ['<b>Предложка обновлений</b>\n']
    rows = []
    for p in items:
        st = status_ru.get(p.status, p.status)
        extra = f' · {format_tomsk(p.scheduled_for)}' if p.status == 'scheduled' else (f' · {p.sent_count} пол.' if p.status == 'sent' else '')
        lines.append(f'• <b>v{html.escape(p.version)}</b> — {html.escape(p.title or "Без заголовка")} ({st}{extra})')
        rows.append([InlineKeyboardButton(f'v{p.version} ({st})', callback_data=f'v3:ru:open:{p.id}')])
    return '\n'.join(lines), InlineKeyboardMarkup(rows)


def _render_recipients_view(proposal: ReleaseUpdateProposal, page: int = 0) -> tuple[str, InlineKeyboardMarkup]:
    linked = get_linked_recipients()
    selected = {int(x) for x in (proposal.target_user_ids or []) if str(x).isdigit()}
    total = len(linked)
    total_pages = max(1, (total + RECIPIENTS_PAGE_SIZE - 1) // RECIPIENTS_PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    chunk = linked[page * RECIPIENTS_PAGE_SIZE:(page + 1) * RECIPIENTS_PAGE_SIZE]

    role_short = {
        'student': 'ученик',
        'teacher': 'препод',
        'tutor': 'препод',
        'parent': 'родитель',
        'admin': 'админ',
        'creator': 'создатель',
    }
    rows = []
    for u, prof in chunk:
        mark = '☑' if u.id in selected else '☐'
        name = (getattr(u, 'username', None) or f'user#{u.id}')
        tg = f'@{prof.telegram_username}' if getattr(prof, 'telegram_username', None) else ''
        rlabel = role_short.get(str(u.role).lower(), str(u.role).lower())
        label = f'{mark} {name} {tg} ({rlabel})'.strip()[:48]
        rows.append([InlineKeyboardButton(label, callback_data=f'v3:ru:tog:{proposal.id}:{u.id}:{page}')])

    nav_row = []
    if page > 0:
        nav_row.append(InlineKeyboardButton('‹ Назад', callback_data=f'v3:ru:pick:{proposal.id}:{page - 1}'))
    if page + 1 < total_pages:
        nav_row.append(InlineKeyboardButton('Далее ›', callback_data=f'v3:ru:pick:{proposal.id}:{page + 1}'))
    if nav_row:
        rows.append(nav_row)

    rows.append([
        InlineKeyboardButton(f'Отправить выбранным ({len(selected)})', callback_data=f'v3:ru:sel:{proposal.id}:0'),
        InlineKeyboardButton('Тихо выбранным', callback_data=f'v3:ru:sel:{proposal.id}:1'),
    ])
    rows.append([InlineKeyboardButton('Назад к карточке', callback_data=f'v3:ru:open:{proposal.id}')])

    text = (
        f'<b>Выбор получателей · v{html.escape(proposal.version)}</b>\n'
        f'Отмечено: <b>{len(selected)}</b> из {total} (стр. {page + 1}/{total_pages}).\n'
        'Создателю копия отправится автоматически.'
    )
    return text, InlineKeyboardMarkup(rows)


def _render_schedule_view(proposal: ReleaseUpdateProposal) -> tuple[str, InlineKeyboardMarkup]:
    silent_label = 'Тихая (без звука)' if proposal.silent else 'Обычная (со звуком)'
    rows = [
        [InlineKeyboardButton(f'Режим: {silent_label}', callback_data=f'v3:ru:ssil:{proposal.id}')],
        [
            InlineKeyboardButton('Через 1 час', callback_data=f'v3:ru:sq:{proposal.id}:1h'),
            InlineKeyboardButton('Сегодня 18:00', callback_data=f'v3:ru:sq:{proposal.id}:today_18'),
        ],
        [
            InlineKeyboardButton('Сегодня 20:00', callback_data=f'v3:ru:sq:{proposal.id}:today_20'),
            InlineKeyboardButton('Завтра 12:00', callback_data=f'v3:ru:sq:{proposal.id}:tomorrow_12'),
        ],
        [InlineKeyboardButton('Ввести вручную', callback_data=f'v3:ru:sman:{proposal.id}')],
        [InlineKeyboardButton('Назад к карточке', callback_data=f'v3:ru:open:{proposal.id}')],
    ]
    text = (
        f'<b>Запланировать обновление v{html.escape(proposal.version)}</b>\n'
        f'Режим доставки: <b>{silent_label}</b>\n'
        'Выберите время отправки (часовой пояс: <b>Asia/Tomsk</b>):'
    )
    return text, InlineKeyboardMarkup(rows)


async def handle_updates_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    if not chat or chat.type != 'private':
        return
    user, _ = resolve_user_identity(chat.id)
    if not is_creator_user(user):
        await update.effective_message.reply_text('Команда доступна только создателю платформы.')
        return
    text, markup = _render_list_view()
    await update.effective_message.reply_text(text, parse_mode='HTML', reply_markup=markup)


async def handle_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE, user) -> bool:
    wait = (context.user_data or {}).get('ru_sched_wait')
    if not wait:
        return False
    if not is_creator_user(user):
        context.user_data.pop('ru_sched_wait', None)
        return False
    raw = (getattr(update.effective_message, 'text', '') or '').strip()
    if raw.lower() in {'отмена', '/cancel', 'cancel'}:
        context.user_data.pop('ru_sched_wait', None)
        await update.effective_message.reply_text('Планирование отменено.')
        return True
    try:
        scheduled_utc = parse_tomsk_schedule_input(raw)
    except ValueError as exc:
        await update.effective_message.reply_text(f'{exc}\nПовторите ввод или напишите «отмена».')
        return True

    proposal = db.session.get(ReleaseUpdateProposal, int(wait['proposal_id']))
    context.user_data.pop('ru_sched_wait', None)
    if not proposal or proposal.status in {'sent', 'cancelled'}:
        await update.effective_message.reply_text('Черновик уже отправлен или отменён.')
        return True

    proposal.status = 'scheduled'
    proposal.scheduled_for = scheduled_utc
    db.session.commit()
    card_text, card_markup = render_proposal_card(proposal)
    await update.effective_message.reply_text(card_text, parse_mode='HTML', reply_markup=_to_markup(card_markup))
    return True


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    chat = update.effective_chat
    if not query or not chat:
        return
    user, _ = resolve_user_identity(chat.id)
    if not is_creator_user(user):
        await query.answer('Только для создателя платформы.', show_alert=True)
        return

    parts = (query.data or '').split(':')
    # v3:ru:<action>:<args...>
    action = parts[2] if len(parts) > 2 else 'list'

    if action == 'list':
        text, markup = _render_list_view()
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=markup)
        await query.answer()
        return

    proposal_id = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
    proposal = db.session.get(ReleaseUpdateProposal, proposal_id) if proposal_id else None
    if not proposal:
        await query.answer('Предложка не найдена.', show_alert=True)
        return

    if action == 'open':
        text, markup = render_proposal_card(proposal)
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=_to_markup(markup))
        await query.answer()
        return

    if action == 'aud':
        aud = parts[4] if len(parts) > 4 and parts[4] in {'students', 'teachers', 'both'} else 'both'
        res = dispatch_proposal(proposal.id, audience=aud, silent=bool(proposal.silent))
        text, markup = render_proposal_card(db.session.get(ReleaseUpdateProposal, proposal.id))
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=_to_markup(markup))
        await query.answer('Рассылка поставлена в очередь.' if res.get('ok') else 'Уже обработано.')
        return

    if action == 'tsil':
        proposal.silent = not bool(proposal.silent)
        db.session.commit()
        text, markup = render_proposal_card(proposal)
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=_to_markup(markup))
        await query.answer('Тихий режим: ВКЛ' if proposal.silent else 'Тихий режим: ВЫКЛ')
        return

    if action == 'all':
        silent = (parts[4] == '1') if len(parts) > 4 else False
        res = dispatch_proposal(proposal.id, audience='both', silent=silent)
        text, markup = render_proposal_card(db.session.get(ReleaseUpdateProposal, proposal.id))
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=_to_markup(markup))
        await query.answer('Рассылка поставлена в очередь.' if res.get('ok') else 'Уже обработано.')
        return

    if action == 'pick':
        page = int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else 0
        text, markup = _render_recipients_view(proposal, page=page)
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=markup)
        await query.answer()
        return

    if action == 'tog':
        uid = int(parts[4])
        page = int(parts[5]) if len(parts) > 5 and parts[5].isdigit() else 0
        selected = {int(x) for x in (proposal.target_user_ids or []) if str(x).isdigit()}
        if uid in selected:
            selected.remove(uid)
        else:
            selected.add(uid)
        proposal.target_user_ids = sorted(selected)
        db.session.commit()
        text, markup = _render_recipients_view(proposal, page=page)
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=markup)
        await query.answer()
        return

    if action == 'sel':
        silent = (parts[4] == '1') if len(parts) > 4 else False
        res = dispatch_proposal(proposal.id, send_mode='selected', silent=silent)
        text, markup = render_proposal_card(db.session.get(ReleaseUpdateProposal, proposal.id))
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=_to_markup(markup))
        await query.answer('Выборочная рассылка поставлена.' if res.get('ok') else 'Уже обработано.')
        return

    if action == 'sched':
        text, markup = _render_schedule_view(proposal)
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=markup)
        await query.answer()
        return

    if action == 'ssil':
        proposal.silent = not bool(proposal.silent)
        db.session.commit()
        text, markup = _render_schedule_view(proposal)
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=markup)
        await query.answer()
        return

    if action == 'sq':
        slot = parts[4] if len(parts) > 4 else '1h'
        proposal.status = 'scheduled'
        proposal.scheduled_for = quick_schedule_time(slot)
        db.session.commit()
        text, markup = render_proposal_card(proposal)
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=_to_markup(markup))
        await query.answer(f'Запланировано на {format_tomsk(proposal.scheduled_for)} (Томск)')
        return

    if action == 'sman':
        context.user_data['ru_sched_wait'] = {'proposal_id': proposal.id}
        await query.answer()
        await chat.send_message(
            f'Введите время отправки для <b>v{html.escape(proposal.version)}</b> по Томску:\n'
            '• <code>ДД.ММ ЧЧ:ММ</code> (например <code>26.12 18:30</code>)\n'
            '• или <code>ЧЧ:ММ</code> (например <code>19:00</code>)\n\n'
            'Для отмены напишите <code>отмена</code>.',
            parse_mode='HTML',
        )
        return

    if action == 'unsched':
        if proposal.status == 'scheduled':
            proposal.status = 'draft'
            proposal.scheduled_for = None
            db.session.commit()
        text, markup = render_proposal_card(proposal)
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=_to_markup(markup))
        await query.answer('Расписание отменено.')
        return

    if action == 'cancel':
        if proposal.status not in {'sent', 'cancelled'}:
            proposal.status = 'cancelled'
            proposal.scheduled_for = None
            db.session.commit()
        text, markup = render_proposal_card(proposal)
        await query.edit_message_text(text, parse_mode='HTML', reply_markup=_to_markup(markup))
        await query.answer('Предложка отклонена.')
        return

    await query.answer()
