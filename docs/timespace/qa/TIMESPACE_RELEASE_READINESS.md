# BooStudy TimeSpace Phase V.4 — Release Readiness Report

## 1. Аудит миграций Alembic

Проверка линейной цепочки миграций через `flask --app wsgi:app db heads`:
- **Единый head (конфликтов/ветвлений нет):** `video_learning_core_20261205 (head)`
- **Миграции TimeSpace в цепочке:**
  1. `timespace_personal_20261125` (`revises: typing_lab_core_20261107`) — персональные календари, события, задачи, блоки планирования.
  2. `timespace_reminders_20261125` (`revises: timespace_personal_20261125`) — `timespace_reminder_preferences`, `timespace_reminder_schedules`, `timespace_reminder_deliveries`, outbox.
  3. `time_engine_recurring_fold_20261126` (`revises: timespace_reminders_20261125`) — политика DST fold для регулярных серий.
  4. последующие миграции → `video_learning_core_20261205 (head)`.
- Все TimeSpace-миграции являются **additive / expand-only** (безопасны для blue-green deploy перед переключением трафика).

## 2. Безопасная конфигурация флагов (Production Opt-In)

В [`app/timespace/flags.py`](file:///mnt/Main/projects/kege_selector_app_current/app/timespace/flags.py) сохранена защита **fail-closed** в production (`ENVIRONMENT in {"production", "prod"}`), дополненная явным двойным opt-in переключателем `_prod_blocked()`:
- По умолчанию в production все 4 флага возвращают `False`, даже если случайно задан один из `TIMESPACE_*_ENABLED`.
- Для безопасного включения в production без изменения `ENVIRONMENT` необходимо **явно** выставить оба уровня:
  1. `BOOSTUDY_TIMESPACE_PROD_OPT_IN=1` (или `TIMESPACE_PROD_OPT_IN=True` в конфиге)
  2. Целевые флаги:
     - `BOOSTUDY_TIMESPACE_PERSONAL_ENABLED=1`
     - `BOOSTUDY_TIMESPACE_STUDENT_V4_ENABLED=1`
     - `BOOSTUDY_TIMESPACE_TEACHER_V5_ENABLED=1`
     - `BOOSTUDY_TIMESPACE_REMINDERS_ENABLED=1`
- Откат: мгновенный через снятие `BOOSTUDY_TIMESPACE_PROD_OPT_IN` или любого флага, а также пользовательский fallback через `?tc=1` / `?legacy=1`.

## 3. Проверка Reminder Engine (`BE-RD-01`) с реальным Redis + Celery Worker + Beat

Изолированный прогон на отдельном `redis-server` (`127.0.0.1:16379/9`) и `celery worker --beat` с выделенной очередью `timespace_qa` (`BOOSTUDY_TIME_ENGINE_QA=1`, `TIMESPACE_REMINDERS_WORKER_ENABLED=1`) выявил и позволил исправить **два реальных дефекта** в [`app/timespace/reminder_engine.py`](file:///mnt/Main/projects/kege_selector_app_current/app/timespace/reminder_engine.py):
1. `_schedules_for_outbox()` фильтровал `is_active=True, deleted_at=None`, из-за чего удаление напоминания оставляло pending-доставки не отменёнными. Исправлено: при наличии `row.schedule_id` загрузка идёт напрямую по `schedule_id`, позволяя `replan_schedule()` штатно отменить открытые доставки.
2. `replan_schedule()` сравнивал `row.due_at` с `horizon_end` и `now - ORDINARY_GRACE` без `_as_utc(row.due_at)`, вызывая `TypeError` на SQLite при смене предпочтений. Исправлено на `_as_utc(row.due_at)`.

После правок повторный полный живой прогон с Redis + Celery подтвердил (`CELERY_REDIS_QA_ALL_PASSED`):
- доставка `CELERY_DUE_REMINDER_1` в `UserNotifications` ровно 1 раз (дедупликация на последующих тиках Beat);
- откладывание (`snooze +15m`) создаёт дочернюю `pending`-доставку с отложенным `not_before`;
- удаление напоминания через API переводит доставку в `cancelled`;
- активные **тихие часы** удерживают доставку (`not_before` смещён на конец окна, `0` преждевременных уведомлений);
- перезапуск воркера (`w1 → w2`) подхватывает новые напоминания без потери и дублирования старых.

Для включения Beat в production-воркере требуется `TIMESPACE_REMINDERS_WORKER_ENABLED=1` (и валидный `CELERY_BROKER_URL` / `CELERY_RESULT_BACKEND` на Redis).

## 4. Совместимость комнаты урока и fallback-маршрутов

- Очищены 16 статических демо-ссылок `/lessons/room/901..916` → `/lesson/901..916/room` в [`static/js/teacher_temporal_canvas.js`](file:///mnt/Main/projects/kege_selector_app_current/static/js/teacher_temporal_canvas.js).
- В Playwright подтверждены: `/schedule` (V5), `/schedule?tc=1` (0 битых ссылок `/lessons/room/`), `/schedule?legacy=1`, а также вход в созданный урок `/lesson/<id>/room` с ответом `HTTP 200`.

## 5. Результаты автоматических проверок

- `node --check`: [`teacher-timespace-v5.js`](file:///mnt/Main/projects/kege_selector_app_current/static/js/teacher-timespace-v5.js), [`student-timespace-v4.js`](file:///mnt/Main/projects/kege_selector_app_current/static/js/student-timespace-v4.js), [`teacher_temporal_canvas.js`](file:///mnt/Main/projects/kege_selector_app_current/static/js/teacher_temporal_canvas.js) — синтаксис OK.
- `scripts/run_timespace_safe_tests.sh` — `26 passed` (`test_timespace_foundation.py`, `test_timespace_reminders.py`, `test_lesson_lifecycle_and_balance.py`) + `3 passed` (`test_timezone_schedule_v2.py`, 7 deselected).
- `tests/v2/test_timespace_v5_3_room_and_lifecycle.py` — `2 passed`.
- Изолированная проверка флагов (`app/timespace/flags.py`) — подтверждено `FLAGS_PROD_FAIL_CLOSED_AND_OPT_IN_OK` (в `production` возвращается `False`, пока не задан `TIMESPACE_PROD_OPT_IN` / `BOOSTUDY_TIMESPACE_PROD_OPT_IN=1`).
- PostgreSQL-проверка:
  - При запуске исходного `scripts/run_timespace_postgres_tests.sh` без фильтрации `video_learning_*` происходит конфликт `DuplicateTable: video_learning_courses` на этапе `db.metadata.create_all` (скрипт от 25.11.2026 создаёт таблицы, добавленные позже в миграции `20261205_video_learning.py`, до прогона `flask db upgrade head`).
  - На изолированном PostgreSQL (`127.0.0.1:54329` `/tmp/pg_socket`) с исключением `video_*` из предварительного `create_all` миграции `flask db upgrade head` (`typing_lab_core_20261107 → … → video_learning_core_20261205`) применились чисто, и оба набора (`tests/v2/test_postgresql_concurrency_sprint2_3_1.py` + `tests/v2/test_timespace_postgresql.py`) завершились `10 passed`.
- Живой Celery Worker + Beat + Redis (`127.0.0.1:16379/9`, очередь `timespace_qa`) — `CELERY_REDIS_QA_ALL_PASSED`.
- Полный Playwright-регресс `verify_phase5_4.py` (`Teacher V5 + Student V4 + 14 responsive viewports 1920..320 + WebM-видео`) — `PLAYWRIGHT_PHASE5_4_ALL_PASSED`, `0` ошибок страницы и `5xx`.
