"""Centralized template builder for BooStudy Telegram notifications.

Renders calm, human, role-tailored HTML notification cards with localized
Russian date/time formatting, natural declensions, and actionable buttons.
"""
from __future__ import annotations

import html
import re
from datetime import datetime
from typing import Any

from app.utils.timezone import to_viewer_tz


RU_MONTHS = (
    'января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
    'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря',
)
RU_WEEKDAYS = ('пн', 'вт', 'ср', 'чт', 'пт', 'сб', 'вс')


def _plural_ru(value: int, one: str, few: str, many: str) -> str:
    n = abs(int(value)) % 100
    if 11 <= n <= 19:
        return many
    tail = n % 10
    if tail == 1:
        return one
    if 2 <= tail <= 4:
        return few
    return many


def _clean_user_text(value: Any, *, max_len: int | None = None) -> str:
    """Strip noisy internal labels from user-facing notification text."""
    text = str(value or '').strip()
    if not text:
        return ''
    text = re.sub(r'\(\s*[+-]?0\s*\)', '', text)
    text = re.sub(r'\s{2,}', ' ', text).strip()
    if max_len and len(text) > max_len:
        text = text[: max_len - 1].rstrip() + '…'
    return html.escape(text)


def _format_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    s = str(value).strip().replace(' ', '')
    m = re.match(r'^([+-]?\d+)$', s)
    return int(m.group(1)) if m else None


def _format_delta_lessons(delta: Any) -> str:
    num = _format_int(delta)
    if num is None:
        return _clean_user_text(delta)
    if num == 0:
        return 'без изменений'
    word = _plural_ru(num, 'урок', 'урока', 'уроков')
    sign = '+' if num > 0 else '−'
    return f'{sign}{abs(num)} {word}'


def _format_lessons_count(count: Any) -> str:
    num = _format_int(count)
    if num is None:
        return _clean_user_text(count)
    return f'{num} {_plural_ru(num, "урок", "урока", "уроков")}'


def _format_minutes_ru(minutes: Any) -> str:
    num = _format_int(minutes)
    if num is None:
        return _clean_user_text(minutes)
    return f'{num} {_plural_ru(num, "минуту", "минуты", "минут")}'


def format_russian_dt(dt: datetime | str | None, viewer_tz: str | None = None) -> str:
    """Format UTC datetime into Russian localized string in viewer's timezone.

    Example: "24 октября (сб) в 18:00 МСК"
    """
    if dt is None:
        return ''
    local = to_viewer_tz(dt, viewer_tz or 'Europe/Moscow')
    if local is None:
        return str(dt)
    month_name = RU_MONTHS[local.month - 1]
    weekday_name = RU_WEEKDAYS[local.weekday()]
    time_str = local.strftime('%H:%M')
    tz_suffix = ' МСК' if (viewer_tz or 'Europe/Moscow') in {'Europe/Moscow', 'MSK'} else f' ({local.tzname() or viewer_tz})'
    return f"{local.day} {month_name} ({weekday_name}) в {time_str}{tz_suffix}"


def _get_user_role_and_tz(user_id: int) -> tuple[str, str]:
    """Retrieve user role and timezone with safe fallback."""
    from app.models import User, UserProfile
    try:
        user = User.query.get(user_id)
        role = getattr(user, 'role', 'student') or 'student'
        tz = getattr(user, 'timezone_iana', None)
        if not tz:
            prof = UserProfile.query.filter_by(user_id=user_id).first()
            tz = getattr(prof, 'timezone', None) or getattr(prof, 'timezone_iana', None)
        return str(role).lower(), str(tz or 'Europe/Moscow')
    except Exception:
        return 'student', 'Europe/Moscow'


def _make_button(text: str, url: str | None = None, callback_data: str | None = None) -> dict:
    btn: dict[str, str] = {'text': text}
    if callback_data:
        btn['callback_data'] = callback_data
    elif url:
        btn['url'] = url
    return {'inline_keyboard': [[btn]]}


def _add_in_bot_action(button: dict | None, text: str, callback_data: str) -> dict:
    in_bot_btn = {'text': text, 'callback_data': callback_data}
    if not button:
        return {'inline_keyboard': [[in_bot_btn]]}
    kb = button.get('inline_keyboard', [])
    for row in kb:
        for b in row:
            if b.get('callback_data') == callback_data:
                return button
    kb.append([in_bot_btn])
    return button


def _is_local_url(url: str | None) -> bool:
    if not url:
        return False
    return '127.0.0.1' in url or 'localhost' in url


def _child_label(student_name: str | None) -> str:
    return f'({_clean_user_text(student_name)})' if student_name else ''


def render_telegram_notification(
    user_id: int,
    kind: str,
    title: str,
    body: str | None = None,
    link_url: str | None = None,
    meta: dict[str, Any] | None = None,
) -> tuple[str, dict | None]:
    """Central entrypoint for rendering notification cards.

    Returns:
        (html_text, reply_markup_dict_or_None)
    """
    meta = meta if isinstance(meta, dict) else {}
    role, user_tz = _get_user_role_and_tz(user_id)
    if meta.get('recipient_role'):
        role = str(meta['recipient_role']).lower().strip()
    elif meta.get('role'):
        role = str(meta['role']).lower().strip()
    if role == 'tutor':
        role = 'teacher'
    kind_norm = (kind or 'generic').lower().strip()

    lines: list[str] = []
    button: dict | None = None

    def _meta_time(*keys: str) -> str:
        for key in keys:
            val = meta.get(key)
            if val:
                return format_russian_dt(val, user_tz)
        return ''

    # -------------------------------------------------------------------------
    # 1. Lessons & Schedule
    # -------------------------------------------------------------------------
    lesson_kinds = {
        'lesson_scheduled', 'lesson_batch_scheduled', 'lesson_rescheduled',
        'lesson_cancelled', 'lesson_reminder', 'lesson_reminder_30',
        'lesson_reminder_60', 'lesson_started', 'lesson_started_student',
        'lesson_material_added', 'lesson_finished',
    }
    if kind_norm in lesson_kinds:
        dt_str = _meta_time('start_time', 'lesson_date', 'scheduled_time', 'start_at')
        student_name = meta.get('student_name')
        teacher_name = meta.get('teacher_name')
        subject = meta.get('subject') or meta.get('topic') or meta.get('lesson_title')
        clean_subject = _clean_user_text(subject)
        clean_student = _clean_user_text(student_name)
        clean_teacher = _clean_user_text(teacher_name)

        if kind_norm == 'lesson_scheduled':
            if role == 'parent':
                who = f' {_child_label(student_name)}' if student_name else ''
                lines.append(f'📅 <b>У вашего ребёнка{who} назначен урок</b>')
            elif role == 'teacher':
                lines.append('📅 <b>Новое занятие в расписании</b>')
                if clean_student:
                    lines.append(f'Ученик: {clean_student}')
            else:
                lines.append('📅 <b>Новый урок в расписании</b>')
            if clean_subject:
                lines.append(f'Тема: {clean_subject}')
            if role != 'teacher' and clean_teacher:
                lines.append(f'Преподаватель: {clean_teacher}')
            if dt_str:
                lines.append(f'Начало: {dt_str}')
            elif body:
                lines.append(_clean_user_text(body))
            lines.append('<i>Проверьте дату и время в расписании.</i>')
            if link_url:
                button = _make_button('📅 Открыть расписание', link_url)

        elif kind_norm == 'lesson_batch_scheduled':
            preview = list(meta.get('items_preview') or [])
            count = _format_int(meta.get('lessons_count')) or len(preview) or 3
            lessons_word = _plural_ru(count, 'урок', 'урока', 'уроков')
            if role == 'parent':
                who = f' {_child_label(student_name)}' if student_name else ''
                lines.append(f'📅 <b>У вашего ребёнка{who} назначено {count} {lessons_word}</b>')
            else:
                lines.append(f'📅 <b>В расписание добавлено {count} {lessons_word}</b>')
            if clean_subject:
                lines.append(f'Предмет: {clean_subject}')
            if clean_teacher:
                lines.append(f'Преподаватель: {clean_teacher}')
            if preview:
                for itm in preview[:4]:
                    lines.append(f'• {_clean_user_text(itm)}')
                if count > 4:
                    rest = count - 4
                    lines.append(f'<i>И ещё {rest} {_plural_ru(rest, "урок", "урока", "уроков")} в расписании.</i>')
            lines.append('<i>Все занятия уже в вашем календаре.</i>')
            button = _make_button('📅 Открыть расписание', link_url or 'https://boostudy.ru/schedule')

        elif kind_norm == 'lesson_rescheduled':
            if role == 'parent':
                who = f' {_child_label(student_name)}' if student_name else ''
                lines.append(f'🔄 <b>Перенесён урок у вашего ребёнка{who}</b>')
            elif role == 'teacher':
                lines.append('🔄 <b>Занятие перенесено</b>')
                if clean_student:
                    lines.append(f'Ученик: {clean_student}')
            else:
                lines.append('🔄 <b>Урок перенесён</b>')
            if clean_subject:
                lines.append(f'Предмет: {clean_subject}')
            if dt_str:
                lines.append(f'Новое время: {dt_str}')
            old_dt = _meta_time('old_start_time')
            if old_dt:
                lines.append(f'<i>Было: {old_dt}</i>')
            elif body and not dt_str:
                lines.append(_clean_user_text(body))
            if link_url:
                button = _make_button('📅 Открыть расписание', link_url)

        elif kind_norm == 'lesson_cancelled':
            if role == 'parent':
                who = f' {_child_label(student_name)}' if student_name else ''
                lines.append(f'❌ <b>Отменён урок у вашего ребёнка{who}</b>')
            elif role == 'teacher':
                lines.append('❌ <b>Занятие отменено</b>')
                if clean_student:
                    lines.append(f'Ученик: {clean_student}')
            else:
                lines.append('❌ <b>Урок отменён</b>')
            if clean_subject:
                lines.append(f'Предмет: {clean_subject}')
            if dt_str:
                lines.append(f'Было запланировано: {dt_str}')
            reason = meta.get('reason')
            if reason:
                lines.append(f'Причина: {_clean_user_text(reason)}')
            elif body:
                lines.append(_clean_user_text(body))
            if role == 'student':
                lines.append('<i>Новое время появится в расписании после согласования.</i>')
            if link_url:
                button = _make_button('📅 Открыть расписание', link_url)

        elif kind_norm in {'lesson_reminder', 'lesson_reminder_30', 'lesson_reminder_60'}:
            default_minutes = 30 if kind_norm == 'lesson_reminder_30' else 60 if kind_norm == 'lesson_reminder_60' else meta.get('minutes_left')
            time_phrase = f'через {_format_minutes_ru(default_minutes)}' if default_minutes else 'скоро'
            if role == 'parent':
                who = f' {_child_label(student_name)}' if student_name else ''
                lines.append(f'⏰ <b>Урок у вашего ребёнка{who} {time_phrase}</b>')
            elif role == 'teacher':
                lines.append(f'⏰ <b>Занятие начнётся {time_phrase}</b>')
                if clean_student:
                    lines.append(f'Ученик: {clean_student}')
            else:
                lines.append(f'⏰ <b>Урок начнётся {time_phrase}</b>')
            if clean_subject:
                lines.append(f'Тема: {clean_subject}')
            if role != 'teacher' and clean_teacher:
                lines.append(f'Преподаватель: {clean_teacher}')
            if dt_str:
                lines.append(f'Начало: {dt_str}')
            elif body:
                lines.append(_clean_user_text(body))
            if role == 'student':
                lines.append('<i>Подключитесь за пару минут до старта.</i>')
            join_url = meta.get('room_url') or link_url
            if join_url:
                button = _make_button('Войти в класс', join_url)

        elif kind_norm == 'lesson_started':
            lines.append('▶️ <b>Время начинать занятие</b>')
            if clean_student:
                lines.append(f'Ученик: {clean_student}')
            if clean_subject:
                lines.append(f'Тема: {clean_subject}')
            lines.append('<i>Откройте комнату, когда будете готовы.</i>')
            room_url = meta.get('room_url') or link_url
            if room_url:
                button = _make_button('Войти в класс', room_url)
            lesson_id = meta.get('lesson_id')
            if lesson_id and role == 'teacher':
                button = _add_in_bot_action(button, 'Отправить ссылку ученику', f'v3:tch:call_link:{lesson_id}')

        elif kind_norm == 'lesson_started_student':
            lines.append('▶️ <b>Преподаватель уже в классе</b>')
            if clean_teacher:
                lines.append(f'Преподаватель: {clean_teacher}')
            if clean_subject:
                lines.append(f'Тема: {clean_subject}')
            lines.append('<i>Заходите на занятие.</i>')
            room_url = meta.get('room_url') or link_url
            if room_url:
                button = _make_button('Войти в класс', room_url)

        elif kind_norm == 'lesson_material_added':
            material_title = meta.get('material_title') or meta.get('title')
            if role == 'parent':
                who = f' {_child_label(student_name)}' if student_name else ''
                lines.append(f'📚 <b>К уроку вашего ребёнка{who} добавлены новые файлы</b>')
            else:
                lines.append('📚 <b>Добавлены новые файлы к уроку</b>')
            if clean_subject:
                lines.append(f'Урок: {clean_subject}')
            if material_title:
                lines.append(f'Название: {_clean_user_text(material_title)}')
            elif body:
                lines.append(_clean_user_text(body))
            if role == 'student':
                lines.append('<i>Посмотрите их перед следующим занятием.</i>')
            if link_url:
                button = _make_button('Открыть урок', link_url)

        elif kind_norm == 'lesson_finished':
            lines.append('✅ <b>Занятие завершено</b>')
            if clean_student:
                lines.append(f'Ученик: {clean_student}')
            if clean_subject:
                lines.append(f'Тема: {clean_subject}')
            lines.append('<i>Оставьте короткую заметку или назначьте домашнее задание.</i>')
            lesson_id = meta.get('lesson_id')
            if lesson_id and role == 'teacher':
                button = _make_button('Добавить заметку к уроку', callback_data=f'lesson_hw_note:{lesson_id}')

    # -------------------------------------------------------------------------
    # 2. Homework & Assignments
    # -------------------------------------------------------------------------
    elif kind_norm in {
        'assignment_assigned', 'teacher_homework_submitted', 'homework_submitted',
        'assignment_submitted', 'homework_checked', 'assignment_graded',
        'homework_returned', 'assignment_returned', 'review_queue',
        'assignment_deadline', 'assignment_deadline_24h', 'assignment_deadline_1h',
        'assignment_overdue', 'teacher_hw_note_reminder', 'lesson_comment',
    }:
        assignment_title = meta.get('assignment_title') or meta.get('title') or (title if title and title != kind else '')
        clean_title = _clean_user_text(assignment_title)
        student_name = meta.get('student_name')
        clean_student = _clean_user_text(student_name)
        deadline_str = _meta_time('deadline', 'deadline_at')
        score = meta.get('score')
        max_score = meta.get('max_score')
        comment = meta.get('teacher_comment') or meta.get('comment') or meta.get('reason')
        clean_comment = _clean_user_text(comment)

        if kind_norm == 'assignment_assigned':
            if role == 'parent':
                who = f' {_child_label(student_name)}' if student_name else ''
                lines.append(f'📝 <b>Новое задание у ребёнка{who}</b>')
            else:
                lines.append('📝 <b>Новое домашнее задание</b>')
            if clean_title:
                lines.append(f'Задание: {clean_title}')
            if deadline_str:
                lines.append(f'Сдать до: {deadline_str}')
            try:
                from app.notifications.service import _format_summary_from_counts_meta
                tg_breakdown = _format_summary_from_counts_meta(meta, compact=False)
            except Exception:
                tg_breakdown = ''
            if tg_breakdown:
                lines.append(_clean_user_text(tg_breakdown))
            elif body:
                lines.append(_clean_user_text(body))
            if role == 'student':
                lines.append('<i>Откройте задание, чтобы увидеть условия и срок сдачи.</i>')
            if link_url:
                btn_txt = '📖 Посмотреть задание' if role == 'parent' else '📖 Перейти к заданию'
                button = _make_button(btn_txt, link_url)
            asg_id = meta.get('assignment_id')
            if asg_id and role == 'student':
                button = _add_in_bot_action(button, 'Открыть в боте', f'v3:stu:hw_item:{asg_id}')

        elif kind_norm in {'teacher_homework_submitted', 'homework_submitted', 'assignment_submitted'}:
            if role == 'teacher':
                lines.append('📥 <b>Ученик сдал домашнее задание</b>')
                if clean_student:
                    lines.append(f'Ученик: {clean_student}')
                if clean_title:
                    lines.append(f'Задание: {clean_title}')
                submitted_at = _meta_time('submitted_at')
                if submitted_at:
                    lines.append(f'Сдано: {submitted_at}')
                elif body and not clean_title:
                    lines.append(_clean_user_text(body))
                auto_summary = _clean_user_text(meta.get('auto_check_summary')) if meta.get('auto_check_summary') else ''
                if auto_summary:
                    lines.append(auto_summary)
                    lines.append('<i>Проверьте работу или опубликуйте результат.</i>')
                else:
                    lines.append('<i>Работа ждёт вашей проверки.</i>')
                if link_url:
                    button = _make_button('Проверить работу', link_url)
                sub_id = meta.get('submission_id')
                if sub_id:
                    button = _add_in_bot_action(button, 'Проверить в боте', f'v3:tch:q_item:{sub_id}')
            elif role == 'parent':
                who = f' {_child_label(student_name)}' if student_name else ''
                lines.append(f'📤 <b>Ваш ребёнок{who} сдал работу</b>')
                if clean_title:
                    lines.append(f'Задание: {clean_title}')
                lines.append('<i>Преподаватель проверит её и пришлёт результат.</i>')
                if link_url:
                    button = _make_button('Посмотреть', link_url)
            else:
                lines.append('📤 <b>Работа отправлена на проверку</b>')
                if clean_title:
                    lines.append(f'Задание: {clean_title}')
                lines.append('<i>Мы сообщим, когда преподаватель проверит решение.</i>')
                if link_url:
                    button = _make_button('Открыть работу', link_url)
                asg_id = meta.get('assignment_id')
                if asg_id:
                    button = _add_in_bot_action(button, 'Открыть в боте', f'v3:stu:hw_item:{asg_id}')

        elif kind_norm in {'homework_checked', 'assignment_graded'}:
            if role == 'parent':
                lines.append('✅ <b>Проверена домашняя работа ребёнка</b>')
                if clean_student:
                    lines.append(f'Ученик: {clean_student}')
            else:
                lines.append('✅ <b>Домашнее задание проверено</b>')
            if clean_title:
                lines.append(f'Задание: {clean_title}')
            if score is not None:
                max_str = f' / {max_score}' if max_score is not None else ''
                lines.append(f'Результат: <b>{html.escape(str(score))}{html.escape(max_str)}</b>')
            if clean_comment:
                lines.append(f'Комментарий: <i>«{clean_comment}»</i>')
            elif body and score is None:
                lines.append(_clean_user_text(body))
            if link_url:
                button = _make_button('📊 Посмотреть результат', link_url)
            asg_id = meta.get('assignment_id')
            if asg_id and role == 'student':
                button = _add_in_bot_action(button, 'Результат в боте', f'v3:stu:hw_item:{asg_id}')

        elif kind_norm in {'homework_returned', 'assignment_returned'}:
            if role == 'parent':
                who = f' {_child_label(student_name)}' if student_name else ''
                lines.append(f'🔄 <b>Работа вашего ребёнка{who} возвращена на доработку</b>')
            else:
                lines.append('🔄 <b>Работа возвращена на доработку</b>')
            if clean_title:
                lines.append(f'Задание: {clean_title}')
            if score is not None:
                max_str = f' / {max_score}' if max_score is not None else ''
                lines.append(f'Текущий балл: <b>{html.escape(str(score))}{html.escape(max_str)}</b>')
            returned_tasks = meta.get('returned_tasks') if isinstance(meta.get('returned_tasks'), list) else []
            if role == 'student' and returned_tasks:
                lines.append('')
                lines.append('<b>Задания на доработку:</b>')
                for rt in returned_tasks[:12]:
                    if not isinstance(rt, dict):
                        continue
                    pos = rt.get('position')
                    r_score = rt.get('score')
                    r_max = rt.get('max_score')
                    r_comment = _clean_user_text(rt.get('comment')) if rt.get('comment') else ''
                    label = f'• Задание {html.escape(str(pos))}' if pos is not None else '• Задание'
                    if r_score is not None and r_max is not None:
                        label += f' ({html.escape(str(r_score))}/{html.escape(str(r_max))})'
                    if r_comment:
                        label += f' — <i>{r_comment}</i>'
                    lines.append(label)
                if len(returned_tasks) > 12:
                    lines.append(f'• …и ещё {len(returned_tasks) - 12}')
            elif role == 'parent' and returned_tasks:
                lines.append(f'Заданий на доработку: {len(returned_tasks)}')
            if clean_comment:
                lines.append(f'Общий отзыв: <i>«{clean_comment}»</i>')
            elif body and not returned_tasks:
                lines.append(_clean_user_text(body))
            if role == 'student':
                lines.append('')
                lines.append('<i>Внесите правки и отправьте работу повторно.</i>')
            if link_url:
                btn_txt = 'Открыть замечания' if role == 'parent' else 'Исправить работу'
                button = _make_button(btn_txt, link_url)
            asg_id = meta.get('assignment_id')
            if asg_id and role == 'student':
                button = _add_in_bot_action(button, 'Открыть в боте', f'v3:stu:hw_item:{asg_id}')

        elif kind_norm in {'assignment_deadline', 'assignment_deadline_24h', 'assignment_deadline_1h'}:
            if kind_norm == 'assignment_deadline_24h':
                lines.append('⏰ <b>До сдачи задания остался день</b>')
            elif kind_norm == 'assignment_deadline_1h':
                lines.append('⏰ <b>До сдачи задания остался час</b>')
            else:
                lines.append('⏰ <b>Скоро срок сдачи задания</b>')
            if clean_title:
                lines.append(f'Задание: {clean_title}')
            if deadline_str:
                lines.append(f'Сдать до: {deadline_str}')
            lines.append('<i>Успейте отправить решение до окончания срока.</i>')
            if link_url:
                button = _make_button('Открыть задание', link_url)

        elif kind_norm == 'assignment_overdue':
            lines.append('⚠️ <b>Срок сдачи задания прошёл</b>')
            if clean_title:
                lines.append(f'Задание: {clean_title}')
            if deadline_str:
                lines.append(f'Срок был: {deadline_str}')
            lines.append('<i>Откройте работу — вы всё ещё можете отправить решение преподавателю.</i>')
            if link_url:
                button = _make_button('Открыть работу', link_url)

        elif kind_norm == 'review_queue':
            pending_count = _format_int(meta.get('pending_count')) or 1
            works_word = _plural_ru(pending_count, 'работа ждёт', 'работы ждут', 'работ ждут')
            lines.append('📥 <b>Очередь проверки домашних заданий</b>')
            lines.append(f'Сейчас {pending_count} {works_word} проверки.')
            if body:
                lines.append(_clean_user_text(body))
            if link_url:
                button = _make_button('Перейти к проверке', link_url)
            if role == 'teacher':
                button = _add_in_bot_action(button, 'Открыть очередь в боте', 'v3:tch:queue')

        elif kind_norm == 'teacher_hw_note_reminder':
            lines.append('📝 <b>Не забудьте про домашнее задание</b>')
            if clean_student:
                lines.append(f'Ученик: {clean_student}')
            lines.append('К прошедшему занятию ещё не добавлена заметка или ДЗ.')
            lesson_id = meta.get('lesson_id')
            if lesson_id and role in {'teacher', 'creator'}:
                button = _make_button('Добавить заметку', callback_data=f'lesson_hw_note:{lesson_id}')

        elif kind_norm == 'lesson_comment':
            lines.append('💬 <b>Новый комментарий к заданию</b>')
            if role == 'teacher' and clean_student:
                lines.append(f'Ученик: {clean_student}')
            if clean_title:
                lines.append(f'Задание: {clean_title}')
            if body:
                lines.append(f'<i>«{_clean_user_text(body)}»</i>')
            if link_url:
                button = _make_button('Ответить в задании', link_url)

    # -------------------------------------------------------------------------
    # 3. Family Links & Parent Comments
    # -------------------------------------------------------------------------
    elif kind_norm in {
        'family_link_created', 'family_link_confirmed',
        'family_link_revoked', 'family_link_removed',
        'family_learning_comment',
    }:
        student_name = meta.get('student_name')
        parent_name = meta.get('parent_name')
        other_name = meta.get('relative_name') or (student_name if role == 'parent' else parent_name) or student_name or parent_name
        clean_other = _clean_user_text(other_name)

        if kind_norm == 'family_link_created':
            lines.append('👨‍👩‍👧 <b>Запрос на привязку семейного аккаунта</b>')
            if clean_other:
                lines.append(f'От кого: {clean_other}')
            lines.append('<i>Подтвердите связь в разделе «Семья», чтобы делиться расписанием и успехами.</i>')
        elif kind_norm == 'family_link_confirmed':
            lines.append('👨‍👩‍👧 <b>Семейная связь подтверждена</b>')
            if clean_other:
                lines.append(f'Связанный профиль: {clean_other}')
            lines.append('<i>Теперь расписание и результаты занятий видны в семейном доступе.</i>')
        elif kind_norm == 'family_learning_comment':
            who = f' {_child_label(student_name)}' if student_name else ''
            lines.append(f'💬 <b>Комментарий преподавателя о вашем ребёнке{who}</b>')
            teacher_name = meta.get('teacher_name')
            if teacher_name:
                lines.append(f'От: {_clean_user_text(teacher_name)}')
            text_body = body or meta.get('comment')
            if text_body:
                lines.append(f'<i>«{_clean_user_text(text_body)}»</i>')
        else:
            lines.append('👨‍👩‍👧 <b>Семейная связь отключена</b>')
            if clean_other:
                lines.append(f'Профиль: {clean_other}')
            lines.append('<i>Доступ к расписанию и результатам больше не активен.</i>')
            if body:
                lines.append(_clean_user_text(body))

        if link_url:
            button = _make_button('Открыть раздел «Семья»', link_url)

    # -------------------------------------------------------------------------
    # 4. System, Support & Operational Alerts (admin / creator)
    # -------------------------------------------------------------------------
    elif kind_norm in {'system_critical_error', 'system_errors', 'operational_alert'}:
        if kind_norm == 'system_critical_error':
            lines.append('🚨 <b>Критический сбой платформы</b>')
        elif kind_norm == 'operational_alert':
            lines.append('⚠️ <b>Требуется внимание к работе сервиса</b>')
        else:
            lines.append('⚠️ <b>Сбой фонового сервиса</b>')
        service = meta.get('service') or meta.get('component')
        if service:
            lines.append(f'Узел: {_clean_user_text(service)}')
        detail = meta.get('error_text') or meta.get('alert_text') or body or title
        if detail:
            lines.append(_clean_user_text(detail, max_len=500))
        lines.append('<i>Проверьте состояние сервисов в панели администратора.</i>')
        if link_url:
            button = _make_button('Открыть статус', link_url)

    elif kind_norm == 'lesson_reminder_response':
        lines.append('ℹ️ <b>Ответ на напоминание об уроке</b>')
        student_name = meta.get('student_name')
        subject = meta.get('subject')
        response = meta.get('response') or body
        if student_name:
            lines.append(f'Ученик: {_clean_user_text(student_name)}')
        if subject:
            lines.append(f'Предмет: {_clean_user_text(subject)}')
        if response:
            lines.append(f'Ответ: {_clean_user_text(response)}')

    elif kind_norm == 'bug_report_reply':
        lines.append('💬 <b>Ответ службы поддержки</b>')
        ticket = meta.get('ticket_id')
        category = meta.get('category')
        if ticket:
            cat_part = f' · {_clean_user_text(category)}' if category else ''
            lines.append(f'Обращение №{_clean_user_text(str(ticket).lstrip("#"))}{cat_part}')
        reply_txt = body or meta.get('reply_text')
        if reply_txt:
            lines.append(_clean_user_text(reply_txt))
        lines.append('<i>Если вопрос остался, ответьте прямо в обращении.</i>')
        if link_url:
            button = _make_button('Открыть обращение', link_url)

    # -------------------------------------------------------------------------
    # 5. Billing & Lesson Balance
    # -------------------------------------------------------------------------
    elif kind_norm in {'lesson_balance_changed', 'low_lessons', 'package_exhausted'}:
        rem = meta.get('lessons_remaining')
        delta = meta.get('delta')
        reason = meta.get('reason')
        student_name = meta.get('student_name')
        if kind_norm == 'lesson_balance_changed':
            if role == 'parent':
                who = f' {_child_label(student_name)}' if student_name else ''
                lines.append(f'💳 <b>Обновлён баланс занятий у вашего ребёнка{who}</b>')
            else:
                lines.append('💳 <b>Баланс занятий обновлён</b>')
            delta_num = _format_int(delta)
            if delta is not None and delta_num != 0:
                lines.append(f'Изменение: <b>{_format_delta_lessons(delta)}</b>')
            if rem is not None:
                lines.append(f'Осталось: {_format_lessons_count(rem)}')
            if reason:
                lines.append(f'Причина: {_clean_user_text(reason)}')
            button = _make_button('Открыть баланс', link_url or 'https://boostudy.ru/billing')
        elif kind_norm == 'low_lessons':
            if role == 'parent':
                who = f' {_child_label(student_name)}' if student_name else ''
                lines.append(f'⚠️ <b>Заканчиваются занятия у вашего ребёнка{who}</b>')
            else:
                lines.append('⚠️ <b>Заканчивается пакет занятий</b>')
            if rem is not None:
                lines.append(f'Осталось: <b>{_format_lessons_count(rem)}</b>.')
            lines.append('<i>Продлите пакет, чтобы сохранить удобное время в расписании.</i>')
            button = _make_button('Пополнить баланс', link_url or 'https://boostudy.ru/billing')
        elif kind_norm == 'package_exhausted':
            if role == 'parent':
                who = f' {_child_label(student_name)}' if student_name else ''
                lines.append(f'⏸ <b>Занятия у вашего ребёнка{who} закончились</b>')
            else:
                lines.append('⏸ <b>Оплаченные занятия закончились</b>')
            lines.append('На балансе 0 уроков. Пополните пакет, чтобы продолжить занятия.')
            button = _make_button('Выбрать пакет', link_url or 'https://boostudy.ru/billing')

    # -------------------------------------------------------------------------
    # 6. Broadcast & Announcements
    # -------------------------------------------------------------------------
    elif kind_norm in {'news', 'announcement', 'broadcast'}:
        sender_name = meta.get('sender_name')
        if kind_norm == 'news':
            lines.append('📰 <b>Новости BooStudy</b>')
        elif kind_norm == 'announcement':
            lines.append('📢 <b>Важное объявление</b>')
        else:
            lines.append('✉️ <b>Сообщение от преподавателя</b>')
        if sender_name:
            lines.append(f'От: {_clean_user_text(sender_name)}')
        clean_title = _clean_user_text(title)
        if clean_title and title not in ('news', 'announcement', 'broadcast'):
            lines.append(f'<b>{clean_title}</b>')
        text_body = body or meta.get('body') or meta.get('text')
        if text_body:
            lines.append(_clean_user_text(text_body))
        if link_url:
            button = _make_button('Подробнее', link_url)

    elif kind_norm in {'new_gradebook_entry', 'subscription_expiring'}:
        lines.append('ℹ️ <b>Этот тип уведомлений отключён</b>')
        lines.append('Актуальные данные всегда доступны в вашем кабинете.')

    # -------------------------------------------------------------------------
    # 7. Achievements & Digests
    # -------------------------------------------------------------------------
    elif kind_norm in {'achievement', 'achievement_unlocked'}:
        lines.append('🏆 <b>Новое достижение!</b>')
        ach_title = meta.get('achievement_title') or meta.get('title') or title
        if ach_title:
            lines.append(f'<b>«{_clean_user_text(ach_title)}»</b>')
        desc = body or meta.get('description')
        if desc:
            lines.append(_clean_user_text(desc))
        if link_url:
            button = _make_button('Мои достижения', link_url)

    elif kind_norm == 'child_digest':
        student_name = meta.get('student_name')
        who = f' {_child_label(student_name)}' if student_name else ''
        lines.append(f'📊 <b>Итоги недели: ваш ребёнок{who}</b>')
        if body:
            lines.append(_clean_user_text(body))
        else:
            attended = _format_int(meta.get('attended_lessons'))
            completed = _format_int(meta.get('completed_hw'))
            avg_score = meta.get('avg_score')
            if attended is not None:
                lines.append(f'Посещено: {attended} {_plural_ru(attended, "урок", "урока", "уроков")}')
            if completed is not None:
                lines.append(f'Выполнено ДЗ: {completed}')
            if avg_score is not None:
                lines.append(f'Средний результат: {html.escape(str(avg_score))}')
        if link_url:
            button = _make_button('Открыть отчёт', link_url)

    elif kind_norm == 'daily_digest':
        lines.append('☀️ <b>План на сегодня</b>')
        if body:
            lines.append(_clean_user_text(body))
        else:
            summary_text = meta.get('summary_text')
            lessons_count = _format_int(meta.get('lessons_count'))
            hw_count = _format_int(meta.get('hw_pending_count'))
            if summary_text:
                lines.append(_clean_user_text(summary_text))
            elif lessons_count is not None:
                lines.append(f'Уроков сегодня: {lessons_count}')
            if hw_count is not None:
                label = 'Работ на проверке' if role == 'teacher' else 'Домашних заданий к сдаче'
                lines.append(f'{label}: {hw_count}')
        if link_url:
            button = _make_button('Открыть расписание', link_url)

    elif kind_norm == 'workspace_digest':
        period_map = {'morning': 'Утренний план', 'evening': 'Итоги дня', 'weekly': 'Сводка за неделю'}
        period_label = period_map.get(str(meta.get('digest_period') or ''), 'Сводка кабинета')
        lines.append(f'📊 <b>{period_label}</b>')
        if body:
            lines.append(_clean_user_text(body))
        else:
            lines.append('Актуальные события и задачи собраны в вашем кабинете.')
        if link_url:
            button = _make_button('Открыть кабинет', link_url)

    elif kind_norm == 'storage_file_shared':
        item_kind = str(meta.get('item_kind') or 'file').strip().lower()
        is_note = item_kind == 'note'
        sender_raw = str(meta.get('sender_name') or '').strip()
        if sender_raw.lower() in ('', 'преподаватель', 'учитель', 'teacher', 'tutor'):
            sender_phrase = (
                'Преподаватель добавил для вас заметку:'
                if is_note
                else 'Преподаватель добавил для вас файл:'
            )
        else:
            sender_esc = _clean_user_text(sender_raw, max_len=120)
            sender_phrase = (
                f'Преподаватель {sender_esc} добавил для вас заметку:'
                if is_note
                else f'Преподаватель {sender_esc} добавил для вас файл:'
            )
        file_esc = _clean_user_text(meta.get('file_name') or ('Заметка' if is_note else 'Файл'), max_len=240)
        folder_raw = str(meta.get('folder_name') or '').strip()
        note_esc = _clean_user_text(meta.get('note') or '', max_len=400)

        header = '📝 <b>Новая заметка в вашем хранилище</b>' if is_note else '📎 <b>Новый материал в вашем хранилище</b>'
        lines.append(header)
        lines.append('')
        lines.append(sender_phrase)
        lines.append(f'<b>«{file_esc}»</b>')
        if folder_raw and folder_raw.lower() not in ('все файлы', 'корень', 'root'):
            lines.append(f'Папка: <i>{_clean_user_text(folder_raw, max_len=120)}</i>')
        if note_esc:
            lines.append('')
            lines.append(f'Комментарий: {note_esc}')
        if link_url:
            button = _make_button('Открыть хранилище', link_url)

    elif kind_norm == 'personal_task_due':
        lines.append('📌 <b>Срок личной задачи наступил</b>')
        task_title = meta.get('task_title') or meta.get('title')
        if task_title:
            lines.append(f'Задача: {_clean_user_text(task_title)}')
        elif body:
            lines.append(_clean_user_text(body))
        lines.append('<i>Отметьте задачу выполненной или перенесите срок.</i>')
        if link_url:
            button = _make_button('Открыть задачу', link_url)

    elif kind_norm == 'qa_bug_created':
        bug_id = _clean_user_text(meta.get('bug_id') or '')
        sev = _clean_user_text(meta.get('severity') or 'HIGH').upper()
        module = _clean_user_text(meta.get('module') or '—', max_len=80)
        bug_title = _clean_user_text(meta.get('bug_title') or title or 'Без заголовка', max_len=240)
        reporter = _clean_user_text(meta.get('actor_name') or '—', max_len=80)
        case_ref = _clean_user_text(meta.get('case_ref') or '', max_len=160)
        page_url = _clean_user_text(meta.get('page_url') or '', max_len=240)
        lines.append(f'<b>QA · Новый баг-репорт #{bug_id}</b>')
        lines.append(f'<b>Критичность:</b> <code>{sev}</code>  ·  <b>Модуль:</b> {module}')
        if case_ref:
            lines.append(f'<b>Кейс / шаг:</b> {case_ref}')
        lines.append(f'<b>Суть:</b> {bug_title}')
        lines.append(f'<b>Завёл(а):</b> {reporter}')
        if page_url:
            lines.append(f'<b>URL:</b> <code>{page_url}</code>')
        if isinstance(meta.get('reply_markup'), dict):
            button = meta['reply_markup']
        elif link_url:
            button = _make_button('Открыть в QA Center', link_url)

    elif kind_norm == 'qa_block_created':
        rr_id = _clean_user_text(meta.get('rr_id') or '')
        run_title = _clean_user_text(meta.get('run_title') or '—', max_len=140)
        case_title = _clean_user_text(meta.get('case_title') or title or 'Кейс', max_len=180)
        step_label = _clean_user_text(meta.get('step_label') or '—', max_len=120)
        reason = _clean_user_text(meta.get('reason') or body or 'Причина не указана', max_len=360)
        actor = _clean_user_text(meta.get('actor_name') or '—', max_len=80)
        lines.append(f'<b>QA · Новый BLOCK #{rr_id}</b>')
        lines.append(f'<b>Прогон:</b> {run_title}')
        lines.append(f'<b>Кейс:</b> {case_title}')
        lines.append(f'<b>Шаг:</b> {step_label}')
        lines.append(f'<b>Причина:</b> {reason}')
        lines.append(f'<b>Отметил(а):</b> {actor}')
        if isinstance(meta.get('reply_markup'), dict):
            button = meta['reply_markup']
        elif link_url:
            button = _make_button('Открыть прогон', link_url)

    elif kind_norm == 'qa_retest_requested':
        entity_label = _clean_user_text(meta.get('entity_label') or title or 'Баг', max_len=160)
        fix_ver = _clean_user_text(meta.get('fix_version') or '', max_len=64)
        fix_note = _clean_user_text(meta.get('fix_note') or body or 'Готово к повторной проверке.', max_len=500)
        actor = _clean_user_text(meta.get('actor_name') or 'Создатель', max_len=80)
        lines.append(f'<b>QA · Отправлено на ретест</b>')
        lines.append(f'<b>Объект:</b> {entity_label}')
        if fix_ver:
            lines.append(f'<b>Версия фикса:</b> <code>{fix_ver}</code>')
        lines.append(f'<b>Что исправлено:</b> {fix_note}')
        lines.append(f'<b>Передал(а):</b> {actor}')
        if isinstance(meta.get('reply_markup'), dict):
            button = meta['reply_markup']
        elif link_url:
            button = _make_button('Открыть в Sandbox', link_url)

    elif kind_norm == 'qa_retest_verified':
        entity_label = _clean_user_text(meta.get('entity_label') or title or 'Баг', max_len=160)
        actor = _clean_user_text(meta.get('actor_name') or 'Главный админ', max_len=80)
        comment = _clean_user_text(meta.get('comment') or '', max_len=300)
        lines.append('<b>QA · Фикс подтверждён</b>')
        lines.append(f'<b>Объект:</b> {entity_label}')
        lines.append(f'<b>Проверил(а):</b> {actor}')
        if comment:
            lines.append(f'<b>Комментарий:</b> {comment}')
        if isinstance(meta.get('reply_markup'), dict):
            button = meta['reply_markup']
        elif link_url:
            button = _make_button('Открыть в QA Center', link_url)

    elif kind_norm == 'qa_retest_reopened':
        entity_label = _clean_user_text(meta.get('entity_label') or title or 'Баг', max_len=160)
        actor = _clean_user_text(meta.get('actor_name') or 'Главный админ', max_len=80)
        comment = _clean_user_text(meta.get('comment') or body or 'Возвращено на доработку.', max_len=400)
        lines.append('<b>QA · Возвращено в доработку</b>')
        lines.append(f'<b>Объект:</b> {entity_label}')
        lines.append(f'<b>Вернул(а):</b> {actor}')
        lines.append(f'<b>Комментарий:</b> {comment}')
        if isinstance(meta.get('reply_markup'), dict):
            button = meta['reply_markup']
        elif link_url:
            button = _make_button('Открыть в QA Center', link_url)

    elif kind_norm == 'qa_run_created':
        run_title = _clean_user_text(meta.get('run_title') or title or 'Новый прогон', max_len=180)
        app_ver = _clean_user_text(meta.get('app_version') or '', max_len=32)
        scope_label = _clean_user_text(meta.get('scope_label') or 'Полный регресс', max_len=80)
        case_count = _format_int(meta.get('case_count')) or 0
        actor = _clean_user_text(meta.get('actor_name') or 'Создатель', max_len=80)
        lines.append('<b>QA · Создан новый релизный прогон</b>')
        lines.append(f'<b>Прогон:</b> {run_title}')
        if app_ver:
            lines.append(f'<b>Версия:</b> <code>v{app_ver}</code>  ·  <b>Режим:</b> {scope_label}')
        else:
            lines.append(f'<b>Режим:</b> {scope_label}')
        lines.append(f'<b>Кейсов:</b> {case_count}  ·  <b>Создал(а):</b> {actor}')
        if isinstance(meta.get('reply_markup'), dict):
            button = meta['reply_markup']
        elif link_url:
            button = _make_button('Начать прогон в HUD', link_url)

    elif kind_norm == 'qa_ping':
        actor = _clean_user_text(meta.get('actor_name') or 'Создатель', max_len=80)
        ver = _clean_user_text(meta.get('app_version') or '', max_len=32)
        lines.append('<b>QA · Проверка связи с ботом</b>')
        lines.append('Канал уведомлений BooStudy QA активен и готов к работе.')
        if ver:
            lines.append(f'<b>Версия:</b> <code>v{ver}</code>  ·  <b>Отправил(а):</b> {actor}')
        else:
            lines.append(f'<b>Отправил(а):</b> {actor}')
        lines.append('<i>Нажмите /qa для открытия сводки релизов и ретеста.</i>')
        if isinstance(meta.get('reply_markup'), dict):
            button = meta['reply_markup']

    elif kind_norm == 'parent_contact_request':
        sender_role_label = _clean_user_text(meta.get('sender_role_label') or 'Родитель', max_len=40)
        sender_name = _clean_user_text(meta.get('sender_name') or '', max_len=120)
        student_name = _clean_user_text(meta.get('student_name') or '', max_len=120)
        topic = _clean_user_text(meta.get('topic') or 'Общий вопрос', max_len=120)
        preferred_dt = _meta_time('preferred_at')
        msg_text = _clean_user_text(meta.get('message') or body or '', max_len=1000)

        lines.append(f'<b>Новое обращение · {topic}</b>')
        if sender_name:
            lines.append(f'<b>{sender_role_label}:</b> {sender_name}')
        if student_name:
            lines.append(f'<b>Ученик:</b> {student_name}')
        if preferred_dt:
            lines.append(f'<b>Желаемое время:</b> {preferred_dt}')
        if msg_text:
            lines.append('')
            lines.append(msg_text)
        if link_url:
            button = _make_button('Открыть обращение', link_url)

    elif kind_norm == 'lesson_reschedule_requested':
        sender_role_label = _clean_user_text(meta.get('sender_role_label') or 'Родитель', max_len=40)
        sender_name = _clean_user_text(meta.get('sender_name') or '', max_len=120)
        student_name = _clean_user_text(meta.get('student_name') or '', max_len=120)
        lesson_topic = _clean_user_text(meta.get('lesson_topic') or '', max_len=160)
        lesson_dt = _meta_time('lesson_date')
        req_dt = _meta_time('requested_date')
        comment_text = _clean_user_text(meta.get('comment') or body or '', max_len=1000)

        lines.append('<b>Запрос на перенос урока</b>')
        if sender_name:
            lines.append(f'<b>{sender_role_label}:</b> {sender_name}')
        if student_name:
            lines.append(f'<b>Ученик:</b> {student_name}')
        if lesson_topic:
            lines.append(f'<b>Урок:</b> {lesson_topic}')
        if lesson_dt:
            lines.append(f'<b>Текущее время:</b> {lesson_dt}')
        if req_dt:
            lines.append(f'<b>Желаемое время:</b> {req_dt}')
        if comment_text:
            lines.append('')
            lines.append(comment_text)
        if link_url:
            button = _make_button('Открыть запрос', link_url)

    elif kind_norm == 'parent_contact_request_resolved':
        status_label = _clean_user_text(meta.get('status_label') or 'Обновлено', max_len=60)
        student_name = _clean_user_text(meta.get('student_name') or '', max_len=120)
        topic = _clean_user_text(meta.get('topic') or '', max_len=120)
        teacher_name = _clean_user_text(meta.get('teacher_name') or '', max_len=120)
        response_text = _clean_user_text(meta.get('teacher_response') or body or '', max_len=1200)

        lines.append(f'<b>Обращение: {status_label}</b>')
        if topic:
            lines.append(f'<b>Тема:</b> {topic}')
        if student_name:
            lines.append(f'<b>Ученик:</b> {student_name}')
        if teacher_name:
            lines.append(f'<b>Преподаватель:</b> {teacher_name}')
        if response_text:
            lines.append('')
            lines.append(f'<b>Ответ преподавателя:</b> {response_text}')
        if link_url:
            button = _make_button('Открыть в кабинете', link_url)

    elif kind_norm == 'lesson_reschedule_resolved':
        decision = str(meta.get('decision') or '').lower()
        status_label = 'Одобрено' if decision == 'approved' else ('Отклонено' if decision == 'declined' else 'Обновлено')
        student_name = _clean_user_text(meta.get('student_name') or '', max_len=120)
        lesson_topic = _clean_user_text(meta.get('lesson_topic') or '', max_len=160)
        teacher_name = _clean_user_text(meta.get('teacher_name') or '', max_len=120)
        response_text = _clean_user_text(meta.get('teacher_response') or body or '', max_len=1200)

        lines.append(f'<b>Запрос на перенос: {status_label}</b>')
        if student_name:
            lines.append(f'<b>Ученик:</b> {student_name}')
        if lesson_topic:
            lines.append(f'<b>Урок:</b> {lesson_topic}')
        if teacher_name:
            lines.append(f'<b>Преподаватель:</b> {teacher_name}')
        if response_text:
            lines.append('')
            lines.append(f'<b>Комментарий:</b> {response_text}')
        if link_url:
            button = _make_button('Открыть расписание', link_url)

    else:
        clean_title = _clean_user_text(title or 'Уведомление')
        lines.append(f'🔔 <b>{clean_title}</b>')
        if body:
            lines.append(_clean_user_text(body))
        if link_url:
            button = _make_button('Открыть в BooStudy', link_url)

    if link_url and _is_local_url(link_url):
        lines.append('')
        lines.append('<i>Локальная ссылка (для проверки)</i>')

    text = '\n'.join(lines)
    from app.telegram.sessions import ecosystem_enabled
    if ecosystem_enabled() and not kind_norm.startswith('qa_'):
        workspace_button = _workspace_button(user_id, role, kind_norm, meta)
        if workspace_button:
            button = {'inline_keyboard': [[{'text': 'Открыть в кабинете', 'web_app': {'url': workspace_button}}]]}
    return text, button


def _workspace_button(user_id, role, kind, meta):
    from urllib.parse import urlencode, urlsplit
    from app.telegram.v3.ui import get_mini_app_url
    base = get_mini_app_url()
    parsed = urlsplit(base)
    if parsed.scheme != 'https' or not parsed.netloc or parsed.username or parsed.query or parsed.fragment:
        return None
    target = workspace_notification_target(user_id, role, kind, meta)
    return base + '?' + urlencode(target) if target else None


def workspace_notification_target(user_id, role, kind, meta):
    """Resolve a notification to a currently authorized workspace object."""
    from app.telegram.family_access import parent_event_area
    from app.telegram.assignment_access import authorized_assignment, positive_id
    from app.telegram.application import available_contexts
    from app.models import Student, Submission, User, db
    from app.telegram.workspace import WorkspaceError, _scope
    meta = meta if isinstance(meta, dict) else {}
    if kind == 'family_learning_comment' and role == 'parent':
        from app.family_comments import comment_recipient_allowed
        if comment_recipient_allowed(user_id, meta):
            return {'context': 'parent', 'section': 'family_comments', 'child_id': int(meta['student_id'])}
        return None
    if role not in {
        'teacher', 'tutor', 'student', 'parent', 'admin', 'creator'}:
        return None
    aid, sid, lid = (positive_id(meta.get(k)) for k in ('assignment_id', 'submission_id', 'lesson_id'))
    work_kinds = {'assignment_assigned', 'assignment_deadline', 'teacher_homework_submitted',
                  'homework_submitted', 'assignment_submitted', 'homework_checked', 'assignment_graded',
                  'homework_returned', 'assignment_returned', 'review_queue'}
    work = kind in work_kinds and (aid or sid)
    lesson = lid and (kind.startswith('lesson_') or parent_event_area(kind) == 'schedule')
    finance = parent_event_area(kind) == 'finance'
    if not (work or lesson or finance):
        return None
    user = db.session.get(User, user_id)
    if not user or not user.is_active:
        return None
    contexts = available_contexts(user)
    if role == 'teacher' and role not in contexts and 'tutor' in contexts:
        role = 'tutor'
    if role not in contexts:
        return None
    args = {'context': role}
    if work and role in {'teacher', 'tutor', 'student', 'parent'}:
        if any(meta.get(key) is not None and not positive_id(meta[key])
               for key in ('assignment_id', 'submission_id', 'student_id')):
            return None
        sub = db.session.get(Submission, sid) if sid else None
        if sid and not sub:
            return None
        if not aid and sub:
            aid = sub.assignment_id
        student = positive_id(meta.get('student_id'))
        if sub and student and sub.student_id != student:
            return None
        if role == 'parent' and not student and sub:
            student = sub.student_id
        if role in {'teacher', 'tutor'} and not sid:
            return None
        access = authorized_assignment(user, aid, submission_id=sid, student_id=student, context=role)
        if not access or not access[1]:
            return None
        sub = access[1]
        args.update(section='review' if role in {'teacher', 'tutor'} else 'homework',
                    assignment_id=aid, submission_id=sub.submission_id, student_id=sub.student_id)
        if role == 'parent':
            args['child_id'] = sub.student_id
    elif finance:
        if role not in {'teacher', 'tutor', 'student', 'parent'}:
            return None
        if any(meta.get(key) is not None and not positive_id(meta[key]) for key in ('student_id', 'student_user_id')):
            return None
        ids = _scope(user, role, 'finance')
        query = Student.query.filter(Student.student_id.in_(ids), Student.is_active.is_(True))
        if meta.get('student_id') is not None:
            query = query.filter(Student.student_id == positive_id(meta['student_id']))
        if meta.get('student_user_id') is not None:
            query = query.filter(Student.user_id == positive_id(meta['student_user_id']))
        elif meta.get('student_id') is None and role != 'student':
            return None
        students = query.limit(2).all()
        if len(students) != 1:
            return None
        args.update(section='finance', item_id=students[0].student_id)
        if role == 'parent':
            args['child_id'] = students[0].student_id
    elif lesson:
        from app.telegram.entity_details import authorized_lesson
        try:
            authorized = authorized_lesson(user, role, lid)
        except WorkspaceError:
            return None
        if role == 'parent' and parent_event_area(kind) == 'learning':
            from app.telegram.family_access import parent_students
            if not meta.get('family_safe') or authorized.student_id not in parent_students(user, 'learning'):
                return None
        if meta.get('student_id') is not None and positive_id(meta['student_id']) != authorized.student_id:
            return None
        if meta.get('student_user_id') is not None:
            student = db.session.get(Student, authorized.student_id)
            if not student or positive_id(meta['student_user_id']) != student.user_id:
                return None
        args.update(section='schedule', item_id=lid)
        if role == 'parent':
            args['child_id'] = authorized.student_id
    else:
        return None
    return args
