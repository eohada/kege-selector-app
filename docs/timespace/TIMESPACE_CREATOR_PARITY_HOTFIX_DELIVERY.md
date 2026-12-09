# BooStudy — TimeSpace Hotfix: Creator Teacher Capability Parity

**Дата:** 2026-12-09  
**Статус:** Готово к безопасному Blue-Green деплою (production не изменялся)

---

## 1. Первопричины проблемы

1. **P0-блокировка редактора рабочего графика на фронтенде:**
   - Шаблон `templates/sandbox/teacher_timespace_v5.html` передаёт `data-role="creator"`.
   - В `static/js/teacher-timespace-v5.js` функция `openAvailabilityStudio()` проверяла `if (state.role !== 'tutor')`, блокируя `Creator` тостом `«Настройка графика доступна роли преподавателя (tutor)»`.
2. **Обнуление дедлайнов ДЗ для `Creator` в read-модели календаря:**
   - В `app/schedule/calendar_read_model.py` `_student_ids_for_actor()` возвращала `None` для `creator`/`admin`, но `_submission_query()` проверяла `if actor.is_tutor():` раньше `if actor.is_creator() or actor.is_admin():`. Поскольку `User.is_tutor()` для `creator` возвращает `True` (`core/db_models.py`), `if not visible_student_ids: return query.filter(False)` возвращало пустой список дедлайнов ДЗ.
3. **Смешивание личного контекста `Creator` с обзором платформы:**
   - `get_accessible_students_for_teacher()`, `/schedule`, `/api/schedule/events`, `/api/schedule/calendar-items` и `/api/schedule/recurring/list` не разделяли собственный преподавательский контекст `Creator` (`mine`) и админский обзор (`all` / `teacher:<id>`). При переключении контекста в UI не обновлялись списки учеников, ДЗ, внимания, серии, рабочие часы и загрузка.
4. **Причина 27 падений в изолированных модулях `sprint2_3` / `sprint2_4`:**
   - Оба файла (`tests/v2/test_teacher_schedule_integration_sprint2_3.py` и `tests/v2/test_recurring_schedule_and_availability_sprint2_4.py`) исключены из активного прогона в `tests/v2/conftest.py`.
   - Проверка `test_scenario_7_lesson_creation_with_explicit_teacher_and_subject` (`409 CONFLICT`) и `test_recurring_series_creation` (`assert 0 == 4`) показала, что фикстуры этих старых модулей не создают `TeacherWeeklyAvailability`, из-за чего действует правило `check_teacher_availability()` (`app/schedule/recurrence_service.py`: «Рабочий график преподавателя не настроен»).

---

## 2. Внесённые изменения

### Изменённые файлы
- `app/schedule/ownership_service.py` — параметр `include_all_for_admin: bool = True` в `get_accessible_students_for_teacher()`, унифицированные поля `id`, `user_id`, `subjects`, `tutor_ids`.
- `app/schedule/calendar_read_model.py` — исправлен порядок проверок в `_submission_query()`, добавлен `_resolve_admin_teacher_scope()` (`mine` | `all` | `teacher:<id>`), фильтрация уроков, ДЗ и доступности по `teacher_scope`; приватные личные календари/события/задачи/напоминания остаются строго привязанными к `owner_user_id == actor.id`.
- `app/schedule/routes.py` — в `/schedule` разделены `accessible_students` (личные ученики для `Мой контекст`), `all_accessible_students`, `admin_teachers`, `is_teacher_capable`, добавлен `teacher_id` в ДЗ и элементы внимания; поддержка `teacher_scope` (только для `creator`/`admin`) в `/api/schedule/events`, `/api/schedule/calendar-items`, `/api/schedule/recurring/list`, ICS-экспорте; опциональный `teacher_id` в `GET /api/schedule/availability/weekly`, `GET /api/schedule/availability/exceptions` и `/api/schedule/find-free-slots` (мутации строго для `current_user.id`).
- `templates/sandbox/teacher_timespace_v5.html` — атрибут `data-can-teach`, обновление версии скрипта до `v=5.5.1`.
- `static/js/teacher-timespace-v5.js` — проверка `state.canTeach` в `openAvailabilityStudio()`, разделение `myStudents` / `myAvailability` / `myExceptions` от админского обзора, `setCreatorScope()` и `syncCreatorScopeData()`, фильтрация проверок конфликтов отпуска только по урокам `Creator`.

### Добавленные тесты и проверочный скрипт
- `tests/v2/test_timespace_creator_parity.py` — pytest-тесты паритета `Creator` и изоляции `Tutor`.
- `scripts/verify_creator_parity_hotfix.py` — E2E Playwright-верификация на изолированной БД.

---

## 3. Результаты проверок

- `python3 -m py_compile app/schedule/ownership_service.py app/schedule/calendar_read_model.py app/schedule/routes.py` + `node --check static/js/teacher-timespace-v5.js` — код возврата `0`.
- `pytest tests/v2/test_timespace_creator_parity.py -v` — `2 passed`.
- `./scripts/run_timespace_safe_tests.sh` — код возврата `0` (включая `3 passed, 7 deselected` в финальном шаге).
- `./venv/bin/python scripts/verify_creator_parity_hotfix.py` — код возврата `0`, `0` неожиданных консольных ошибок, `0` page errors, `0` HTTP 500:
  - Проверен личный контекст `Creator` по умолчанию (`Мой контекст`), работа с `Рабочий график, перерывы и отпуск` (создание интервала, точный ввод `09:00–12:00` + `14:00–19:45` с перерывом, перетаскивание и resize мышью, добавление/удаление исключения, перезагрузка страницы с проверкой сохранения).
  - Проверены `Find a Time`, назначение урока в доступное окно, отклонение слота вне графика (`409`), вход в комнату урока (`HTTP 200`), список серий, перенос с причиной, `Planning Mode`, аналитика, режим `Фокус`.
  - Проверено переключение контекста `Мой контекст` → `Все преподаватели` → `Елена Смирнова` → `Мой контекст` с сохранением приватности личных календарей.
  - Проверена регрессия для `Tutor` (попытка мутации урока `Creator` возвращает `403`) и `Student`.

### Скриншоты
- `screenshots/creator_parity_hotfix/01_creator_personal_context.png`
- `screenshots/creator_parity_hotfix/02_creator_availability_studio.png`
- `screenshots/creator_parity_hotfix/03_creator_find_time.png`
- `screenshots/creator_parity_hotfix/04_creator_lesson_room.png`
- `screenshots/creator_parity_hotfix/05_creator_admin_all_context.png`
- `screenshots/creator_parity_hotfix/05b_creator_admin_tutor_context.png`
- `screenshots/creator_parity_hotfix/06_student_regression.png`

---

## 4. Инструкция Blue-Green деплоя и smoke-check

Миграции БД отсутствуют (`RUN_MIGRATIONS=0`). На сервере не должно быть незакоммиченных изменений в `/opt/boostudy`:

```bash
ssh boostudy-prod 'cd /opt/boostudy && scripts/deploy_blue_green.sh status && git status -s'
ssh boostudy-prod 'cd /opt/boostudy && RUN_MIGRATIONS=0 scripts/deploy_blue_green.sh deploy'
```

Откат при необходимости:
```bash
ssh boostudy-prod 'cd /opt/boostudy && scripts/deploy_blue_green.sh rollback'
```

Smoke-check после выкладки:
1. `ssh boostudy-prod 'cd /opt/boostudy && scripts/deploy_blue_green.sh status && curl -fsS https://<prod-domain>/ready'`
2. В браузере под `Creator` открыть `/schedule` (с `Ctrl+Shift+R`): по умолчанию активен `Мой контекст`, `Рабочие часы и отпуск` открывается, сохраняется и переживает `F5`, `Найти окно` подбирает слоты по сохранённому графику, переключение на `Все преподаватели` и конкретного преподавателя обновляет сетку и загрузку без показа чужих личных календарей.
