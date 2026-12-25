"""Telegram V3 handlers for release feedback reactions/ratings & Command Center stats."""
from __future__ import annotations

import html
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from app.models import User
from app.telegram.release_feedback import (
    FEEDBACK_PROMPT_TEXT,
    REACTION_EMOJI_MAP,
    REACTION_LABEL_MAP,
    build_release_feedback_keyboard,
    clear_awaiting_feedback,
    get_all_releases_feedback_summary,
    get_awaiting_feedback,
    get_release_feedback_stats,
    notify_creator_new_feedback_comment,
    record_release_comment,
    record_release_reaction,
    set_awaiting_feedback,
)
from app.telegram.v3.identity import resolve_user_identity

logger = logging.getLogger(__name__)

RELEASES_PAGE_SIZE = 7
COMMENTS_PAGE_SIZE = 5


def _to_markup(markup_dict: dict) -> InlineKeyboardMarkup:
    rows = []
    for row in (markup_dict or {}).get('inline_keyboard', []):
        rows.append([
            InlineKeyboardButton(btn['text'], url=btn['url'])
            if btn.get('url')
            else InlineKeyboardButton(btn['text'], callback_data=btn['callback_data'])
            for btn in row
        ])
    return InlineKeyboardMarkup(rows)


def _is_admin_or_creator(user: User | None) -> bool:
    if not user:
        return False
    roles = {str(r).lower() for r in (user.roles() if hasattr(user, 'roles') else [getattr(user, 'role', '')])}
    return bool(roles & {'creator', 'admin', 'chief_admin'})


def _mini_bar(count: int, total: int, width: int = 8) -> str:
    if total <= 0 or count <= 0:
        return '░' * width
    filled = max(1, min(width, round((count / total) * width)))
    return '█' * filled + '░' * (width - filled)


def render_release_stats_list(page: int = 0) -> tuple[str, InlineKeyboardMarkup]:
    summary = get_all_releases_feedback_summary()
    totals = summary['totals']
    items = summary['items']
    total_pages = max(1, (len(items) + RELEASES_PAGE_SIZE - 1) // RELEASES_PAGE_SIZE)
    page = max(0, min(int(page), total_pages - 1))
    chunk = items[page * RELEASES_PAGE_SIZE:(page + 1) * RELEASES_PAGE_SIZE]

    avg_str = f'{totals["avg_rating"]:.2f}' if totals.get('avg_rating') is not None else '—'
    lines = [
        '📊 <b>Статистика релизов BooStudy</b>',
        f'Всего релизов: <b>{totals["releases"]}</b> (отправлено: {totals["sent_releases"]})',
        f'Средняя оценка: <b>★ {avg_str}</b> ({totals["total_ratings"]}) · Реакций: <b>{totals["total_reactions"]}</b> · Отзывов: <b>{totals["total_comments"]}</b>',
        '',
    ]
    rows: list[list[InlineKeyboardButton]] = []
    if not chunk:
        lines.append('<i>Релизов пока нет.</i>')
    for it in chunk:
        ec = it['emoji_counts']
        avg_it = f'★ {it["rating_avg"]:.1f} ({it["rating_count"]})' if it['rating_avg'] is not None else '—'
        status_mark = '✅' if it['status'] == 'sent' else ('🗓' if it['status'] == 'scheduled' else ('⛔' if it['status'] == 'cancelled' else '📝'))
        lines.append(
            f'{status_mark} <b>v{html.escape(it["version"])}</b> · {avg_it} · '
            f'👍{ec["like"]} 🔥{ec["fire"]} 👎{ec["dislike"]} 😢{ec["cry"]} · 💬{it["comment_count"]}'
        )
        btn_label = f'v{it["version"]} · {avg_it} · 💬{it["comment_count"]}'
        rows.append([InlineKeyboardButton(btn_label[:60], callback_data=f'relstats:view:{it["id"]}:0')])

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton('‹ Назад', callback_data=f'relstats:list:{page - 1}'))
    if page + 1 < total_pages:
        nav.append(InlineKeyboardButton('Далее ›', callback_data=f'relstats:list:{page + 1}'))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton('🏠 В меню', callback_data='v3:nav:home')])
    return '\n'.join(lines), InlineKeyboardMarkup(rows)


def render_release_stats_detail(proposal_id: int, comments_page: int = 0) -> tuple[str, InlineKeyboardMarkup]:
    data = get_release_feedback_stats(proposal_id)
    p = data['proposal']
    deliv = data['deliveries']
    ec = data['emoji_counts']
    dist = data['rating_dist']
    avg_str = f'{data["rating_avg"]:.2f} / 5' if data['rating_avg'] is not None else 'нет оценок'

    status_ru = {
        'sent': 'Отправлено',
        'draft': 'Черновик',
        'scheduled': 'Запланировано',
        'cancelled': 'Отклонено',
        'sending': 'Отправляется',
    }.get(p['status'], p['status'])

    lines = [
        f'📊 <b>Статистика релиза v{html.escape(p["version"])}</b>',
        f'<b>{html.escape(p["title"])}</b>',
        f'Статус: <b>{status_ru}</b>' + (f' · {html.escape(p["sent_label"] or p["created_label"])}' if (p["sent_label"] or p["created_label"]) else ''),
        f'Доставлено: <b>{deliv["sent"]}</b> / {max(deliv["total"], p["sent_count"])}',
        '',
        f'<b>Реакции ({data["total_reactions"]}):</b>',
        f'👍 {ec["like"]} · 👎 {ec["dislike"]} · 🔥 {ec["fire"]} · 😢 {ec["cry"]}',
        '',
        f'<b>Оценки ({data["rating_count"]}):</b> ★ <b>{avg_str}</b>',
    ]
    total_r = data['rating_count']
    for star in (5, 4, 3, 2, 1):
        cnt = int(dist.get(str(star), 0))
        lines.append(f'{star}★ <code>{_mini_bar(cnt, total_r)}</code> <b>{cnt}</b>')

    comments = [r for r in data['responses'] if r.get('comment')]
    total_c_pages = max(1, (len(comments) + COMMENTS_PAGE_SIZE - 1) // COMMENTS_PAGE_SIZE)
    comments_page = max(0, min(int(comments_page), total_c_pages - 1))
    chunk = comments[comments_page * COMMENTS_PAGE_SIZE:(comments_page + 1) * COMMENTS_PAGE_SIZE]

    lines.append('')
    lines.append(f'<b>Текстовые отзывы ({len(comments)}):</b>')
    if not chunk:
        lines.append('<i>Пока никто не оставил текстовый комментарий.</i>')
    else:
        role_short = {'student': 'уч.', 'teacher': 'преп.', 'tutor': 'преп.', 'parent': 'род.', 'creator': 'созд.'}
        for r in chunk:
            uname = f' @{html.escape(r["username"])}' if r.get('username') else ''
            rtag = role_short.get(r['role'], r['role'])
            badges = []
            if r.get('emoji_glyph'):
                badges.append(r['emoji_glyph'])
            if r.get('rating'):
                badges.append(f'★{r["rating"]}')
            bstr = (' · ' + ' '.join(badges)) if badges else ''
            lines.append(f'• <b>{html.escape(r["full_name"])}</b>{uname} ({rtag}){bstr}\n  <i>«{html.escape(r["comment"][:320])}»</i>')

    rows: list[list[InlineKeyboardButton]] = []
    if len(comments) > COMMENTS_PAGE_SIZE:
        nav = []
        if comments_page > 0:
            nav.append(InlineKeyboardButton('‹ Назад', callback_data=f'relstats:view:{proposal_id}:{comments_page - 1}'))
        if comments_page + 1 < total_c_pages:
            nav.append(InlineKeyboardButton('Далее ›', callback_data=f'relstats:view:{proposal_id}:{comments_page + 1}'))
        if nav:
            rows.append(nav)
    rows.append([
        InlineKeyboardButton('‹ Ко всем релизам', callback_data='relstats:list:0'),
        InlineKeyboardButton('🔄 Обновить', callback_data=f'relstats:view:{proposal_id}:{comments_page}'),
    ])
    return '\n'.join(lines), InlineKeyboardMarkup(rows)


async def handle_release_feedback_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    chat = update.effective_chat
    if not query or not chat or chat.type != 'private':
        return
    data = str(query.data or '')
    parts = data.split(':')
    if len(parts) < 3:
        await query.answer()
        return

    action = parts[1]
    proposal_id = int(parts[2]) if parts[2].isdigit() else 0
    if not proposal_id:
        await query.answer('Релиз не найден.', show_alert=True)
        return

    if action == 'skip':
        clear_awaiting_feedback(chat.id)
        await query.answer('Хорошо, спасибо за оценку!')
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        return

    user, _ = resolve_user_identity(chat.id)
    emoji = parts[3] if action == 'e' and len(parts) > 3 else None
    rating = int(parts[3]) if action == 'r' and len(parts) > 3 and parts[3].isdigit() else None

    try:
        res = record_release_reaction(
            proposal_id,
            chat_id=chat.id,
            emoji=emoji,
            rating=rating,
            user=user,
            tg_user=update.effective_user,
        )
    except ValueError:
        await query.answer('Некорректный выбор.', show_alert=True)
        return

    entry = res['entry']
    new_markup = _to_markup(
        build_release_feedback_keyboard(
            proposal_id,
            selected_emoji=entry.get('emoji'),
            selected_rating=entry.get('rating'),
        )
    )
    try:
        await query.edit_message_reply_markup(reply_markup=new_markup)
    except Exception:
        pass

    if emoji is not None:
        toast = f'Реакция сохранена: {REACTION_EMOJI_MAP.get(emoji, "")} {REACTION_LABEL_MAP.get(emoji, "")}'.strip()
    else:
        toast = f'Оценка {rating}/5 сохранена'
    await query.answer(toast)

    if res.get('should_prompt'):
        set_awaiting_feedback(chat.id, proposal_id, res.get('version') or '')
        skip_markup = InlineKeyboardMarkup([
            [InlineKeyboardButton('Пропустить', callback_data=f'relfb:skip:{proposal_id}')]
        ])
        await chat.send_message(FEEDBACK_PROMPT_TEXT, reply_markup=skip_markup)


async def handle_release_feedback_text(update: Update, user: User | None) -> bool:
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or chat.type != 'private' or not msg:
        return False
    text = (getattr(msg, 'text', None) or '').strip()
    awaiting = get_awaiting_feedback(chat.id)
    if not awaiting:
        return False
    if not text or text.startswith('/'):
        clear_awaiting_feedback(chat.id)
        return False

    proposal_id = int(awaiting.get('proposal_id') or 0)
    if not proposal_id:
        clear_awaiting_feedback(chat.id)
        return False

    res = record_release_comment(
        proposal_id,
        chat_id=chat.id,
        comment_text=text,
        user=user,
        tg_user=update.effective_user,
    )
    ver = res.get('version') or awaiting.get('version') or str(proposal_id)
    await msg.reply_text(f'Спасибо за обратную связь! Ваш отзыв по обновлению v{ver} сохранён.')
    notify_creator_new_feedback_comment(proposal_id, ver, res['entry'])
    return True


async def handle_release_stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    if not chat or chat.type != 'private':
        return
    clear_awaiting_feedback(chat.id)
    user, _ = resolve_user_identity(chat.id)
    if not _is_admin_or_creator(user):
        await update.effective_message.reply_text('Раздел доступен только создателю и администраторам платформы.')
        return
    text, markup = render_release_stats_list(page=0)
    await update.effective_message.reply_text(text, parse_mode='HTML', reply_markup=markup)


async def handle_release_stats_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    chat = update.effective_chat
    if not query or not chat or chat.type != 'private':
        return
    user, _ = resolve_user_identity(chat.id)
    if not _is_admin_or_creator(user):
        await query.answer('Доступ только для администраторов.', show_alert=True)
        return

    parts = (query.data or '').split(':')
    action = parts[1] if len(parts) > 1 else 'list'
    if action == 'view' and len(parts) > 2 and parts[2].isdigit():
        pid = int(parts[2])
        cpage = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
        text, markup = render_release_stats_detail(pid, comments_page=cpage)
    else:
        page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        text, markup = render_release_stats_list(page=page)

    await query.edit_message_text(text, parse_mode='HTML', reply_markup=markup)
    await query.answer()
