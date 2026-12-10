# BooStudy Phase VI — Реестр разбора замечаний реальной приёмки (`TimeSpace(1).docx`)

**Release Candidate Branch:** `codex/timespace-phase6-rc` (от production `88a08842be7378d061885075a7d553e41eb54b27`)  
**Ключевые коммиты:**
- `e0c093db` — `feat(ui): port verified visual updates without global button border rule`
- `e7d93303` — `fix(profile): recover modals, role-aware fields, timezone picker and persistent full_name`
- `47a7e3df` — `fix(timespace): Phase VI stability, storage quota, mobile touch, history, reminders and personal views`

---

## Блок A. Стабильность, Storage & Производительность

| Проблема | Первопричина | Исправление | Проверка |
|---|---|---|---|
| **P0 `QuotaExceededError` при `ttp_recent_students` / `ttp_view_mobile`** | Прямые вызовы `localStorage.setItem` без перехвата исключений; отсутствие ограничения объёма и аккаунт-скоупа; необработанный бросок прерывал post-save flow и переключение вида. | Введены `safeStorageGet`/`safeStorageSet`/`safeStorageJsonGet`/`safeStorageJsonSet` в `teacher-timespace-v5.js` и `student-timespace-v4.js` с account-prefix, fallback в памяти, вытеснением только устаревших ключей TimeSpace (без `localStorage.clear()`) и `SecurityError` protection. | Playwright E2E `verify_phase6_browser.py` (`lesson_created_under_quota_error: true`, `other_module_storage_preserved: true`, все виды при `SecurityError: true`). |
| **`F03` сброс прокрутки после мутаций** | Повторная автоматическая прокрутка и неточное восстановление якоря после перерисовки. | Сохранение семантического/пиксельного якоря `captureWorkspaceScroll` / восстановление без сброса к утру при локальных действиях. | Playwright E2E `scroll_anchor_after_reschedule`: `before_scroll=358 -> after_scroll=358`, `preserved: true`. |

---

## Блок Q & P. Профиль (`/workspace/profile`) и визуальные обновления

| Пункт | Замечание из `TimeSpace(1).docx` | Первопричина | Исправление | Проверка |
|---|---|---|---|---|
| **A01 / F01** | «нет возможности редактировать часовой пояс в профиле», «не работает ни одна кнопка в профиле ученика» | 1) В `profile.html` локальная `function setModalScrollLock` затирала глобальный helper через JS-hoisting и вызывала бесконечную рекурсию (`Maximum call stack size exceeded`) при открытии любой модалки. 2) `User.full_name` не читал/не сохранял `UserProfile.first_name`/`last_name` у не-студентов. 3) Для Creator/Tutor отображались ученические поля. | Исправлен `_bsProfileScrollLock`, скрыты ученические поля при `not is_student`, добавлен поиск/подстройка направления списка часовых поясов, исправлена персистентность `User.full_name` + `UserProfile` (`e7d93303`). | `pytest tests/v2/test_profile_recovery.py` (2 passed) + Playwright Desktop & Mobile (`student_fields_hidden: true`, `tz_menu_in_viewport: true`, `name_persisted_on_reload: true`). |
| **Block P** | Визуальные правки навигации и шаблонов без слома кнопок | Глобальный border/outline правил CSS (удалено) + неактуальные пункты меню. | Перенесены чистые правки `layout_dashboard.html`, `lesson_waiting_room.html`, `students.html`, `task_bank.html`, `create_assignment.html`, `boostudy-design-system.css`, `timezone-contract.js` без `interaction-canon.css` (`e0c093db`). | Playwright обход `/dashboard`, `/teacher/students`, `/assignments/create`, `/task-generator/bank` — HTTP 200, JS errors `[]`, `interaction_canon: false`. |

---

## Полная таблица проверок `TimeSpace(1).docx` (51 пункт)

| Код | Тест | Статус в `docx` / замечание | Что сделано в Phase VI | Доказательство / Статус |
|---|---|---|---|---|
| **A01** | Первый вход | Баг: «нет личных событий! нет возможности редактировать часовой пояс в профиле» | Исправлен профиль (`e7d93303`); личные события и календари загружаются по умолчанию. | **PASS** (`verify_phase6_browser.py`) |
| **A02** | Переключение видов | Баг: «”месяц” “фокус” “лента” не отображаются события» | Добавлен `personalItemsOnDate`, отображение `all_day`/интервалов/дел/сессий в Фокусе, Месяце (с хронологической сортировкой) и Ленте. | **PASS** (`day`, `focus`, `month`, `agenda` — все `true`) |
| **A03** | Даты и навигация | ОК | Сохранён без регрессий; фикс верхней панели (`ttp-split-cta`) на `1440px`. | **PASS** (`topbar_split_cta_not_clipped: true`) |
| **A04** | Фильтры и панели | ОК | Сохранён с безопасным `safeStorage`. | **PASS** |
| **A05** | Меню и внешний вид | ОК | Исправлен hover/подсветка и позиционирование popover; удалена обрезка CTA на `1440px`. | **PASS** |
| **A06** | Закрытие окон | Баг: «перенос в модальном окне, не отображаются причины переноса» | Причины и хронологическая история переноса отображаются в Инспекторе и сохраняются синхронно (`_record_schedule_audit_sync`). | **PASS** (`has_reason: true`, `has_history_block: true`) |
| **A07** | Маленький экран | Баг: «при скроле отмечается время, редактировать профиль не открывается, время на минуту расходится» | По умолчанию `'day'` на `<=768px`, touch-арбитраж скролла (свайп не открывает быстрое создание), исправлен профиль, убран overflow. | **PASS** (`profile_no_overflow`, `schedule_no_overflow`, `default_day_view`, `swipe_did_not_trigger_composer`) |
| **T01** | Назначение урока | ОК | Усилен выбором предмета при мультипредметности + защитой от дублирования кликом. | **PASS** |
| **T02** | Назначение с сетки | Замечание: «15–360 мин» | Проверена согласованность длительности 15–360 мин в студии и быстром создании. | **PASS** |
| **T03** | Детали урока | ОК | Сохранение темы, заметок и причины с обновлением инспектора. | **PASS** |
| **T04** | Перенос мышью | Баг: «нет возможности просмотреть историю изменений переноса урока» | В `get_lesson_details_api` добавлены `created_at`, `is_rescheduled`, `schedule_history` (с синхронным аудитом), в Инспекторе — блок истории. | **PASS** (`test_timespace_phase6_recovery.py` + E2E) |
| **T05** | Перенос через форму и resize | Баг: «после 21:00 отображается не так, растяжение 15–360» | Поправлено позиционирование и нижняя зона до `23:59`; валидация 15–360 мин. | **PASS** |
| **T06** | Конфликт и 23:00–00:00 | Баг: «нет возможности поставить с 23:00 до 00:00 через расписание» | Клик по низу сетки корректно ограничивается в `[startHr*60, endHr*60 - 15]`, поддерживаются слоты `23:00–00:00`. | **PASS** |
| **T07** | Отмена и освобождение времени | Баг: «отменённый урок мешает при вкл слоях (лежит под уроком)» | Отменённые уроки участвуют в `layoutTimedBlocks` рядом с активными (side-by-side) и содержат кнопку удаления/восстановления. | **PASS** (`cancelled_card_visible_side_by_side: true`) |
| **T08** | Восстановление и удаление | ОК + инцидент при удалении `Артём Соколов (QA)` (`500` на зависимостях) | `_purge_lessons_dependencies` дополнен очисткой `LessonAttachment`, `LessonParticipantBan`, `lesson_skills`. | **PASS** (`test_delete_lesson_purges_attachments_bans_and_skills`) |
| **T09** | Найти окно | Замечание по длительности 15–360 | Проверена фильтрация по длительности и доступности. | **PASS** |
| **T10–T11** | Перестройка недели / Перестройка | ОК + пожелание скрыть лишние элементы | Добавлен root-класс `is-planning-mode` и деликатное затемнение посторонних элементов в режиме Перестройки. | **PASS** |
| **T12–T15** | Серии: создание, изменение, исключения, пауза/возобновление | Баг (`image4.png`): «старая серия не удаляется, измененная ложится поверх», «не переносится на след. недели» | `update_series_from_date` деактивирует `old_slot` (`is_active=False`), исключая дубли и наслоения; улучшен UI редактора серий. | **PASS** (`test_recurring_update_future_deactivates_old_slot_without_duplicates` + E2E `series_studio_loaded`) |
| **T16–T17** | Рабочий график и перерывы | ОК | Сохранён без регрессий; Creator parity сохранена. | **PASS** (`test_timespace_creator_parity.py`) |
| **T18** | Отпуск и исключения | Баг (`image5.png`): «кнопка не полностью раскрылась, удаление отпуска перекрыло окно» | Устранён рекурсивный `showModal()` в `openAvailabilityStudio('exceptions')`, добавлены быстрые чипы причин (`Отпуск`, `Больничный`, `Праздники`, `Методический день`), исправлен timezone-конфликт проверки. | **PASS** (`test_availability_exception_uses_user_timezone_and_multi_subject_lessons` + `teacher_availability_modal.png`) |
| **T19–T21** | Фокус, Нагрузка, Ученики и ДЗ | ОК + запрос сортировки А–Я и фильтра | Добавлена сортировка учеников А–Я (русская локаль), отображение нескольких предметов (`Информатика / Математика`), обязательный выбор предмета. | **PASS** (`students_dock_multi_subject_sort`) |
| **P01** | Календари | Баг: «не меняет цвет в расписании, только в боковом меню» | `PATCH /api/timespace/calendars/<id>` распространяет новый `color_token` на события/серии календаря; read model наследует цвет календаря (`COLOR_HEX_MAP`). | **PASS** (`test_personal_calendar_color_propagation_duplicate_and_task_block_cascade`) |
| **P02** | Личное событие | Предложение: автоподстройка окончания и шаблоны | Добавлены единая палитра + режим «Календ.» (наследование цвета). | **PASS** |
| **P03** | Перенос и дублирование | ОК + «дублирование на следующую неделю» | Backend `duplicate_event` и Инспектор поддерживают `0`, `+1 д`, `+7 д` и произвольную дату. | **PASS** (`test_timespace_phase6_recovery.py`) |
| **P04** | Весь день и повторение | Баг: «не повторяется, нет возможности выставить "до"» | В `openPersonalComposer` добавлен date-picker поля «до» (`until`) для повторений; события «Весь день» отображаются во всех видах. | **PASS** |
| **P05** | Дела без даты | ОК | Сохранён без регрессий. | **PASS** |
| **P06–P07** | Планирование задачи, чек-лист и Корзина | Баг: «возвращается в расписание», «можно менять чек-лист после удаления», «нет задач в расписании» | Синхронизация `revision` после PATCH задачи, блокировка редактирования удалённых, каскадный soft-delete и restore `PlannedTaskBlock` вместе с `PersonalTask`. | **PASS** (`test_timespace_phase6_recovery.py` + `student_desktop`) |
| **P08** | Подготовка и ритм | Н/П: «отсутствует кнопка у ученика» | Добавлен пункт «Сессия подготовки» в меню создания Student TimeSpace и учёт в Ритме. | **PASS** |
| **R01–R05** | Напоминания, отложение и Тихие часы | Баг: «не читаются/не удаляются», «время не подстраивается при переносе», «отложенное не срабатывает», «нет кнопки Тихих часов» | Разделены «Сработавшие уведомления» и «Настроенные напоминания» со скроллом, добавлено меню Snooze (`+10м/+30м/+1ч/Время`), переключ Тихих часов (`C/До`), синхронизация outbox при переносах, исправлена доставка отложенных (`is_snoozed` + `target_due` в `reminder_engine.py`). | **PASS** (`test_reschedule_records_history_reasons_and_syncs_snoozed_reminders`, `test_snoozed_reminder_actually_delivers_when_due`, `test_timespace_reminders.py`) |
| **J01–J03, J05–J06** | Совместные проверки и вход в комнату без 404 | ОК | Сохранены полностью (`test_timespace_v5_3_room_and_lifecycle.py`). | **PASS** |
| **J04** | Жизненный цикл урока | Баг рисования на доске урока (сам цикл урока ОК) | Отдельно зарегистрирован в [`LESSON_ROOM_CANVAS_DEFECT.md`](file:///mnt/LinuxData/agent-tmp/antigravity/phase6_624f991a/rc_wt/docs/timespace/qa/LESSON_ROOM_CANVAS_DEFECT.md). Lesson Room не менялся по правилам scope. | **OUT OF SCOPE (DOCUMENTED)** |
| **F01–F04** | Профиль, ДЗ, долгая работа, повторный вход | Баги `F01` (кнопки профиля) и `F03` (сброс прокрутки) | Оба бага устранены (`e7d93303`, `47a7e3df`); `F02`/`F04` стабильны. | **PASS** |
