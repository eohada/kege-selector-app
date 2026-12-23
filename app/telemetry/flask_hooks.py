"""Centralized Flask & Celery telemetry hooks for BooStudy / ORISTERA.

Provides owner-readable Russian audit context without manual ID decoding:
  - Formatted actor_name: "Имя Фамилия (@логин, #ID)" (or "@логин (#ID)")
  - Lightweight read-only before_request entity snapshots in flask.g (safe for DELETE!)
  - Rich before -> after diffs for Lessons/Schedule, Assignments/Submissions,
    Balance/Tariffs, Users/Roles/Family Ties, Support Tickets, and Auth/Profile
  - Zero raw endpoint function names; safe sanitized field summary fallback
  - Explicit 4xx/5xx, got_request_exception (weak=False), hidden HTTP 200 JSON errors,
    Flask flash errors, Celery task_failure/task_retry, and client JS/fetch errors
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import traceback
import uuid
from collections import deque
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from flask import g, got_request_exception, jsonify, request, session
from sqlalchemy.orm.exc import DetachedInstanceError

from app.telemetry.product_events import (
    emit_product_event,
    normalize_actor_role,
    sanitize_payload,
    sanitize_text,
)

_DEFAULT_VIEWER_TZ = "Asia/Tomsk"
_MONTHS_SHORT_RU = {
    1: "янв.",
    2: "фев.",
    3: "мар.",
    4: "апр.",
    5: "мая",
    6: "июн.",
    7: "июл.",
    8: "авг.",
    9: "сен.",
    10: "окт.",
    11: "ноя.",
    12: "дек.",
}

_MAX_CLIENT_ERROR_BODY = 16 * 1024
_CLIENT_ERROR_RATE_LIMIT = 20
_CLIENT_ERROR_WINDOW_SEC = 60.0
_AUTOSAVE_THROTTLE_SEC = 300.0
_MAX_INSPECT_JSON_BYTES = 256 * 1024
_MAX_TARGET_LEN = 390

_rate_lock = threading.Lock()
_rate_buckets: dict[str, deque[float]] = {}
_autosave_lock = threading.Lock()
_autosave_last_ts: dict[str, float] = {}

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

_NOISE_PAYLOAD_FIELDS = frozenset({
    "client_id",
    "context_type",
    "context_id",
    "assignment_task_id",
    "playback_frames",
    "ui_state",
    "open_tabs",
    "active_file",
    "files",
    "revision",
    "version",
    "ack_ts",
})

_AUTOSAVE_PATHS = frozenset({
    "/task-workspace/api/code",
    "/task-workspace/api/save",
    "/task-workspace/api/board",
    "/task-workspace/api/state",
    "/workspace/api/canvas/save",
})

_NOISE_GET_PREFIXES = (
    "/static/",
    "/font/",
    "/health",
    "/ready",
    "/favicon.ico",
    "/api/presence/",
    "/api/telemetry/",
    "/api/audit-log",
    "/.well-known/",
)

_BOT_PROBE_PREFIXES = (
    "/.env",
    "/.git",
    "/.svn",
    "/.hg",
    "/.aws",
    "/wp-",
    "/xmlrpc.php",
    "/favicon.ico",
    "/apple-touch-icon",
    "/robots.txt",
)

_SENSITIVE_FIELDS = (
    "password",
    "passwd",
    "pwd",
    "token",
    "secret",
    "csrf",
    "cookie",
    "authorization",
    "api_key",
    "dsn",
    "session",
)

_LESSON_STATUS_RU = {
    "planned": "Запланирован",
    "scheduled": "Запланирован",
    "in_progress": "Идёт",
    "started": "Идёт",
    "completed": "Проведён",
    "done": "Проведён",
    "cancelled": "Отменён",
    "canceled": "Отменён",
    "rescheduled": "Перенесён",
    "missed": "Пропущен",
    "no_show": "Пропущен",
    "draft": "Черновик",
}

_SUBMISSION_STATUS_RU = {
    "assigned": "Назначено",
    "in_progress": "В работе",
    "submitted": "Сдано",
    "checked": "Проверено",
    "graded": "Проверено",
    "returned": "На доработке",
    "needs_revision": "На доработке",
    "completed": "Завершено",
    "revoked": "Отозвано",
}

_ASSIGNMENT_TYPE_RU = {
    "homework": "ДЗ",
    "classwork": "Классная работа",
    "exam": "Пробник/Экзамен",
    "test": "Тест",
}

_ROLE_RU = {
    "creator": "Создатель",
    "chief_admin": "Ст. админ",
    "admin": "Админ",
    "tutor": "Преподаватель",
    "teacher": "Преподаватель",
    "student": "Ученик",
    "parent": "Родитель",
    "tester": "Тестировщик",
    "chief_tester": "Гл. тестировщик",
    "content_maker": "Контент-мейкер",
    "designer": "Дизайнер",
    "guest": "Гость",
    "system": "Система",
}

_BUG_STATUS_RU = {
    "new": "Новое",
    "in_progress": "В работе",
    "resolved": "Решено",
    "rejected": "Отклонено",
    "closed": "Закрыто",
}

_FIELD_LABELS_RU = {
    "name": "Имя",
    "first_name": "Имя",
    "last_name": "Фамилия",
    "username": "Логин",
    "email": "Email",
    "phone": "Телефон",
    "role": "Роль",
    "status": "Статус",
    "subject": "Предмет",
    "topic": "Тема",
    "title": "Название",
    "duration": "Длительность",
    "lesson_date": "Дата",
    "lesson_type": "Тип урока",
    "lesson_format": "Формат",
    "notes": "Заметка",
    "comment": "Комментарий",
    "feedback": "Комментарий",
    "teacher_feedback": "Комментарий",
    "reason": "Причина",
    "cancel_reason": "Причина",
    "reschedule_reason": "Причина",
    "lessons_balance": "Баланс уроков",
    "target_score": "Цель баллов",
    "total_score": "Балл",
    "score": "Балл",
    "delta": "Изменение",
    "set_to": "Новое значение",
    "amount": "Сумма",
    "deadline": "Дедлайн",
    "is_active": "Активность",
    "category": "Категория",
    "priority": "Приоритет",
    "severity": "Критичность",
    "description": "Описание",
    "diagnostic_level": "Уровень",
    "timezone": "Часовой пояс",
    "timezone_iana": "Часовой пояс",
    "access_level": "Доступ",
}

# Exact endpoint name -> (section, Russian action label)
_ENDPOINT_LABELS: dict[str, tuple[str, str]] = {
    # Расписание и уроки
    "schedule_create_lesson": ("Расписание и уроки", "Назначил урок в расписании"),
    "create_schedule_lesson_api": ("Расписание и уроки", "Назначил урок в расписании"),
    "lesson_manual_create": ("Расписание и уроки", "Создал урок вручную"),
    "lesson_new": ("Расписание и уроки", "Создал урок ученику"),
    "schedule_reschedule_lesson": ("Расписание и уроки", "Перенёс урок в расписании"),
    "schedule_update_lesson": ("Расписание и уроки", "Обновил урок в расписании"),
    "update_schedule_lesson_api": ("Расписание и уроки", "Изменил урок в расписании"),
    "schedule_set_status": ("Расписание и уроки", "Изменил статус урока"),
    "schedule_delete_lesson": ("Расписание и уроки", "Удалил урок из расписания"),
    "schedule_bulk_delete_lessons": ("Расписание и уроки", "Массово удалил уроки"),
    "schedule_toggle_test_lesson": ("Расписание и уроки", "Переключил флаг тестового урока"),
    "schedule_regenerate_ics_token": ("Расписание и уроки", "Обновил ссылку календаря (.ics)"),
    "schedule_templates_create": ("Расписание и уроки", "Создал шаблон слота расписания"),
    "schedule_templates_delete": ("Расписание и уроки", "Удалил шаблон слота расписания"),
    "schedule_templates_create_from_lesson": ("Расписание и уроки", "Сохранил урок как шаблон"),
    "schedule_templates_apply_week": ("Расписание и уроки", "Применил шаблон расписания на неделю"),
    "api_schedule_recurring_create": ("Расписание и уроки", "Создал регулярную серию уроков"),
    "api_schedule_recurring_reschedule_instance": ("Расписание и уроки", "Перенёс занятие из серии"),
    "api_schedule_recurring_cancel_instance": ("Расписание и уроки", "Отменил занятие из серии"),
    "api_schedule_recurring_update_future": ("Расписание и уроки", "Обновил будущие занятия серии"),
    "api_schedule_recurring_update_series": ("Расписание и уроки", "Обновил серию регулярных уроков"),
    "api_schedule_recurring_pause": ("Расписание и уроки", "Поставил серию уроков на паузу"),
    "api_schedule_recurring_resume": ("Расписание и уроки", "Возобновил серию уроков"),
    "api_schedule_availability_weekly": ("Расписание и уроки", "Обновил рабочие часы в расписании"),
    "api_schedule_availability_exceptions_add": ("Расписание и уроки", "Добавил исключение доступности"),
    "api_schedule_availability_exceptions_delete": ("Расписание и уроки", "Удалил исключение доступности"),
    "lesson_start": ("Уроки", "Запустил урок"),
    "student_start_lesson": ("Уроки", "Запустил урок ученика"),
    "lesson_complete": ("Уроки", "Завершил урок"),
    "lesson_edit": ("Уроки", "Отредактировал урок"),
    "lesson_delete": ("Уроки", "Удалил урок"),
    "lesson_delete_material": ("Уроки", "Удалил материал урока"),
    "lesson_content_save": ("Уроки", "Сохранил конспект урока"),
    "lesson_content_blocks_save": ("Уроки", "Сохранил блоки материала урока"),
    "lesson_homework_save": ("Уроки", "Обновил домашнее задание к уроку"),
    "lesson_homework_not_assigned": ("Уроки", "Отметил, что ДЗ к уроку не задано"),
    "lesson_homework_delete_task": ("Уроки", "Удалил задачу из ДЗ урока"),
    "lesson_homework_auto_check": ("Уроки", "Запустил автопроверку ДЗ урока"),
    "lesson_classwork_auto_check": ("Уроки", "Запустил автопроверку классной работы"),
    "lesson_exam_auto_check": ("Уроки", "Запустил автопроверку пробника"),
    "lesson_review_summary_save": ("Уроки", "Сохранил итоги проверки урока"),
    "lesson_messages_send": ("Уроки", "Отправил сообщение в чате урока"),
    "lesson_student_notes_save": ("Уроки", "Сохранил личные заметки к уроку"),
    "lesson_os_code_save": ("Уроки", "Сохранил код на уроке"),
    "lesson_livekit_admin_end": ("Уроки", "Завершил видеокомнату урока"),
    "lesson_livekit_admin_mute": ("Уроки", "Выключил микрофон участника"),
    "lesson_livekit_admin_remove": ("Уроки", "Удалил участника из видеокомнаты"),
    "lesson_room_kick": ("Уроки", "Исключил участника из комнаты урока"),
    "lesson_room_unban": ("Уроки", "Снял блокировку участника в комнате"),
    "lesson_room_quick_add_task": ("Уроки", "Добавил задачу в комнату урока"),
    "lesson_room_insert_tasks": ("Уроки", "Вставил задачи в комнату урока"),
    "lesson_room_task_visibility": ("Уроки", "Изменил видимость задачи на уроке"),
    "lesson_room_task_answer_visibility": ("Уроки", "Изменил видимость ответа на уроке"),
    "check_lesson_room_task_api": ("Уроки", "Проверил задачу на уроке"),
    # Домашние задания и проверки
    "distribute_assignment": ("Домашние задания", "Выдал домашнее задание"),
    "assignment_builder_save_draft": ("Домашние задания", "Сохранил черновик ДЗ"),
    "assignment_import_ai_json": ("Домашние задания", "Импортировал ДЗ из AI JSON"),
    "assignment_update": ("Домашние задания", "Обновил домашнее задание"),
    "assignment_add_tasks": ("Домашние задания", "Добавил задачи в ДЗ"),
    "assignment_archive": ("Домашние задания", "Архивировал домашнее задание"),
    "assignment_duplicate": ("Домашние задания", "Дублировал домашнее задание"),
    "assignment_review_bulk_update": ("Домашние задания", "Массово проверил работы"),
    "assignments_accepted_clear": ("Домашние задания", "Очистил список принятых работ"),
    "submission_start": ("Домашние задания", "Начал выполнение ДЗ"),
    "submission_autosave": ("Домашние задания", "Автосохранил черновик ДЗ"),
    "submission_submit": ("Домашние задания", "Сдал домашнее задание"),
    "submission_submit_task": ("Домашние задания", "Сдал ответ на задачу ДЗ"),
    "submission_grade_save": ("Домашние задания", "Проверил и оценил работу"),
    "submission_quick_return": ("Домашние задания", "Вернул работу на доработку"),
    "submission_revoke": ("Домашние задания", "Отозвал сдачу ДЗ"),
    "submission_publish_results": ("Домашние задания", "Опубликовал результаты проверки"),
    "submission_comment_create": ("Домашние задания", "Оставил комментарий к работе"),
    "submission_comment_delete": ("Домашние задания", "Удалил комментарий к работе"),
    "submission_save_comments": ("Домашние задания", "Сохранил комментарии к проверке"),
    "submission_run_code": ("Песочница задач", "Запустил код в песочнице"),
    "submission_save_code": ("Домашние задания", "Сохранил код решения"),
    "upload_answer_file": ("Домашние задания", "Загрузил файл ответа к ДЗ"),
    "teacher_quick_comments": ("Домашние задания", "Изменил быстрые комментарии проверки"),
    "api_submission_ai_review_accept": ("Домашние задания", "Принял AI-разбор работы"),
    "api_submission_ai_review_dismiss": ("Домашние задания", "Отклонил AI-разбор работы"),
    "api_submission_ai_review_rerun": ("Домашние задания", "Перезапустил AI-разбор работы"),
    # Баланс, тарифы и оплаты
    "api_update_lessons_remaining": ("Баланс и оплаты", "Изменил остаток уроков"),
    "student_update_balance": ("Баланс и оплаты", "Изменил баланс уроков"),
    "admin_tariffs_create": ("Баланс и оплаты", "Создал тариф"),
    "admin_tariffs_edit": ("Баланс и оплаты", "Изменил тариф"),
    "admin_tariffs_delete": ("Баланс и оплаты", "Удалил тариф"),
    "admin_tariffs_toggle": ("Баланс и оплаты", "Переключил активность тарифа"),
    "admin_tariffs_assign_student": ("Баланс и оплаты", "Назначил тариф ученику"),
    "admin_tariffs_subscription_update": ("Баланс и оплаты", "Обновил подписку ученика"),
    "admin_tariffs_subscription_cancel": ("Баланс и оплаты", "Отменил подписку ученика"),
    "admin_promocodes_create": ("Баланс и оплаты", "Создал промокод"),
    "admin_promocodes_update": ("Баланс и оплаты", "Изменил промокод"),
    "admin_promocodes_delete": ("Баланс и оплаты", "Удалил промокод"),
    "admin_promocodes_toggle": ("Баланс и оплаты", "Переключил активность промокода"),
    "billing_plan_create": ("Баланс и оплаты", "Создал тарифный план"),
    "billing_plan_update": ("Баланс и оплаты", "Изменил тарифный план"),
    "billing_plan_toggle": ("Баланс и оплаты", "Переключил тарифный план"),
    "billing_subscription_create": ("Баланс и оплаты", "Создал подписку"),
    "billing_subscription_assign": ("Баланс и оплаты", "Назначил подписку"),
    "billing_subscription_cancel": ("Баланс и оплаты", "Отменил подписку"),
    "billing_promocode_redeem": ("Баланс и оплаты", "Активировал промокод"),
    "billing_plans_buy_simulate": ("Баланс и оплаты", "Оформил тестовую покупку тарифа"),
    # Ученики, пользователи, роли, семейные связи
    "student_new": ("Ученики и группы", "Создал карточку ученика"),
    "student_edit": ("Ученики и группы", "Обновил профиль ученика"),
    "student_archive": ("Ученики и группы", "Архивировал ученика"),
    "student_delete": ("Ученики и группы", "Удалил карточку ученика"),
    "student_call_request": ("Ученики и группы", "Отправил запрос на звонок"),
    "student_gradebook_create": ("Ученики и группы", "Добавил запись в дневник ученика"),
    "student_gradebook_update": ("Ученики и группы", "Обновил запись в дневнике ученика"),
    "student_gradebook_delete": ("Ученики и группы", "Удалил запись из дневника ученика"),
    "student_update_xp": ("Ученики и группы", "Изменил XP ученика"),
    "student_update_streak_admin": ("Ученики и группы", "Изменил серию занятий ученика"),
    "student_update_study_time_admin": ("Ученики и группы", "Изменил учебное время ученика"),
    "student_telegram_link_request": ("Уведомления / Telegram", "Запросил привязку Telegram"),
    "student_telegram_unlink": ("Уведомления / Telegram", "Отвязал Telegram от аккаунта"),
    "generate_parent_invite_api": ("Семейные связи", "Создал приглашение для родителя"),
    "generate_student_invite_api": ("Ученики и группы", "Создал приглашение для ученика"),
    "revoke_invite_api": ("Ученики и группы", "Отозвал приглашение"),
    "api_users_create": ("Пользователи и роли", "Создал пользователя"),
    "api_users_update": ("Пользователи и роли", "Обновил пользователя"),
    "api_users_activate": ("Пользователи и роли", "Изменил активность пользователя"),
    "api_users_reset_password": ("Пользователи и роли", "Сбросил пароль пользователю"),
    "api_teacher_access_update": ("Пользователи и роли", "Изменил права доступа преподавателя"),
    "admin_permissions_toggle": ("Пользователи и роли", "Переключил право доступа"),
    "admin_api_enrollment_create": ("Пользователи и роли", "Создал привязку к курсу"),
    "admin_api_enrollment_manage": ("Пользователи и роли", "Изменил привязку к курсу"),
    "admin_enrollment_delete": ("Пользователи и роли", "Удалил привязку к курсу"),
    "api_family_ties_create": ("Семейные связи", "Создал связь родителя и ученика"),
    "api_family_ties_update": ("Семейные связи", "Обновил связь родителя и ученика"),
    "api_family_ties_confirm": ("Семейные связи", "Подтвердил связь родителя и ученика"),
    "api_family_ties_delete": ("Семейные связи", "Удалил связь родителя и ученика"),
    "admin_api_family_tie_create": ("Семейные связи", "Создал связь родителя и ученика"),
    "admin_api_family_tie_manage": ("Семейные связи", "Изменил связь родителя и ученика"),
    "admin_family_tie_confirm": ("Семейные связи", "Подтвердил связь родителя и ученика"),
    "admin_family_tie_delete": ("Семейные связи", "Удалил связь родителя и ученика"),
    "api_parent_link_child": ("Семейные связи", "Привязал ребёнка к аккаунту родителя"),
    "api_parent_unlink_child": ("Семейные связи", "Отвязал ребёнка от аккаунта родителя"),
    # Авторизация и профиль
    "login": ("Профиль и авторизация", "Вошёл в аккаунт"),
    "logout": ("Профиль и авторизация", "Вышел из аккаунта"),
    "register": ("Профиль и авторизация", "Зарегистрировал аккаунт"),
    "register_parent_invite": ("Профиль и авторизация", "Зарегистрировал родителя по приглашению"),
    "register_student_invite": ("Профиль и авторизация", "Зарегистрировал ученика по приглашению"),
    "profile_update": ("Профиль и настройки", "Обновил профиль"),
    "force_password_change": ("Профиль и авторизация", "Сменил пароль"),
    "forgot_password": ("Профиль и авторизация", "Запросил сброс пароля"),
    "reset_password_confirm": ("Профиль и авторизация", "Подтвердил сброс пароля"),
    "miro_oauth_callback": ("Профиль и настройки", "Подключил аккаунт Miro"),
    # Редактор задания (task_workspace)
    "workspace_page": ("Редактор задания", "Открыл(а) задание"),
    "workspace_context_api": ("Редактор задания", "Открыл(а) задание"),
    "workspace_run_api": ("Редактор задания", "Запустил(а) код"),
    "workspace_save_api": ("Редактор задания", "Сохранил(а) решение"),
    "workspace_code_api": ("Редактор задания", "Сохранил(а) решение"),
    "workspace_restore_version_api": ("Редактор задания", "Восстановил(а) версию решения"),
    "workspace_notes_api": ("Редактор задания", "Сохранил(а) заметку"),
    "workspace_bridge_api": ("Редактор задания", "Перенёс(ла) материалы"),
    "canvas_save": ("Редактор задания", "Сохранил(а) доску"),
    # Поддержка и уведомления
    "lesson_test_reminder": ("Уведомления", "Отправил тестовое напоминание об уроке"),
    "admin_create_test_case": ("Поддержка и QA", "Создал тест-кейс"),
    "admin_sandbox_db_sync_run": ("Админка", "Запустил синхронизацию базы песочницы"),
    "admin_sandbox_user_set_password": ("Админка", "Сменил пароль тестовому пользователю"),
    "admin_sandbox_user_toggle_active": ("Админка", "Переключил активность тестового пользователя"),
    "admin_sandbox_user_delete": ("Админка", "Удалил тестового пользователя"),
    "admin_sync_reference_prototypes": ("Админка", "Синхронизировал эталонные прототипы"),
}

_ROUTE_RULES: list[tuple[re.Pattern[str], str | None, str, str]] = [
    (re.compile(r"^/(?:sandbox/)?(?:api/)?schedule/(?:create[-_]lesson|create)$"), "POST", "Расписание и уроки", "Назначил урок в расписании"),
    (re.compile(r"^/(?:schedule/)?(?:api/)?schedule/(?:lesson/)?\d+/reschedule$"), None, "Расписание и уроки", "Перенёс урок в расписании"),
    (re.compile(r"^/schedule/reschedule/\d+$"), None, "Расписание и уроки", "Перенёс урок в расписании"),
    (re.compile(r"^/(?:sandbox/)?(?:api/)?schedule/(?:update[-_]lesson|update)/\d+$"), None, "Расписание и уроки", "Изменил урок в расписании"),
    (re.compile(r"^/schedule/api/lesson/\d+/set-status$"), "POST", "Расписание и уроки", "Изменил статус урока"),
    (re.compile(r"^/schedule/api/lesson/\d+/update$"), "POST", "Расписание и уроки", "Обновил урок в расписании"),
    (re.compile(r"^/(?:schedule/)?(?:api/)?schedule/(?:api/lesson/\d+/delete|delete_lesson/\d+)$"), None, "Расписание и уроки", "Удалил урок из расписания"),
    (re.compile(r"bug[-_]?report|support|ticket|feedback", re.I), None, "Поддержка и обращения", "Обновил обращение в поддержку"),
    (re.compile(r"^/task-workspace/api/run$"), None, "Редактор задания", "Запустил(а) код"),
    (re.compile(r"^/task-workspace/api/(?:code|save)$"), None, "Редактор задания", "Сохранил(а) решение"),
    (re.compile(r"^/task-workspace/api/board$"), None, "Редактор задания", "Сохранил(а) доску"),
    (re.compile(r"^/task-workspace/api/state$"), None, "Редактор задания", "Синхронизировал(а) задание"),
    (re.compile(r"^/task-workspace/api/notes$"), None, "Редактор задания", "Сохранил(а) заметку"),
    (re.compile(r"^/task-workspace/api/versions/\d+/restore$"), None, "Редактор задания", "Восстановил(а) версию решения"),
    (re.compile(r"^/task-workspace/api/bridge$"), None, "Редактор задания", "Перенёс(ла) материалы"),
    (re.compile(r"^/task-workspace/(?:api/context)?$"), None, "Редактор задания", "Открыл(а) задание"),
    (re.compile(r"^/workspace/api/canvas/save$"), None, "Редактор задания", "Сохранил(а) доску"),
    (re.compile(r"run[-_]code|python[-_]sandbox|code[-_]judge", re.I), None, "Песочница задач", "Запустил код в песочнице"),
    (re.compile(r"^/(?:api/)?telegram/"), None, "Уведомления / Telegram", "Операция с привязкой Telegram"),
    (re.compile(r"^/(?:api/)?(?:notifications|reminders)/"), None, "Уведомления", "Изменил уведомление или напоминание"),
    (re.compile(r"^/(?:admin/)"), None, "Админка", "Административное действие"),
    (re.compile(r"^/(?:billing|api/billing|promo)/"), None, "Баланс и оплаты", "Операция с тарифом или оплатой"),
    (re.compile(r"^/(?:students|groups)/"), None, "Ученики и группы", "Изменил данные ученика или группы"),
    (re.compile(r"^/(?:theory|library|courses)/"), None, "Теория и курсы", "Изменил учебные материалы"),
]

_FALLBACK_SECTION_MAP = (
    ("/schedule", "Расписание и уроки"),
    ("/lesson", "Уроки"),
    ("/assignment", "Домашние задания"),
    ("/submission", "Домашние задания"),
    ("/task-workspace", "Редактор задания"),
    ("/student", "Ученики и группы"),
    ("/group", "Ученики и группы"),
    ("/admin", "Админка"),
    ("/auth", "Профиль и авторизация"),
    ("/billing", "Баланс и оплаты"),
    ("/telegram", "Уведомления / Telegram"),
    ("/notification", "Уведомления"),
    ("/reminder", "Уведомления"),
    ("/support", "Поддержка и обращения"),
    ("/bug", "Поддержка и обращения"),
    ("/feedback", "Поддержка и обращения"),
    ("/theory", "Теория и курсы"),
    ("/library", "Теория и курсы"),
    ("/sandbox", "Песочница"),
    ("/api/", "API платформы"),
)

_METHOD_VERB = {
    "POST": "Выполнил действие",
    "PUT": "Обновил данные",
    "PATCH": "Изменил данные",
    "DELETE": "Удалил запись",
    "GET": "Открыл страницу",
}

_CELERY_TASK_TITLES = {
    "app.tasks.telegram_dispatch.telegram_delivery_dispatch_task": "Рассылка очереди Telegram",
    "app.tasks.telegram_dispatch.telegram_delivery_recovery_task": "Восстановление очереди Telegram",
    "app.tasks.telegram_dispatch.telegram_notify_user_task": "Уведомление пользователю в Telegram",
    "app.tasks.telegram_lesson_reminders.telegram_lesson_reminders_task": "Напоминания об уроках (Telegram)",
    "app.tasks.telegram_deadlines.telegram_deadline_reminders_task": "Напоминания о дедлайнах (Telegram)",
    "app.tasks.telegram_daily_digest.telegram_daily_digest_task": "Ежедневная сводка (Telegram)",
    "app.tasks.timespace_reminders.process_reminders_task": "Напоминания TimeSpace",
    "app.tasks.code_check": "Проверка кода задачи",
    "app.tasks.submissions": "Обработка сдачи ДЗ",
    "app.video_learning.tasks": "Обработка видеоурока",
}


# ---------------------------------------------------------------------------
# Human formatting helpers
# ---------------------------------------------------------------------------

def _resolve_actor_tz() -> str:
    """Resolve current actor's IANA timezone from UserProfile/User, defaulting to Asia/Tomsk."""
    try:
        from flask_login import current_user

        if current_user is not None and getattr(current_user, "is_authenticated", False):
            # 1. Explicit manual timezone on User
            tz_mode = str(getattr(current_user, "timezone_mode", "") or "").strip().lower()
            tz_iana = str(getattr(current_user, "timezone_iana", "") or "").strip()
            if tz_mode == "manual" and tz_iana:
                ZoneInfo(tz_iana)
                return tz_iana
            # 2. UserProfile.timezone
            prof = getattr(current_user, "profile", None)
            prof_tz = str(getattr(prof, "timezone", "") or "").strip() if prof is not None else ""
            if prof_tz:
                ZoneInfo(prof_tz)
                return prof_tz
            if tz_iana:
                ZoneInfo(tz_iana)
                return tz_iana
    except Exception:
        pass
    return _DEFAULT_VIEWER_TZ


def _fmt_dt_ru(value: Any, tz_name: str | None = None) -> str:
    if value is None or value == "":
        return ""
    try:
        target_tz = tz_name or _resolve_actor_tz()
        local_dt: datetime | None = None
        try:
            from app.utils.timezone import to_viewer_tz

            local_dt = to_viewer_tz(value, target_tz, assume_utc_if_naive=True)
        except Exception:
            local_dt = None

        if local_dt is None:
            dt: datetime | None = None
            if isinstance(value, datetime):
                dt = value
            elif isinstance(value, str):
                s = value.strip()
                if not s:
                    return ""
                if s.endswith("Z"):
                    s = s[:-1] + "+00:00"
                try:
                    dt = datetime.fromisoformat(s)
                except ValueError:
                    return sanitize_text(s, max_len=24)
            if dt is None:
                return sanitize_text(value, max_len=24)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            try:
                local_dt = dt.astimezone(ZoneInfo(target_tz))
            except Exception:
                local_dt = dt.astimezone(ZoneInfo(_DEFAULT_VIEWER_TZ))

        month = _MONTHS_SHORT_RU.get(local_dt.month, str(local_dt.month))
        return f"{local_dt.day} {month}, {local_dt.strftime('%H:%M')}"
    except Exception:
        return sanitize_text(value, max_len=24)


def _tr_lesson_status(raw: Any) -> str:
    if raw is None or raw == "":
        return ""
    key = str(raw).strip().lower()
    return _LESSON_STATUS_RU.get(key, sanitize_text(raw, max_len=32))


def _tr_sub_status(raw: Any) -> str:
    if raw is None or raw == "":
        return ""
    key = str(raw).strip().lower()
    return _SUBMISSION_STATUS_RU.get(key, sanitize_text(raw, max_len=32))


def _tr_role(raw: Any) -> str:
    if raw is None or raw == "":
        return ""
    key = str(raw).strip().lower()
    return _ROLE_RU.get(key, sanitize_text(raw, max_len=32))


def _tr_bug_status(raw: Any) -> str:
    if raw is None or raw == "":
        return ""
    key = str(raw).strip().lower()
    return _BUG_STATUS_RU.get(key, sanitize_text(raw, max_len=32))


def _format_user_label(user: Any, profile: Any = None) -> str:
    """Format User as 'Имя Фамилия (@логин, #ID)' or '@логин (#ID)'."""
    if user is None:
        return ""
    try:
        uid = getattr(user, "id", None)
        username = str(getattr(user, "username", "") or "").strip()
        first = ""
        last = ""
        if profile is None:
            try:
                profile = getattr(user, "profile", None)
            except Exception:
                profile = None
        if profile is not None:
            first = str(getattr(profile, "first_name", "") or "").strip()
            last = str(getattr(profile, "last_name", "") or "").strip()
        full_name = f"{first} {last}".strip()
        meta_parts: list[str] = []
        if username:
            meta_parts.append(f"@{username}")
        if uid is not None:
            meta_parts.append(f"#{uid}")
        if full_name and meta_parts:
            return f"{full_name} ({', '.join(meta_parts)})"
        if full_name:
            return full_name
        if username and uid is not None:
            return f"@{username} (#{uid})"
        if username:
            return f"@{username}"
        return f"#{uid}" if uid is not None else "Пользователь"
    except Exception:
        return ""


def _format_student_label(student: Any, linked_user: Any = None) -> str:
    """Format Student as 'Имя Фамилия (@логин, #student_id)'."""
    if student is None:
        return ""
    try:
        sid = getattr(student, "student_id", None)
        name = str(getattr(student, "name", "") or "").strip()
        username = ""
        if linked_user is not None:
            username = str(getattr(linked_user, "username", "") or "").strip()
        if not username:
            tg_u = str(getattr(student, "telegram_username", "") or "").strip().lstrip("@")
            if tg_u:
                username = tg_u
        meta_parts: list[str] = []
        if username:
            meta_parts.append(f"@{username}")
        if sid is not None:
            meta_parts.append(f"#{sid}")
        if name and meta_parts:
            return f"{name} ({', '.join(meta_parts)})"
        return name or (f"Ученик #{sid}" if sid is not None else "Ученик")
    except Exception:
        return ""


def _safe_int(val: Any) -> int | None:
    if val is None or val == "" or isinstance(val, bool):
        return None
    try:
        return int(str(val).strip())
    except (TypeError, ValueError):
        return None


def _get_request_payload() -> dict[str, Any]:
    """Read safe JSON/form request data without breaking request parsing."""
    cached = getattr(g, "_oristera_req_payload", None)
    if cached is not None:
        return cached
    data: dict[str, Any] = {}
    try:
        if getattr(request, "is_json", False) and (request.content_length or 0) <= 65536:
            parsed = request.get_json(silent=True)
            if isinstance(parsed, dict):
                data = parsed
        elif request.form:
            data = request.form.to_dict(flat=True)
    except Exception:
        data = {}
    g._oristera_req_payload = data
    return data


def _pick_reason(payload: dict[str, Any]) -> str:
    for key in ("reason", "cancel_reason", "reschedule_reason", "comment", "note"):
        val = payload.get(key)
        if val not in (None, "", []):
            return sanitize_text(val, max_len=120).strip()
    return ""


def _pick_date_from_payload(payload: dict[str, Any]) -> str:
    for k in ("new_date", "new_datetime", "lesson_date", "start_time_utc", "starts_at", "date"):
        raw = payload.get(k)
        if raw not in (None, "", []):
            # Combine separate date + time fields when present
            if k in {"date", "new_date"} and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(raw).strip()):
                tval = payload.get("new_time") or payload.get("time") or payload.get("lesson_time") or ""
                if tval:
                    return _fmt_dt_ru(f"{str(raw).strip()} {str(tval).strip()}")
            return _fmt_dt_ru(raw)
    return ""


# ---------------------------------------------------------------------------
# Lightweight read-only entity snapshots (strictly inside try/except!)
# ---------------------------------------------------------------------------

def _get_db_and_models():
    from core.db_models import (
        Assignment,
        BugReport,
        Lesson,
        PlatformBugReport,
        Student,
        Submission,
        User,
        UserProfile,
        db,
    )
    return db, User, UserProfile, Student, Lesson, Assignment, Submission, PlatformBugReport, BugReport


def _snapshot_user(db, User, UserProfile, uid: int) -> dict[str, Any] | None:
    try:
        u = db.session.get(User, uid)
        if not u:
            return None
        prof = None
        try:
            prof = UserProfile.query.filter_by(user_id=uid).first()
        except Exception:
            prof = None
        return {
            "id": uid,
            "label": _format_user_label(u, prof),
            "role": str(getattr(u, "role", "") or ""),
            "is_active": bool(getattr(u, "is_active", True)),
            "first_name": str(getattr(prof, "first_name", "") or "") if prof else "",
            "last_name": str(getattr(prof, "last_name", "") or "") if prof else "",
        }
    except Exception:
        return None


def _snapshot_student(db, User, Student, sid: int) -> dict[str, Any] | None:
    try:
        st = db.session.get(Student, sid)
        if not st:
            return None
        linked_user = None
        uid = getattr(st, "user_id", None)
        if uid:
            try:
                linked_user = db.session.get(User, int(uid))
            except Exception:
                linked_user = None
        return {
            "student_id": sid,
            "user_id": uid,
            "label": _format_student_label(st, linked_user),
            "name": str(getattr(st, "name", "") or ""),
            "lessons_balance": getattr(st, "lessons_balance", None),
            "target_score": getattr(st, "target_score", None),
            "diagnostic_level": str(getattr(st, "diagnostic_level", "") or ""),
            "category": str(getattr(st, "category", "") or ""),
        }
    except Exception:
        return None


def _snapshot_lesson(db, User, UserProfile, Student, Lesson, lid: int) -> dict[str, Any] | None:
    try:
        ls = db.session.get(Lesson, lid)
        if not ls:
            return None
        st_snap = _snapshot_student(db, User, Student, int(ls.student_id)) if getattr(ls, "student_id", None) else None
        t_snap = _snapshot_user(db, User, UserProfile, int(ls.teacher_id)) if getattr(ls, "teacher_id", None) else None
        return {
            "lesson_id": lid,
            "student_id": getattr(ls, "student_id", None),
            "student_label": st_snap["label"] if st_snap else (f"Ученик #{ls.student_id}" if getattr(ls, "student_id", None) else ""),
            "teacher_id": getattr(ls, "teacher_id", None),
            "teacher_label": t_snap["label"] if t_snap else "",
            "lesson_date_raw": ls.lesson_date.isoformat() if isinstance(getattr(ls, "lesson_date", None), datetime) else str(getattr(ls, "lesson_date", "") or ""),
            "lesson_date": _fmt_dt_ru(getattr(ls, "lesson_date", None)),
            "duration": getattr(ls, "duration", None),
            "status": str(getattr(ls, "status", "") or ""),
            "subject": str(getattr(ls, "subject", "") or ""),
            "topic": str(getattr(ls, "topic", "") or "")[:120],
            "lesson_type": str(getattr(ls, "lesson_type", "") or ""),
        }
    except Exception:
        return None


def _snapshot_assignment(db, Assignment, aid: int) -> dict[str, Any] | None:
    try:
        a = db.session.get(Assignment, aid)
        if not a:
            return None
        return {
            "assignment_id": aid,
            "title": str(getattr(a, "title", "") or "")[:140],
            "type": _ASSIGNMENT_TYPE_RU.get(str(getattr(a, "assignment_type", "") or "").lower(), str(getattr(a, "assignment_type", "") or "")),
            "deadline": _fmt_dt_ru(getattr(a, "deadline", None)),
            "lesson_id": getattr(a, "lesson_id", None),
        }
    except Exception:
        return None


def _snapshot_submission(db, User, Student, Assignment, Submission, sub_id: int) -> dict[str, Any] | None:
    try:
        s = db.session.get(Submission, sub_id)
        if not s:
            return None
        st_snap = _snapshot_student(db, User, Student, int(s.student_id)) if getattr(s, "student_id", None) else None
        a_snap = _snapshot_assignment(db, Assignment, int(s.assignment_id)) if getattr(s, "assignment_id", None) else None
        return {
            "submission_id": sub_id,
            "assignment_id": getattr(s, "assignment_id", None),
            "assignment_title": a_snap["title"] if a_snap else "",
            "assignment_type": a_snap["type"] if a_snap else "",
            "deadline": a_snap["deadline"] if a_snap else "",
            "student_id": getattr(s, "student_id", None),
            "student_label": st_snap["label"] if st_snap else "",
            "status": str(getattr(s, "status", "") or ""),
            "total_score": getattr(s, "total_score", None),
            "max_score": getattr(s, "max_score", None),
            "percentage": getattr(s, "percentage", None),
            "teacher_feedback": str(getattr(s, "teacher_feedback", "") or "")[:120],
        }
    except Exception:
        return None


def _snapshot_ticket(db, PlatformBugReport, BugReport, tid: int, path: str) -> dict[str, Any] | None:
    try:
        row = None
        if "qa" in path.lower() or "tester" in path.lower():
            row = db.session.get(BugReport, tid)
        if row is None:
            row = db.session.get(PlatformBugReport, tid)
        if row is None:
            row = db.session.get(BugReport, tid)
        if row is None:
            return None
        title = str(getattr(row, "title", "") or getattr(row, "description", "") or "")[:100]
        return {
            "id": tid,
            "title": title,
            "category": str(getattr(row, "category", "") or getattr(row, "severity", "") or ""),
            "status": str(getattr(row, "status", "") or ""),
        }
    except Exception:
        return None


def _extract_entity_ids(path: str, payload: dict[str, Any]) -> dict[str, int]:
    ids: dict[str, int] = {}
    va = request.view_args or {}
    for key in ("lesson_id", "student_id", "assignment_id", "submission_id", "user_id", "ticket_id", "bug_id", "report_id"):
        iv = _safe_int(va.get(key))
        if iv is None:
            iv = _safe_int(payload.get(key))
        if iv is not None and iv > 0:
            ids[key] = iv
    # Some endpoints pass <id> generically
    generic_id = _safe_int(va.get("id"))
    if generic_id is not None and generic_id > 0:
        pl = path.lower()
        if "lesson" in pl or "schedule" in pl:
            ids.setdefault("lesson_id", generic_id)
        elif "submission" in pl:
            ids.setdefault("submission_id", generic_id)
        elif "assignment" in pl:
            ids.setdefault("assignment_id", generic_id)
        elif "student" in pl:
            ids.setdefault("student_id", generic_id)
        elif "user" in pl:
            ids.setdefault("user_id", generic_id)
        elif "bug" in pl or "ticket" in pl or "support" in pl:
            ids.setdefault("ticket_id", generic_id)
    return ids


def _capture_snapshot(ids: dict[str, int], path: str) -> dict[str, Any]:
    """Read-only snapshot of targeted entities (never raises, never writes)."""
    snap: dict[str, Any] = {}
    if not ids:
        return snap
    try:
        db, User, UserProfile, Student, Lesson, Assignment, Submission, PlatformBugReport, BugReport = _get_db_and_models()
        if "lesson_id" in ids:
            s = _snapshot_lesson(db, User, UserProfile, Student, Lesson, ids["lesson_id"])
            if s:
                snap["lesson"] = s
        if "student_id" in ids:
            s = _snapshot_student(db, User, Student, ids["student_id"])
            if s:
                snap["student"] = s
        if "assignment_id" in ids:
            s = _snapshot_assignment(db, Assignment, ids["assignment_id"])
            if s:
                snap["assignment"] = s
        if "submission_id" in ids:
            s = _snapshot_submission(db, User, Student, Assignment, Submission, ids["submission_id"])
            if s:
                snap["submission"] = s
        if "user_id" in ids:
            s = _snapshot_user(db, User, UserProfile, ids["user_id"])
            if s:
                snap["user"] = s
        tid = ids.get("ticket_id") or ids.get("bug_id") or ids.get("report_id")
        if tid:
            s = _snapshot_ticket(db, PlatformBugReport, BugReport, tid, path)
            if s:
                snap["ticket"] = s
    except Exception:
        pass
    return snap


# ---------------------------------------------------------------------------
# Actor resolution
# ---------------------------------------------------------------------------

def _resolve_actor() -> tuple[str, str, str]:
    """Safely extract (actor_role, actor_id, formatted_actor_name) from current Flask context."""
    try:
        from flask_login import current_user

        if current_user is None or not getattr(current_user, "is_authenticated", False):
            return ("guest", "", "Гость")
        uid = str(getattr(current_user, "id", "") or "")
        raw_role = getattr(current_user, "role", None)
        norm_role = normalize_actor_role(raw_role)
        if norm_role == "guest":
            for check, mapped in (
                ("is_creator", "creator"),
                ("is_chief_admin", "admin"),
                ("is_admin", "admin"),
                ("is_tutor", "tutor"),
                ("is_parent", "parent"),
                ("is_student", "student"),
            ):
                fn = getattr(current_user, check, None)
                if callable(fn):
                    try:
                        if fn():
                            norm_role = mapped
                            break
                    except Exception:
                        pass
        label = _format_user_label(current_user)
        return (norm_role, uid, label or f"#{uid}" or "Пользователь")
    except (DetachedInstanceError, RuntimeError, Exception):
        return ("guest", "", "Гость")


# ---------------------------------------------------------------------------
# Human action & target builder (Before -> After diffs)
# ---------------------------------------------------------------------------

def _resolve_section_and_action(method: str, path: str, endpoint: str | None) -> tuple[str, str]:
    ep_short = (endpoint or "").split(".")[-1] if endpoint else ""
    if ep_short in _ENDPOINT_LABELS:
        return _ENDPOINT_LABELS[ep_short]
    for pat, method_hint, section, action in _ROUTE_RULES:
        if method_hint and method_hint != method:
            continue
        if pat.search(path):
            return (section, action)
    pl = path.lower()
    section = "Платформа"
    for prefix, sec in _FALLBACK_SECTION_MAP:
        if pl.startswith(prefix):
            section = sec
            break
    verb = _METHOD_VERB.get(method, method)
    return (section, verb)


def _summarize_safe_payload(payload: dict[str, Any], *, max_items: int = 4) -> str:
    """Short human summary of safe changed fields (never passwords/tokens/CSRF)."""
    parts: list[str] = []
    for k, v in payload.items():
        kl = str(k).lower()
        if kl in _NOISE_PAYLOAD_FIELDS:
            continue
        if any(s in kl for s in _SENSITIVE_FIELDS):
            continue
        if v in (None, "", [], {}):
            continue
        if isinstance(v, (dict, list)):
            continue
        label = _FIELD_LABELS_RU.get(kl, k)
        if kl == "status":
            sval = _tr_lesson_status(v)
        elif kl == "role":
            sval = _tr_role(v)
        elif kl in {"lesson_date", "new_date", "new_datetime", "deadline"}:
            sval = _fmt_dt_ru(v)
        else:
            sval = sanitize_text(v, max_len=48)
        parts.append(f"{label}: {sval}")
        if len(parts) >= max_items:
            break
    return " · ".join(parts)


def _build_rich_target(
    *,
    method: str,
    path: str,
    endpoint: str | None,
    actor_id: str,
    payload: dict[str, Any],
    before: dict[str, Any],
    after: dict[str, Any],
    resp_json: dict[str, Any] | None,
) -> tuple[str, dict[str, Any]]:
    """Build crisp owner-readable target summary + structured diff dict."""
    ep_short = (endpoint or "").split(".")[-1] if endpoint else ""
    parts: list[str] = []
    diff: dict[str, Any] = {}
    reason = _pick_reason(payload)

    # 0. Task Workspace / Embedded Editor & Canvas (never leaks UUID client_id or raw context_type)
    pl_low = path.lower()
    if pl_low.startswith("/task-workspace") or pl_low.startswith("/workspace/api/canvas/save"):
        tw_target = _build_task_workspace_target(payload=payload, args=request.args, actor_id=actor_id)
        if tw_target:
            return (tw_target[:_MAX_TARGET_LEN], diff)

    # 1. Lessons / Schedule
    b_ls = before.get("lesson")
    a_ls = after.get("lesson")
    if b_ls or a_ls or "schedule" in path.lower() or path.lower().startswith("/lesson/"):
        ls = a_ls or b_ls
        st_label = (
            (ls or {}).get("student_label")
            or (after.get("student") or before.get("student") or {}).get("label")
            or ""
        )
        if st_label:
            parts.append(f"Ученик: {st_label}")

        is_delete = method == "DELETE" or "delete" in ep_short or "/delete" in path.lower()
        is_reschedule = "reschedule" in ep_short or "reschedule" in path.lower()
        is_create = "create" in ep_short or ep_short == "lesson_new" or "/create" in path.lower()

        if is_delete and b_ls:
            if b_ls.get("lesson_date"):
                parts.append(f"Был назначен на {b_ls['lesson_date']}")
            if b_ls.get("status"):
                parts.append(f"Статус: {_tr_lesson_status(b_ls['status'])}")
            diff["deleted_lesson"] = b_ls
        elif is_reschedule and b_ls:
            old_dt = b_ls.get("lesson_date") or ""
            new_dt = (a_ls or {}).get("lesson_date") or _pick_date_from_payload(payload)
            if old_dt and new_dt and old_dt != new_dt:
                parts.append(f"Было: {old_dt} → Стало: {new_dt}")
                diff["lesson_date"] = {"before": old_dt, "after": new_dt}
            elif old_dt or new_dt:
                parts.append(f"Время: {new_dt or old_dt}")
        elif is_create:
            dt_str = (a_ls or {}).get("lesson_date") or _pick_date_from_payload(payload)
            dur = (a_ls or {}).get("duration") or payload.get("duration")
            if dt_str:
                parts.append(f"{dt_str} ({dur} мин)" if dur else dt_str)
            subj = (a_ls or {}).get("subject") or payload.get("subject")
            topic = (a_ls or {}).get("topic") or payload.get("topic")
            if subj and topic:
                parts.append(f"{sanitize_text(subj, max_len=40)}: {sanitize_text(topic, max_len=60)}")
            elif subj:
                parts.append(f"Предмет: {sanitize_text(subj, max_len=40)}")
            elif topic:
                parts.append(f"Тема: {sanitize_text(topic, max_len=60)}")
            t_label = (a_ls or {}).get("teacher_label") or ""
            t_id = str((a_ls or {}).get("teacher_id") or "")
            if t_label and t_id and t_id != actor_id:
                parts.append(f"Преп.: {t_label}")
        elif b_ls and a_ls:
            if b_ls.get("lesson_date") and b_ls.get("lesson_date") != a_ls.get("lesson_date"):
                parts.append(f"Время: {b_ls['lesson_date']} → {a_ls['lesson_date']}")
                diff["lesson_date"] = {"before": b_ls["lesson_date"], "after": a_ls["lesson_date"]}
            elif a_ls.get("lesson_date"):
                parts.append(a_ls["lesson_date"])
            if b_ls.get("status") != a_ls.get("status"):
                bs = _tr_lesson_status(b_ls.get("status"))
                as_ = _tr_lesson_status(a_ls.get("status"))
                parts.append(f"Статус: {bs} → {as_}")
                diff["status"] = {"before": b_ls.get("status"), "after": a_ls.get("status")}
            if b_ls.get("duration") != a_ls.get("duration") and a_ls.get("duration"):
                parts.append(f"Длит.: {b_ls.get('duration')} → {a_ls['duration']} мин")
                diff["duration"] = {"before": b_ls.get("duration"), "after": a_ls["duration"]}
            if b_ls.get("topic") != a_ls.get("topic") and a_ls.get("topic"):
                parts.append(f"Тема: {sanitize_text(a_ls['topic'], max_len=60)}")
                diff["topic"] = {"before": b_ls.get("topic"), "after": a_ls["topic"]}
        elif b_ls:
            if b_ls.get("lesson_date"):
                parts.append(b_ls["lesson_date"])
            new_st = payload.get("status")
            if new_st and str(new_st).lower() != str(b_ls.get("status", "")).lower():
                parts.append(f"Статус: {_tr_lesson_status(b_ls.get('status'))} → {_tr_lesson_status(new_st)}")

        if reason:
            parts.append(f"Причина: {reason}")
        if parts:
            return (" · ".join(parts)[:_MAX_TARGET_LEN], diff)

    # 2. Submissions & Assignments
    b_sub = before.get("submission")
    a_sub = after.get("submission")
    b_asg = before.get("assignment")
    a_asg = after.get("assignment")
    if b_sub or a_sub or b_asg or a_asg:
        sub = a_sub or b_sub
        asg = a_asg or b_asg
        if sub and sub.get("student_label"):
            parts.append(f"Ученик: {sub['student_label']}")
        title = (sub or {}).get("assignment_title") or (asg or {}).get("title") or payload.get("title") or ""
        atype = (sub or {}).get("assignment_type") or (asg or {}).get("type") or "ДЗ"
        aid = (sub or {}).get("assignment_id") or (asg or {}).get("assignment_id")
        if title:
            parts.append(f"{atype}: {sanitize_text(title, max_len=70)}" + (f" (#{aid})" if aid else ""))
        dl = (sub or {}).get("deadline") or (asg or {}).get("deadline")
        if dl:
            parts.append(f"Дедлайн: {dl}")
        if b_sub and a_sub:
            if b_sub.get("status") != a_sub.get("status"):
                parts.append(f"Статус: {_tr_sub_status(b_sub.get('status'))} → {_tr_sub_status(a_sub.get('status'))}")
                diff["status"] = {"before": b_sub.get("status"), "after": a_sub.get("status")}
            if b_sub.get("total_score") != a_sub.get("total_score") and a_sub.get("total_score") is not None:
                ms = a_sub.get("max_score")
                bs = b_sub.get("total_score")
                as_ = a_sub.get("total_score")
                parts.append(f"Балл: {bs if bs is not None else '—'} → {as_}" + (f"/{ms}" if ms else ""))
                diff["total_score"] = {"before": bs, "after": as_}
        fb = sanitize_text(payload.get("teacher_feedback") or payload.get("feedback") or payload.get("comment") or "", max_len=80)
        if fb:
            parts.append(f"Комментарий: {fb}")
        if parts:
            return (" · ".join(parts)[:_MAX_TARGET_LEN], diff)

    # 3. Balance / Lessons remaining
    b_st = before.get("student")
    a_st = after.get("student")
    if (b_st or a_st) and (
        "balance" in ep_short or "lessons_remaining" in ep_short or "lessons-remaining" in path.lower() or "delta" in payload
    ):
        st = a_st or b_st
        if st and st.get("label"):
            parts.append(f"Ученик: {st['label']}")
        b_bal = (b_st or {}).get("lessons_balance")
        a_bal = (a_st or {}).get("lessons_balance")
        if b_bal is not None and a_bal is not None and b_bal != a_bal:
            delta_v = a_bal - b_bal
            sign = f"+{delta_v}" if delta_v > 0 else str(delta_v)
            parts.append(f"Баланс уроков: {b_bal} → {a_bal} ({sign})")
            diff["lessons_balance"] = {"before": b_bal, "after": a_bal, "delta": delta_v}
        elif payload.get("delta") not in (None, ""):
            parts.append(f"Изменение уроков: {sanitize_text(payload.get('delta'), max_len=16)}")
        elif payload.get("set_to") not in (None, ""):
            parts.append(f"Новый баланс уроков: {sanitize_text(payload.get('set_to'), max_len=16)}")
        if reason:
            parts.append(f"Причина: {reason}")
        if parts:
            return (" · ".join(parts)[:_MAX_TARGET_LEN], diff)

    # 4. Users / Roles / Profile
    b_u = before.get("user")
    a_u = after.get("user")
    if b_u or a_u:
        u = a_u or b_u
        if u and u.get("label"):
            parts.append(u["label"])
        if b_u and a_u:
            if b_u.get("role") != a_u.get("role"):
                parts.append(f"Роль: {_tr_role(b_u.get('role'))} → {_tr_role(a_u.get('role'))}")
                diff["role"] = {"before": b_u.get("role"), "after": a_u.get("role")}
            if b_u.get("is_active") != a_u.get("is_active"):
                b_txt = "Активен" if b_u.get("is_active") else "Отключён"
                a_txt = "Активен" if a_u.get("is_active") else "Отключён"
                parts.append(f"Доступ: {b_txt} → {a_txt}")
                diff["is_active"] = {"before": b_u.get("is_active"), "after": a_u.get("is_active")}
            if (b_u.get("first_name"), b_u.get("last_name")) != (a_u.get("first_name"), a_u.get("last_name")):
                parts.append("Обновлено ФИО")
                diff["fio"] = {
                    "before": f"{b_u.get('first_name', '')} {b_u.get('last_name', '')}".strip(),
                    "after": f"{a_u.get('first_name', '')} {a_u.get('last_name', '')}".strip(),
                }
        if parts:
            return (" · ".join(parts)[:_MAX_TARGET_LEN], diff)

    # 5. Student profile updates
    if b_st or a_st:
        st = a_st or b_st
        if st and st.get("label"):
            parts.append(f"Ученик: {st['label']}")
        if b_st and a_st:
            changed_fields: list[str] = []
            for k, label in (
                ("name", "Имя"),
                ("lessons_balance", "Баланс"),
                ("target_score", "Цель"),
                ("diagnostic_level", "Уровень"),
                ("category", "Категория"),
            ):
                if b_st.get(k) != a_st.get(k):
                    changed_fields.append(f"{label}: {b_st.get(k) or '—'} → {a_st.get(k) or '—'}")
                    diff[k] = {"before": b_st.get(k), "after": a_st.get(k)}
            if changed_fields:
                parts.extend(changed_fields[:3])
        if parts:
            return (" · ".join(parts)[:_MAX_TARGET_LEN], diff)

    # 6. Support / Bug Reports
    b_t = before.get("ticket")
    a_t = after.get("ticket")
    if b_t or a_t:
        t = a_t or b_t
        if t:
            parts.append(f"Обращение #{t['id']}")
            if t.get("title"):
                parts.append(sanitize_text(t["title"], max_len=70))
            elif t.get("category"):
                parts.append(f"Категория: {sanitize_text(t['category'], max_len=40)}")
        if b_t and a_t and b_t.get("status") != a_t.get("status"):
            parts.append(f"Статус: {_tr_bug_status(b_t.get('status'))} → {_tr_bug_status(a_t.get('status'))}")
            diff["status"] = {"before": b_t.get("status"), "after": a_t.get("status")}
        if parts:
            return (" · ".join(parts)[:_MAX_TARGET_LEN], diff)

    # 7. Auth login attempt (never log password!)
    if path.endswith("/login") and method == "POST":
        login_val = payload.get("username") or payload.get("login") or payload.get("email") or ""
        if login_val:
            return (f"Логин: {sanitize_text(login_val, max_len=80)}", diff)

    # 8. Safe fallback summary of non-sensitive fields from request payload
    summary = _summarize_safe_payload(payload)
    if summary:
        return (summary[:_MAX_TARGET_LEN], diff)
    return ("", diff)


def _is_bot_probe_404(path: str, status_code: int) -> bool:
    if status_code != 404:
        return False
    pl = (path or "").lower()
    if any(pl.startswith(p) for p in _BOT_PROBE_PREFIXES):
        return True
    if pl.endswith((".map", ".php", ".env", ".ico")):
        return True
    return False


def _detect_hidden_json_error(response) -> tuple[str, str, dict[str, Any] | None] | None:
    """Inspect non-streaming JSON responses for hidden errors at HTTP 200 without mutating body."""
    try:
        if getattr(response, "direct_passthrough", False) or getattr(response, "is_streamed", False):
            return None
        ctype = str(getattr(response, "content_type", "") or "").lower()
        if "json" not in ctype:
            return None
        cl = response.content_length
        if cl is not None and cl > _MAX_INSPECT_JSON_BYTES:
            return None
        raw = response.get_data(as_text=True)
        if not raw or len(raw) > _MAX_INSPECT_JSON_BYTES:
            return None
        data = json.loads(raw)
        if not isinstance(data, dict):
            return None
        if data.get("ok") is False or data.get("success") is False:
            err = data.get("error") or data.get("message") or data.get("errors") or "ok=false"
            code = str(data.get("error_code") or data.get("code") or "HIDDEN_JSON_ERROR")[:80]
            return (sanitize_text(err, max_len=400), code, data)
        if data.get("error"):
            code = str(data.get("error_code") or data.get("code") or "HIDDEN_JSON_ERROR")[:80]
            return (sanitize_text(data.get("error"), max_len=400), code, data)
        errs = data.get("errors")
        if errs and isinstance(errs, (list, dict)) and len(errs) > 0:
            return (sanitize_text(errs, max_len=400), "HIDDEN_JSON_ERRORS", data)
        return None
    except Exception:
        return None


def _peek_flash_errors() -> tuple[str, str] | None:
    """Read-only peek at Flask flash queue for error/danger/warning messages."""
    try:
        flashes = session.get("_flashes")
        if not isinstance(flashes, list) or not flashes:
            return None
        found_level = ""
        messages: list[str] = []
        for item in flashes:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                continue
            cat = str(item[0] or "").lower()
            if cat in {"error", "danger"}:
                found_level = "error"
                messages.append(sanitize_text(item[1], max_len=200))
            elif cat == "warning":
                if found_level != "error":
                    found_level = "warning"
                messages.append(sanitize_text(item[1], max_len=200))
        if not messages:
            return None
        return (found_level, "; ".join(messages)[:450])
    except Exception:
        return None


def _build_task_workspace_target(
    *,
    payload: dict[str, Any],
    args: Any,
    actor_id: str,
) -> str:
    """Build owner-readable target for /task-workspace/* (homework name, task number)."""
    try:
        src = payload if payload else {}
        get_val = lambda k: src.get(k) if src.get(k) not in (None, "") else (args.get(k) if args else None)
        ctx_type = str(get_val("context_type") or "").strip().lower()
        ctx_id = _safe_int(get_val("context_id"))
        at_id = _safe_int(get_val("assignment_task_id"))
        task_id = _safe_int(get_val("task_id"))

        if ctx_type.startswith("submission_task_") and not at_id:
            at_id = _safe_int(ctx_type.split("submission_task_", 1)[1])
            ctx_type = "submission_task"

        parts: list[str] = []
        hw_title = ""
        task_pos: int | None = None
        task_num: str = ""
        resolved_task_id = task_id

        db, User, UserProfile, Student, Lesson, Assignment, Submission, _, _ = _get_db_and_models()
        from core.db_models import AssignmentTask, LessonTask, Tasks

        if ctx_type == "submission_task" and ctx_id:
            sub = db.session.get(Submission, ctx_id)
            if sub:
                asg = db.session.get(Assignment, int(sub.assignment_id)) if getattr(sub, "assignment_id", None) else None
                if asg:
                    raw_atype = str(getattr(asg, "assignment_type", "") or "").lower()
                    atype = _ASSIGNMENT_TYPE_RU.get(raw_atype, "ДЗ")
                    hw_title = f"{atype}: {sanitize_text(getattr(asg, 'title', '') or f'Работа #{asg.assignment_id}', max_len=70)}"
                if at_id:
                    at = db.session.get(AssignmentTask, at_id)
                    if at:
                        if getattr(at, "order_index", None) is not None:
                            task_pos = int(at.order_index) + 1
                        if getattr(at, "task_id", None):
                            resolved_task_id = int(at.task_id)
                st = db.session.get(Student, int(sub.student_id)) if getattr(sub, "student_id", None) else None
                if st and str(getattr(st, "user_id", "") or "") and str(getattr(st, "user_id", "")) != str(actor_id):
                    st_snap = _snapshot_student(db, User, Student, int(sub.student_id))
                    if st_snap and st_snap.get("label"):
                        parts.append(f"Ученик: {st_snap['label']}")
        elif ctx_type in {"lesson_task", "lesson"} and ctx_id:
            if ctx_type == "lesson_task":
                lt = db.session.get(LessonTask, ctx_id)
                if lt:
                    if getattr(lt, "task_id", None):
                        resolved_task_id = int(lt.task_id)
                    ls = db.session.get(Lesson, int(lt.lesson_id)) if getattr(lt, "lesson_id", None) else None
                    if ls:
                        topic = sanitize_text(getattr(ls, "topic", "") or f"Урок #{ls.lesson_id}", max_len=60)
                        hw_title = f"Урок: {topic}"
            else:
                ls = db.session.get(Lesson, ctx_id)
                if ls:
                    topic = sanitize_text(getattr(ls, "topic", "") or f"Урок #{ls.lesson_id}", max_len=60)
                    hw_title = f"Урок: {topic}"

        if resolved_task_id:
            t_obj = db.session.get(Tasks, resolved_task_id)
            if t_obj and getattr(t_obj, "task_number", None):
                task_num = f"№{t_obj.task_number}"

        if hw_title:
            parts.append(hw_title)
        elif ctx_type == "submission_task" and ctx_id:
            parts.append(f"ДЗ (работа #{ctx_id})")
        elif ctx_type == "lesson_task" and ctx_id:
            parts.append(f"Задание урока #{ctx_id}")

        if task_pos is not None:
            t_label = f"Задание {task_pos}"
            if task_num and resolved_task_id:
                t_label += f" ({task_num}, #{resolved_task_id})"
            elif resolved_task_id:
                t_label += f" (#{resolved_task_id})"
            parts.append(t_label)
        elif resolved_task_id:
            parts.append(f"Задача {task_num + ' ' if task_num else ''}(#{resolved_task_id})".replace("  ", " "))

        return " · ".join(parts)
    except Exception:
        return ""


def _should_throttle_workspace_autosave(
    actor_id: str,
    context_id: Any,
    *,
    now: float | None = None,
) -> bool:
    """Allow at most 1 successful background autosave log per 5 min per (user_id, context_id)."""
    ts = time.monotonic() if now is None else float(now)
    key = f"{actor_id or 'anon'}:{context_id or 'global'}"
    with _autosave_lock:
        last = _autosave_last_ts.get(key)
        if last is not None and (ts - last) < _AUTOSAVE_THROTTLE_SEC:
            return True
        _autosave_last_ts[key] = ts
        if len(_autosave_last_ts) > 5000:
            cutoff = ts - _AUTOSAVE_THROTTLE_SEC * 2
            stale = [k for k, v in _autosave_last_ts.items() if v < cutoff]
            for k in stale[:1000]:
                _autosave_last_ts.pop(k, None)
        return False


def _check_client_error_rate_limit(key: str) -> bool:
    now = time.monotonic()
    cutoff = now - _CLIENT_ERROR_WINDOW_SEC
    with _rate_lock:
        bucket = _rate_buckets.get(key)
        if bucket is None:
            bucket = deque()
            _rate_buckets[key] = bucket
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= _CLIENT_ERROR_RATE_LIMIT:
            return False
        bucket.append(now)
        if len(_rate_buckets) > 2000:
            stale = [k for k, dq in _rate_buckets.items() if not dq or dq[-1] < cutoff]
            for k in stale[:500]:
                _rate_buckets.pop(k, None)
        return True


def _human_celery_task(name: str) -> str:
    if name in _CELERY_TASK_TITLES:
        return _CELERY_TASK_TITLES[name]
    for prefix, title in _CELERY_TASK_TITLES.items():
        if name.startswith(prefix):
            return title
    return name.split(".")[-1] if name else "Фоновая задача"


_ASSET_VER_CACHE: dict[str, tuple[float, str]] = {}
_ASSET_VER_TTL = 60.0


def _resolve_asset_version(app, filename: str) -> str:
    """Return cached cache-busting token from BUILD_SHA and/or static file mtime."""
    now = time.monotonic()
    cached = _ASSET_VER_CACHE.get(filename)
    if cached and now - cached[0] < _ASSET_VER_TTL:
        return cached[1]
    sha = str(os.getenv("BUILD_SHA") or "").strip()[:8]
    mtime_part = ""
    try:
        static_folder = getattr(app, "static_folder", None)
        if static_folder and filename:
            full = os.path.join(static_folder, filename)
            if os.path.isfile(full):
                mtime_part = str(int(os.path.getmtime(full)))
    except Exception:
        mtime_part = ""
    if sha and mtime_part:
        value = f"{sha}-{mtime_part}"
    else:
        value = sha or mtime_part or "1"
    _ASSET_VER_CACHE[filename] = (now, value)
    return value


def register_flask_telemetry(app) -> None:
    """Attach non-blocking rich product event & hidden-error hooks to a Flask app."""
    if app.extensions.get("oristera_product_events"):
        return
    app.extensions["oristera_product_events"] = True

    @app.context_processor
    def _oristera_asset_ver_ctx():
        return {"asset_ver": lambda filename: _resolve_asset_version(app, filename)}

    @app.before_request
    def _oristera_telemetry_before():
        try:
            path = request.path or "/"
            if path.startswith("/static/") or path in ("/favicon.ico", "/ready", "/health"):
                return
            g._oristera_req_start = time.monotonic()
            g._oristera_req_id = sanitize_text(request.headers.get("X-Request-ID") or uuid.uuid4().hex[:16], max_len=64)
            g._oristera_exc_recorded = False
            g._oristera_before = {}
            g._oristera_ids = {}
            method = (request.method or "GET").upper()
            if method in _MUTATING_METHODS and not path.startswith("/api/telemetry/client-error"):
                payload = _get_request_payload()
                ids = _extract_entity_ids(path, payload)
                g._oristera_ids = ids
                if ids:
                    g._oristera_before = _capture_snapshot(ids, path)
        except Exception:
            pass

    @app.after_request
    def _oristera_telemetry_after(response):
        try:
            path = request.path or "/"
            method = (request.method or "GET").upper()
            status_code = int(getattr(response, "status_code", 200) or 200)

            if path.startswith("/api/telemetry/client-error"):
                return response
            if getattr(g, "_oristera_exc_recorded", False):
                return response
            if _is_bot_probe_404(path, status_code):
                return response

            is_noise_get = method == "GET" and any(path.startswith(p) for p in _NOISE_GET_PREFIXES)
            is_tw_open = (
                method == "GET"
                and path.rstrip("/") == "/task-workspace"
                and request.args.get("embedded") != "answer"
            )
            hidden_json = _detect_hidden_json_error(response) if status_code < 400 else None
            flash_err = _peek_flash_errors()
            is_http_err = status_code >= 400
            is_mutating = method in _MUTATING_METHODS

            if is_noise_get and not is_http_err and not hidden_json:
                return response
            if not is_mutating and not is_tw_open and not is_http_err and not hidden_json and not flash_err:
                return response

            started = getattr(g, "_oristera_req_start", None)
            duration_ms = int((time.monotonic() - started) * 1000) if started is not None else None
            req_id = str(getattr(g, "_oristera_req_id", "") or "")
            actor_role, actor_id, actor_name = _resolve_actor()
            # Drop anonymous scanner/bot 404 noise (keep real 5xx and 401/403 auth errors)
            if status_code == 404 and actor_role == "guest":
                return response
            payload = _get_request_payload() if is_mutating else {}
            # Skip successful background activity timer heartbeats (duration_seconds pings every 60s)
            if (
                status_code < 400
                and not hidden_json
                and not flash_err
                and (
                    (isinstance(payload, dict) and "duration_seconds" in payload)
                    or "duration_seconds" in request.args
                )
            ):
                return response
            # Anti-spam: log successful background autosaves at most once per 5 min per (user_id, context_id)
            if (
                path in _AUTOSAVE_PATHS
                and status_code < 400
                and not hidden_json
                and not flash_err
            ):
                ctx_key = (
                    payload.get("context_id")
                    or request.args.get("context_id")
                    or payload.get("assignment_task_id")
                    or request.args.get("assignment_task_id")
                    or payload.get("task_id")
                    or request.args.get("task_id")
                    or ""
                )
                if _should_throttle_workspace_autosave(actor_id, ctx_key):
                    return response
            before = getattr(g, "_oristera_before", None) or {}
            ids = dict(getattr(g, "_oristera_ids", None) or {})

            # Capture created lesson_id / student_id from JSON response if absent before
            resp_json = hidden_json[2] if hidden_json else None
            if resp_json is None and is_mutating and status_code < 400 and "json" in str(getattr(response, "content_type", "")).lower():
                try:
                    if not getattr(response, "direct_passthrough", False) and (response.content_length or 0) <= _MAX_INSPECT_JSON_BYTES:
                        parsed = json.loads(response.get_data(as_text=True))
                        if isinstance(parsed, dict):
                            resp_json = parsed
                except Exception:
                    resp_json = None
            if isinstance(resp_json, dict):
                for k in ("lesson_id", "assignment_id", "submission_id", "student_id"):
                    iv = _safe_int(resp_json.get(k))
                    if iv is not None and iv > 0:
                        ids.setdefault(k, iv)
                    if isinstance(resp_json.get("lesson"), dict):
                        liv = _safe_int(resp_json["lesson"].get("lesson_id") or resp_json["lesson"].get("id"))
                        if liv:
                            ids.setdefault("lesson_id", liv)

            after = _capture_snapshot(ids, path) if (is_mutating and ids and status_code < 500) else {}
            section, action = _resolve_section_and_action(method, path, request.endpoint)
            # If reschedule/lesson-update did NOT change date/time and only set a reason/comment,
            # label it explicitly instead of emitting a duplicate "Перенёс урок в расписании".
            ep_short = (request.endpoint or "").split(".")[-1] if request.endpoint else ""
            b_ls = before.get("lesson")
            a_ls = after.get("lesson")
            reason_only = _pick_reason(payload)
            if (
                b_ls
                and a_ls
                and b_ls.get("lesson_date")
                and b_ls.get("lesson_date") == a_ls.get("lesson_date")
                and b_ls.get("status") == a_ls.get("status")
                and reason_only
                and (
                    "reschedule" in ep_short
                    or "reschedule" in path.lower()
                    or action == "Перенёс урок в расписании"
                    or action in {"Обновил урок в расписании", "Изменил урок в расписании"}
                )
            ):
                action = "Указал причину переноса урока"
            target, diff = _build_rich_target(
                method=method,
                path=path,
                endpoint=request.endpoint,
                actor_id=actor_id,
                payload=payload,
                before=before,
                after=after,
                resp_json=resp_json,
            )

            ev_status = "ok"
            err_code = ""
            err_summary = ""
            if status_code >= 500:
                ev_status = "error"
                err_code = f"HTTP_{status_code}"
                err_summary = f"Ошибка сервера HTTP {status_code} при обращении к {path[:80]}"
            elif status_code >= 400:
                ev_status = "warning" if status_code in {400, 401, 403, 404, 409, 422} else "error"
                err_code = f"HTTP_{status_code}"
                if hidden_json:
                    err_summary = hidden_json[0]
                else:
                    err_summary = f"Запрос отклонён (HTTP {status_code})"
            elif hidden_json:
                ev_status = "error"
                err_summary, err_code = hidden_json[0], hidden_json[1]
            elif flash_err:
                ev_status, err_summary = flash_err
                err_code = f"FLASH_{ev_status.upper()}"

            if path.endswith("/login") and method == "POST":
                if status_code >= 400 or flash_err or hidden_json:
                    action = "Неудачная попытка входа"
                elif status_code in {301, 302, 303}:
                    action = "Вошёл в аккаунт"

            technical: dict[str, Any] = {
                "method": method,
                "route": path[:200],
                "endpoint": request.endpoint or "",
            }
            if before:
                technical["before"] = sanitize_payload(before)
            if after:
                technical["after"] = sanitize_payload(after)
            if diff:
                technical["diff"] = sanitize_payload(diff)
            if payload:
                technical["params"] = sanitize_payload(payload)
            if request.args:
                technical["query"] = sanitize_payload(dict(request.args))

            emit_product_event(
                action=action,
                actor_role=actor_role,
                actor_id=actor_id,
                actor_name=actor_name,
                section=section,
                target=target,
                status=ev_status,
                http_status=status_code,
                duration_ms=duration_ms,
                error_summary=err_summary,
                error_code=err_code,
                request_id=req_id,
                technical=technical,
            )
        except Exception:
            pass
        return response

    def _on_request_exception(sender, exception, **extra):
        try:
            g._oristera_exc_recorded = True
            path = request.path or "/"
            method = (request.method or "GET").upper()
            started = getattr(g, "_oristera_req_start", None)
            duration_ms = int((time.monotonic() - started) * 1000) if started is not None else None
            req_id = str(getattr(g, "_oristera_req_id", "") or "")
            actor_role, actor_id, actor_name = _resolve_actor()
            before = getattr(g, "_oristera_before", None) or {}
            payload = _get_request_payload() if method in _MUTATING_METHODS else {}
            section, action = _resolve_section_and_action(method, path, request.endpoint)
            target, diff = _build_rich_target(
                method=method,
                path=path,
                endpoint=request.endpoint,
                actor_id=actor_id,
                payload=payload,
                before=before,
                after={},
                resp_json=None,
            )
            exc_type = type(exception).__name__
            tb = "".join(traceback.format_exception(type(exception), exception, exception.__traceback__, limit=10))
            technical: dict[str, Any] = {
                "method": method,
                "route": path[:200],
                "endpoint": request.endpoint or "",
                "exception": exc_type,
                "traceback": sanitize_text(tb, max_len=1400),
            }
            if before:
                technical["before"] = sanitize_payload(before)
            if diff:
                technical["diff"] = sanitize_payload(diff)
            emit_product_event(
                action=action,
                actor_role=actor_role,
                actor_id=actor_id,
                actor_name=actor_name,
                section=section,
                target=target,
                status="error",
                http_status=500,
                duration_ms=duration_ms,
                error_code=exc_type[:80],
                error_summary=f"{exc_type}: {sanitize_text(exception, max_len=360)}",
                request_id=req_id,
                technical=technical,
            )
        except Exception:
            pass

    got_request_exception.connect(_on_request_exception, app, weak=False)

    def _client_error_handler():
        try:
            if (request.content_length or 0) > _MAX_CLIENT_ERROR_BODY:
                return jsonify({"ok": False, "error": "payload too large"}), 413
            actor_role, actor_id, actor_name = _resolve_actor()
            rate_key = f"u:{actor_id}" if actor_id else f"ip:{request.remote_addr or 'unknown'}"
            if not _check_client_error_rate_limit(rate_key):
                return jsonify({"ok": True, "throttled": True}), 202

            data = request.get_json(silent=True) or {}
            if not isinstance(data, dict):
                return jsonify({"ok": False, "error": "invalid json"}), 400

            kind = sanitize_text(data.get("kind") or "js_error", max_len=40)
            page = sanitize_text(data.get("page") or "/", max_len=160)
            message = sanitize_text(data.get("message") or "Ошибка на стороне браузера", max_len=420)
            api_url = sanitize_text(data.get("api_url") or "", max_len=200)
            http_status = data.get("status")
            stack = sanitize_text(data.get("stack") or "", max_len=1000)

            section, _ = _resolve_section_and_action("GET", page.split("?", 1)[0], None)
            if kind == "fetch_error":
                action = f"Тихая ошибка API в браузере ({api_url[:80]})" if api_url else "Тихая ошибка API в браузере"
                err_code = f"CLIENT_FETCH_{http_status}" if http_status else "CLIENT_FETCH_ERR"
            elif kind == "unhandledrejection":
                action = "Необработанная ошибка Promise в браузере"
                err_code = "CLIENT_PROMISE_ERR"
            else:
                action = "Ошибка JS на странице"
                err_code = "CLIENT_JS_ERR"

            emit_product_event(
                action=action,
                actor_role=actor_role,
                actor_id=actor_id,
                actor_name=actor_name,
                section=f"Страница: {section}",
                target=page,
                status="error",
                http_status=http_status if isinstance(http_status, int) else None,
                error_code=err_code,
                error_summary=message,
                request_id=str(getattr(g, "_oristera_req_id", "") or ""),
                technical={
                    "kind": kind,
                    "page": page,
                    "api_url": api_url,
                    "stack": stack,
                    "user_agent": sanitize_text(request.headers.get("User-Agent") or "", max_len=160),
                },
            )
            return jsonify({"ok": True}), 200
        except Exception:
            return jsonify({"ok": True}), 200

    app.add_url_rule(
        "/api/telemetry/client-error",
        endpoint="oristera_client_error",
        view_func=_client_error_handler,
        methods=["POST"],
    )
    try:
        from app import csrf

        csrf.exempt(_client_error_handler)
    except Exception:
        pass


def register_celery_telemetry(celery_app) -> None:
    """Attach task_failure and task_retry signals to the Celery application."""
    try:
        from celery.signals import task_failure, task_retry
    except Exception:
        return

    if getattr(celery_app, "_oristera_telemetry_attached", False):
        return
    celery_app._oristera_telemetry_attached = True

    def _on_task_failure(sender=None, task_id=None, exception=None, einfo=None, **kwargs):
        try:
            task_name = getattr(sender, "name", None) or str(sender or "unknown_task")
            human = _human_celery_task(task_name)
            exc_type = type(exception).__name__ if exception is not None else "TaskError"
            is_tg = "telegram" in task_name.lower()
            tb = str(einfo) if einfo is not None else ""
            emit_product_event(
                source="telegram_bot" if is_tg else "platform",
                action=f"Сбой фоновой задачи: {human}",
                actor_role="system",
                actor_id="celery",
                actor_name="Celery Worker",
                section="Фоновые задачи",
                target=human,
                status="error",
                error_code=exc_type[:80],
                error_summary=(
                    f"Превышен лимит времени задачи ({exc_type})"
                    if "SoftTimeLimit" in exc_type
                    else f"{exc_type}: {sanitize_text(exception, max_len=360)}"
                ),
                request_id=str(task_id or "")[:64],
                technical={
                    "task_name": task_name,
                    "task_id": str(task_id or ""),
                    "exception": exc_type,
                    "traceback": sanitize_text(tb, max_len=1400),
                },
            )
        except Exception:
            pass

    def _on_task_retry(sender=None, request=None, reason=None, einfo=None, **kwargs):
        try:
            task_name = getattr(sender, "name", None) or str(sender or "unknown_task")
            human = _human_celery_task(task_name)
            is_tg = "telegram" in task_name.lower()
            task_id = getattr(request, "id", "") if request is not None else ""
            emit_product_event(
                source="telegram_bot" if is_tg else "platform",
                action=f"Повтор фоновой задачи: {human}",
                actor_role="system",
                actor_id="celery",
                actor_name="Celery Worker",
                section="Фоновые задачи",
                target=human,
                status="warning",
                error_code="CELERY_RETRY",
                error_summary=sanitize_text(reason, max_len=360),
                request_id=str(task_id or "")[:64],
                technical={
                    "task_name": task_name,
                    "task_id": str(task_id or ""),
                },
            )
        except Exception:
            pass

    task_failure.connect(_on_task_failure, weak=False)
    task_retry.connect(_on_task_retry, weak=False)
