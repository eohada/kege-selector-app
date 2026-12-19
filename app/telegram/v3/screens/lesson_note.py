"""Private lesson-note prompts with short-lived, restart-safe Telegram drafts."""
import json
import secrets
from datetime import timedelta

from app.models import LessonTeacherHomeworkNote, db
from app.telegram.lesson_events import teacher_lesson_prompt_allowed, teacher_lesson_prompt_for_chat
from app.telegram.sessions import SessionUnavailable, _call, _client, _key
from app.telegram.v3.context import get_active_context
from app.telegram.v3.identity import resolve_user_identity
from app.utils.timezone import utc_now

TTL = 900


def clear_draft(chat_id):
    _call(lambda: _client().delete(_key('lesson_note', str(chat_id))))


async def handle_callback(update, context):
    from app.telegram.v3 import navigation as nav
    query, chat = update.callback_query, update.effective_chat
    if not query or not chat:
        return
    lock = None
    try:
        lock = nav.acquire(chat.id)
        if not lock:
            await query.answer('Предыдущее действие ещё выполняется.')
            return
        await _handle_callback(update)
    except SessionUnavailable:
        await query.answer('Навигация временно недоступна. Попробуйте позже.', show_alert=True)
    finally:
        if lock:
            try:
                nav.release(chat.id, lock)
            except SessionUnavailable:
                pass


async def _handle_callback(update):
    query, chat, sender = update.callback_query, update.effective_chat, update.effective_user
    if not query:
        return
    try:
        lesson_id = int((query.data or '').split(':', 1)[1])
    except (ValueError, IndexError):
        await query.answer('Кнопка устарела.', show_alert=True)
        return
    user_id = (teacher_lesson_prompt_for_chat(chat.id, lesson_id)
               if chat and chat.type == 'private' and sender and chat.id == sender.id else None)
    user, _ = resolve_user_identity(chat.id) if user_id else (None, None)
    if not user or user.id != user_id or get_active_context(user) not in {'teacher', 'tutor'}:
        await query.answer('Переключитесь в роль преподавателя и откройте актуальный урок.', show_alert=True)
        return
    from app.telegram.v3.screens.work_answers import clear_input
    clear_input(chat.id)
    draft = {'user_id': user.id, 'lesson_id': lesson_id, 'key': secrets.token_urlsafe(24), 'stage': 'text'}
    _call(lambda: _client().setex(_key('lesson_note', str(chat.id)), TTL, json.dumps(draft)))
    await query.answer()
    from app.telegram.v3.navigation import send_temporary_card
    await send_temporary_card(update, 'Введите текст личной заметки по ДЗ одним сообщением. Для отмены используйте /cancel.')


async def handle_input(update, user):
    chat_id = update.effective_chat.id
    key = _key('lesson_note', str(chat_id))
    raw = _call(lambda: _client().get(key))
    if not raw:
        return False
    draft = json.loads(raw)
    message = update.effective_message
    role = get_active_context(user)
    if (draft.get('user_id') != user.id or role not in {'teacher', 'tutor'}
            or not teacher_lesson_prompt_allowed(user.id, draft.get('lesson_id'))):
        clear_draft(chat_id)
        await message.reply_text('Доступ к уроку изменился. Откройте актуальное меню.')
        return True
    text = (getattr(message, 'text', '') or '').strip()
    if draft.get('stage') == 'text':
        if not text or len(text) > 4000:
            await message.reply_text('Введите заметку длиной до 4000 символов.')
            return True
        draft.update(stage='minutes', text=text)
        _call(lambda: _client().setex(key, TTL, json.dumps(draft)))
        from app.telegram.v3.navigation import send_temporary_card
        await send_temporary_card(update, 'Через сколько минут напомнить? Введите число от 5 до 10080.')
        return True
    if draft.get('stage') != 'minutes' or len(text) > 5 or not text.isdecimal() or not 5 <= int(text) <= 10080:
        await message.reply_text('Введите число минут от 5 до 10080.')
        return True
    from app.telegram.command_store import execute_once
    from app.telegram.workspace import WorkspaceError
    data = {'idempotency_key': draft['key'], 'confirmed': True, 'lesson_id': draft['lesson_id'],
            'text': draft['text'], 'minutes': int(text)}

    def save():
        if not teacher_lesson_prompt_allowed(user.id, data['lesson_id']):
            raise WorkspaceError('lesson_forbidden')
        note = LessonTeacherHomeworkNote(lesson_id=data['lesson_id'], teacher_user_id=user.id,
                                         homework_text=data['text'], remind_at=utc_now() + timedelta(minutes=data['minutes']))
        db.session.add(note)
        db.session.flush()
        return {'id': note.note_id}

    try:
        execute_once(user, role, 'lesson.note', data, save)
    except WorkspaceError:
        db.session.rollback()
        clear_draft(chat_id)
        await message.reply_text('Заметка не сохранена. Откройте урок заново.')
        return True
    clear_draft(chat_id)
    from app.telegram.v3.navigation import send_temporary_card
    await send_temporary_card(update, 'Заметка сохранена. Напоминание запланировано.')
    return True
