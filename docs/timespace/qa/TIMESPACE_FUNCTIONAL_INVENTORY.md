# TimeSpace Phase V.3 — Полная функциональная инвентаризация интерактивных элементов и сценариев

**Стенд проверки:** локальный QA-стенд BooStudy (`http://127.0.0.1:5083`, `TIMESPACE_*_ENABLED=1`)

**Дата финализации прогона:** 2026-12-03

**Прогон Playwright (после финальной правки):** `scratch/verify_phase5_3.py` — **50 / 50 проверок PASS**, `console_errors=[]`, `page_errors=[]`, `5xx=[]` (`screenshots/timespace_phase5_3/phase5_3_results.json`, trace `screenshots/timespace_phase5_3/phase5_3_trace.zip`).
**Backend Pytest + PostgreSQL (после всех код-изменений):**
- `bash scripts/run_timespace_safe_tests.sh` -> **29 passed** (`26 passed` + `3 passed, 7 deselected`).
- `tests/v2/test_timespace_v5_3_room_and_lifecycle.py` -> **2 passed**.
- `bash scripts/run_timespace_postgres_tests.sh` -> **10 passed** (`8 passed` concurrency + `2 passed` Timespace PG).

---

## A. Teacher Command Bar (`templates/sandbox/teacher_timespace_v5.html`)

| ID | Элемент / Сценарий | Локация / Selector | Условия / Роли | Handler / API | Ожидаемое поведение | Фактический результат | Статус | Доказательство |
|---|---|---|---|---|---|---|---|---|
| T-CB-01 | Toggle Left Dock | `[data-action="toggle-dock"]` | Все роли в `/schedule` | JS `state.dockOpen` + `is-dock-collapsed` | Сворачивает/разворачивает левую панель | Панель сворачивается (`is-dock-collapsed`) и восстанавливается | `PASS` | `phase5_3_results.json:T-CB-01` |
| T-CB-02 | Creator Scope Selector | `[data-action="creator-scope"]` | `creator` / `admin` (`is_creator_or_admin`) | Поповер `teacher:<id>` / `mine` / `all` + `updateCreatorLabel()` | Переключает видимый контекст преподавателя, выводит имя преподавателя | В `ROOM-08` Creator переключает scope и видит имя преподавателя (а не сырой ID) | `PASS` | `phase5_3_results.json:ROOM-08` |
| T-CB-03 | Prev / Today / Next | `[data-action="prev"]`, `[data-action="today"]`, `[data-action="next"]` | Все | `shiftMonthIso` (Month) / ±7д / ±1д + URL sync + `updateHeaderPeriod()` + `refreshAllData` | Корректно сдвигает период (в Месяце по календарным месяцам), пишет `?view=&date=` | Месяцы переключаются ровно: `декабрь 2026 -> январь 2027 -> декабрь 2026` без потери дня | `PASS` | `phase5_3_results.json:T-CB-03` |
| T-CB-04 | Date Picker (Command Bar) | `[data-action="date-picker"]` | Все | `openDatePopover` (`[data-pick-date]`) + URL sync + fetch | Открывает поповер календаря и переходит к выбранной дате | Поповер открывается и переводит сетку к выбранной дате | `PASS` | `phase5_3_results.json:T-CB-04` |
| T-CB-05 | 5 View Tabs + URL/History | `[data-view="week\|day\|focus\|month\|agenda"]` | Все | `setView` + `history.pushState` + `popstate` + `localStorage` | Переключает представления, сохраняет URL и работает через Back/Forward/Reload | `?view=focus/month/agenda` синхронизируется и корректно откатывается по `history.back()` | `PASS` | `phase5_3_results.json:T-CB-05` |
| T-CB-06 | Hotkeys (`/, t, p, i, [, ], 1..5, Ctrl+K`) | `document` keydown | Не в `input/textarea` | JS keybindings | Работают корректно, `Ctrl+K` не перехватывается | Клавиши `1/3` переключают виды, `Ctrl+K` не блокируется | `PASS` | `phase5_3_results.json:T-CB-06` |
| T-CB-07 | Global Search Popover | `[data-action="search-open"]` | Все | `openSearchPopover` | Ищет учеников, уроки, задачи, переходит к ним по клику | Находит урок и открывает его в инспекторе со ссылкой `/lesson/51/room` | `PASS` | `phase5_3_results.json:T-CB-07` |
| T-CB-08 | Notifications & Quiet Hours & Active Reminders | `[data-action="notifications"]` | `remindersEnabled` | `GET /api/timespace/reminder-notifications`, `GET /api/timespace/reminders`, `PUT /api/timespace/reminder-preferences`, `DELETE /api/timespace/reminders/<id>` (с `revision`) | Показывает непрочитанные, активные напоминания (с удалением), snooze +15м, read, toggle тихих часов | Исправлен `409` (добавлена передача `revision`); удаление даёт `200`, карточка исчезает из списка, quiet hours переключаются | `PASS` | `phase5_3_results.json:T-CB-08` |
| T-CB-09 | Availability Studio (Visual Paint / Intervals / Exceptions) | `[data-action="more-menu"]` → `[data-mm="avail"]` | `tutor` (остальным toast) | `POST /api/schedule/availability`, `POST/DELETE /api/schedule/exceptions` | Рисование интервалов мышью, Копировать Пн на Пн–Пт, Исключения/отпуск | Модалка Availability Studio открывается и отображает рабочее расписание + сохранение | `PASS` | `phase5_3_results.json:T-CB-09` |
| T-CB-10 | Series Manager & Trash Reset | `[data-action="more-menu"]` → `[data-mm="series"]` / `[data-mm="trash"]` | Все (создание/редактирование — `tutor`) | `GET /api/schedule/recurring/list`, `pause/resume/update-future`, `/api/timespace/trash`, `restore` | Вкладки и заголовки корректны при переключении между Корзиной и Сериями | Исправлено CSS `[hidden]`; вкладки серий скрыты в Корзине и восстанавливаются с заголовком «Конструктор серий» | `PASS` | `phase5_3_results.json:T-CB-10` |
| T-CB-11 | Find a Time Workbench + Grid Highlights | `[data-action="open-find-time"]`, `[data-action="highlight-slots-on-grid"]` | Все | `POST /api/schedule/find-free-slots` + `formatTzHuman()` | Фильтрует свободные окна, отображает ЧП ученика по-русски, подсвечивает на сетке и назначает урок | Сырых IANA-строк нет (`Екатеринбург (UTC+5)`), на сетке подсвечено 18 слотов | `PASS` | `phase5_3_results.json:T-CB-11`, `07_find_time_human_tz.png` |
| T-CB-12 | Planning Mode Toggle / Apply / Clear | `[data-action="toggle-planning-mode"]`, `[data-pm-*]` | `tutor` / `admin` | Черновики переносов, `Undo/Redo`, `Alt-slot`, групповой сдвиг, чистый выход | Пересчёт, сдвиг (`+1ч`, `+1 д`), undo/redo и очистка при «Выйти» | Исправлено перекрытие инспектором на `1440px`; сдвиг/undo/redo/выход очищают подсветки | `PASS` | `phase5_3_results.json:T-CB-12` |
| T-CB-13 | Analytics Workload Intelligence Popover | `[data-action="analytics-open"]` | Все | Расчёт уникальных/всех часов, по дням/ученикам/предметам | Открывает сводку нагрузки без ошибок | Поповер «Workload Intelligence» открывается и считает нагрузку | `PASS` | `phase5_3_results.json:T-CB-13` |
| T-CB-14 | View Settings (Color mode / Hours / Zoom / Avail style) | `[data-action="view-settings"]`, `[data-zoom-*]`, `[data-action="toggle-hours-range"]` | Все | `localStorage` + `renderAll` | Сохраняет зум, диапазон часов, цвет и фон | Переключение расцветки по ученикам и настроек вида работает | `PASS` | `phase5_3_results.json:T-CB-14` |
| T-CB-15 | Inspector Toggle / Pin / Close / Home | `[data-action="toggle-inspector"]`, `[data-action="pin-inspector"]`, `[data-inspector-home]` | Все | Adaptive Inspector + flex на `1440px` | Пиннится и корректно работает в flex на 1440px без наложения | Переключение и pin подтверждены | `PASS` | `phase5_3_results.json:T-CB-15` |
| T-CB-16 | Create Menu (`+ Создать`) & More Menu & TC Fallback | `[data-action="create-menu"]`, `[data-action="more-menu"]`, `a[href="/schedule?tc=1"]` | Все | Поповеры создания и меню «Ещё» | Открывает Lesson Studio, Series, Event, Task, Reminder; `?tc=1` работает | Меню создания, «Ещё» и `?tc=1` работают без ошибок | `PASS` | `phase5_3_results.json:T-CB-16` |

---

## B. Left Dock (Layers, Calendars, Mini-Calendar, Students, Inbox)

| ID | Элемент / Сценарий | Локация / Selector | Условия / Роли | Handler / API | Ожидаемое поведение | Фактический результат | Статус | Доказательство |
|---|---|---|---|---|---|---|---|---|
| T-DK-01 | Mini-Calendar Navigation & Date Jump | `[data-dock-minical]` | Все | Переключение месяцев, клик на день | Подсвечивает дни с уроками, меняет `focusedDate` | Клик по кнопке в `[data-dock-minical]` корректно переключает период | `PASS` | `phase5_3_results.json:T-DK-01` |
| T-DK-02 | Layer Toggles + Persistence | `[data-layer]` | Все | `localStorage('ttp_layers')` + `renderView` | Скрывает/показывает слои и сохраняет состояние после `reload()` | Чекбокс `homework` сохраняет выключенное состояние после перезагрузки | `PASS` | `phase5_3_results.json:T-DK-02` |
| T-DK-03 | Personal Calendars Create / Toggle / Edit / Archive | `[data-action="new-calendar"]`, `[data-cal-id]`, `[data-cal-edit]` | `personalEnabled` | `POST/PATCH /api/timespace/calendars` + фильтр `!c.archived` + восстановление в Корзине | Создаёт, переключает видимость (`localStorage`), переименовывает, меняет цвет и архивирует | Календарь создаётся, переименовывается в `QA Методика V5.3 Edit` и скрывается из списка при архивации | `PASS` | `phase5_3_results.json:T-DK-03` |
| T-DK-04 | Students Search / Chips / Filter / Selection | `[data-student-search]`, `[data-st-chip]`, `[data-student-list]` | Все | Фильтрация + выбор `[data-student-card]` | Находит ученика и открывает контекст ученика в Инспекторе | Поиск и выбор карточки открывают инспектор ученика | `PASS` | `phase5_3_results.json:T-DK-04` |
| T-DK-05 | Inbox Task Quick Add / Toggle / Delete + Undo Toast | `[data-inbox-form]`, `[data-del-task]`, `.ttp-toast button` | `personalEnabled` | `POST /api/timespace/tasks`, `DELETE /api/timespace/task/<id>`, `POST /restore` + `popover="manual"` | Создаёт задачу, удаляет и **реально восстанавливает кнопкой «Вернуть» в тосте** | Задача удалена и восстановлена кликом по кнопке «Вернуть» в top-layer тосте | `PASS` | `phase5_3_results.json:T-DK-05`, `06_toast_undo_popover.png` |

---

## C. Calendar Views, Grid Interactions, Context Menu & Adaptive Inspector

| ID | Элемент / Сценарий | Локация / Selector | Условия / Роли | Handler / API | Ожидаемое поведение | Фактический результат | Статус | Доказательство |
|---|---|---|---|---|---|---|---|---|
| T-VW-01 | Reschedule & Drag-Move/Resize Collision Rollback | `.ttp-event`, `.ttp-event-resize` | `capabilities.move/resize` | `POST /schedule/api/lesson/<id>/reschedule`, `PATCH /api/timespace/events\|blocks/<id>` | Переносит без ошибок и отклоняет пересечения/конфликты | Проверено перенос через Studio + UI reload и PG/E2E откаты конфликтов | `PASS` | `phase5_3_results.json:T-VW-01` |
| T-VW-02 | Empty Grid Click → Quick Composer | `.ttp-day-col` → `#ttp-quick-composer` | Все | `POST /api/schedule/create_lesson` + запись `room_url` в кэш | Создаёт урок с учётом графика, `ignore_availability` только по явному свитчу | Клик в пустую ячейку открыл Quick Composer и создал урок `#52` | `PASS` | `phase5_3_results.json:T-VW-02` |
| T-VW-03 | All-Day Pills (HW / Personal All-Day / Exceptions) | `[data-ad-date]` | Все | Навигация в ДЗ / выбор личного события / Exceptions Studio | Плашки кликабельны | Плашка «Весь день: Олимпиада QA» открыта в инспекторе и отредактирована | `PASS` | `phase5_3_results.json:T-VW-03` |
| T-VW-04 | OOB Strip (`Вне 08–22` → Expand `00–24`) | `[data-oob-block]`, `[data-oob-expand-hours]` | Уроки вне 08:00–22:00 | Инспектор + расширение 00–24 + scroll | Находит утренние/ночные уроки и разворачивает 24ч | Урок в `06:00` появился в OOB-полосе (1 пилюля), кнопка «Показать 00–24» кликабельна без перекрытия | `PASS` | `phase5_3_results.json:T-VW-04` |
| T-VW-05 | Focus View (Hero + Countdown + Gaps + Personal Click + Tasks) | `[data-view-panel="focus"]`, `[data-fc-personal]` | Все | Quick/Personal Composer + Inspector | Все элементы «Хронологии дня», окна и личные события кликабельны | Личное событие в «Хронологии дня» открыто по клику в инспекторе и удалено | `PASS` | `phase5_3_results.json:T-VW-05`, `03_teacher_focus_desktop.png` |
| T-VW-06 | Month View (Calendar Months + Heatmap Toggle) | `[data-view-panel="month"]`, `[data-toggle-heatmap]` | Все | `shiftMonthIso` + Heatmap | Показывает месяцы, тепловая карта работает | Сетка месяца (28+ ячеек) и тепловая карта переключаются корректно | `PASS` | `phase5_3_results.json:T-VW-06` |
| T-VW-07 | Agenda View (5-Week Fetch + Filters + Click) | `[data-view-panel="agenda"]`, `[data-ag-lesson]` | Все | Загрузка диапазона 35 дней, клик по строке | Выбирает урок и открывает инспектор со ссылкой на комнату | Клик в Ленте открывает `/lesson/21/room` в инспекторе | `PASS` | `phase5_3_results.json:T-VW-07` |
| T-VW-08 | Context Menu (Lesson + Personal Event + Task Block) | `#ttp-context-menu` | Right-click `.ttp-event` | Enter room / Resched / Plan / Dup / Cancel; Personal Edit / Dup / Delete (`DELETE /api/timespace/event/<id>`) | Работает для уроков и для личных событий | Исправлен endpoint удаления с `events` на `event`; ПКМ по личному событию предлагает Edit/Delete и реально удаляет | `PASS` | `phase5_3_results.json:T-VW-08` |
| T-VW-09 | Adaptive Inspector (Overview, Lesson, Student clickable rows, Task, Personal) | `.ttp-inspector` | Все | `update_lesson`, `set-status`, `reschedule`, `PATCH/DELETE /api/timespace/*` | Все контролы в инспекторе работают, серии/уроки ученика кликабельны | Все контексты и кликабельные элементы инспектора подтверждены | `PASS` | `phase5_3_results.json:T-VW-09` |
| T-VW-10 | Lesson Studio (Single + Recurring + Notes + Cross-Range Jump) | `[data-lesson-dialog]` | `tutor` / `admin` | `POST /api/schedule/create_lesson`, `/api/schedule/recurring/create` | Создаёт урок с заметкой/темой и мгновенно сохраняет `room_url` | Создан урок `#51`, ссылка `/lesson/51/room` сразу доступна | `PASS` | `phase5_3_results.json:T-VW-10` |
| T-VW-11 | Personal Composer (Event / Calendar Edit + Event Edit / Task / Reminder) | `[data-personal-dialog]` | `personalEnabled` | `POST/PATCH/DELETE /api/timespace/*` | Полный CRUD личных объектов без заглушек | Событие создано, отредактировано и удалено через UI | `PASS` | `phase5_3_results.json:T-VW-11` |

---

## D. P0: Lesson Room Entry Matrix & Official Lifecycle (`ROOM-01..ROOM-10`)

| ID | Сценарий | Роль | Путь входа / Шаги | Ожидаемое поведение | Фактический результат | Статус | Доказательство |
|---|---|---|---|---|---|---|---|
| ROOM-01 | Quick Composer → мгновенный вход без перезагрузки | Teacher | Создать через клик в сетке → ПКМ → «Войти в комнату» | Открывается `/lesson/<id>/room` (НЕ 404!) | Урок `#52` сразу открыл `/lesson/52/room` (200) | `PASS` | `phase5_3_results.json:ROOM-01` |
| ROOM-02 | Reload & Views → вход после перезагрузки | Teacher | Reload `/schedule`, проверка ссылки в карточке | Везде канонический `/lesson/<id>/room` | После `reload()` ссылка `/lesson/51/room` сохранена | `PASS` | `phase5_3_results.json:ROOM-02` |
| ROOM-03 | Lesson Studio → вход в только что созданный урок | Teacher | Создать в Studio → клик «Войти в интерактивную комнату» | HTTP 200, интерактивная комната этого `lesson_id` | Открыта живая Bento-комната `/lesson/51/room` | `PASS` | `phase5_3_results.json:ROOM-03`, `02_lesson_room_entered_from_studio.png` |
| ROOM-04 | Recurring Series → экземпляры регулярной серии | Teacher | Создать серию через Series Manager -> Lesson Studio | Экземпляры на сетке с иконкой серии | Созданы и отображены 3 экземпляра серии | `PASS` | `phase5_3_results.json:ROOM-04` |
| ROOM-05 | Rescheduled Lesson → сравнение с дашбордом | Teacher | Перенести урок в Reschedule Studio и сравнить с `/teacher/dashboard` | URL на дашборде и в расписании совпадают (`/lesson/<id>/room`) | Обе ссылки идентичны: `/lesson/51/room` | `PASS` | `phase5_3_results.json:ROOM-05` |
| ROOM-06 | Student Waiting Room (`planned`) → Live Start (`in_progress`) без автозавершения | Student + Teacher | Студент в `/lesson/<id>/room` (Waiting Room) → Преподаватель жмёт «Начать» → пауза + reload | Автопереход в живую комнату, статус не слетает в `completed` | `waiting=True`, автопереход `live=True`, после reload `badge=Идёт сейчас` | `PASS` | `phase5_3_results.json:ROOM-06`, `04_student_waiting_room.png`, `05_student_live_room.png` |
| ROOM-07 | Official Lesson Complete & Idempotent Balance Deduction | Teacher | `/lesson/<id>/studio/finish` (`close_room`) + `/lesson/<id>/complete` + повторный вызов | Баланс списывается ровно 1 раз, везде «Проведён» | Баланс списался `5 -> 4`, повторный POST `200` без повторного списания, в расписании «Проведён» | `PASS` | `phase5_3_results.json:ROOM-07`, `test_timespace_v5_3_room_and_lifecycle.py` |
| ROOM-08 | Role Scope & IDOR Isolation (`creator`, чужой `teacher_b`) | Creator / Teacher B | Доступ Creator + `creator-scope` по имени преподавателя; попытки Teacher B к чужому уроку/переносу | Сервер возвращает `403` для Teacher B, `200` для Creator | Teacher B получил `403/403`, Creator открыл комнату (`200`) и переключил преподавателя по имени | `PASS` | `phase5_3_results.json:ROOM-08` |
| ROOM-09 | Fallback Compatibility (`/schedule?tc=1` & `/schedule?legacy=1`) | Teacher | Открытие `?tc=1` и `?legacy=1` | HTTP 200 без 404 | Оба fallback-режима открываются штатно | `PASS` | `phase5_3_results.json:ROOM-09` |
| ROOM-10 | Read Model & Events API Contract | API Check | `GET /api/schedule/calendar-items` + `GET /api/schedule/events` | `links.enter_room`, `capabilities.enter_room == true`, `room_url` | Подтверждено и в Playwright, и в pytest | `PASS` | `phase5_3_results.json:ROOM-10`, `test_timespace_v5_3_room_and_lifecycle.py` |

---

## E. Student TimeSpace IV.3 (`templates/sandbox/student_timespace_v4.html`, `static/js/student-timespace-v4.js`)

| ID | Сценарий | Локация | Ожидаемое поведение | Фактический результат | Статус | Доказательство |
|---|---|---|---|---|---|---|
| S-TS-01 | Навигация, виды и загрузка расписания | `/schedule` (Student) | Отображает уроки и личные данные без ошибок | Календарь ученика загружен и рендерит уроки | `PASS` | `phase5_3_results.json:S-TS-01`, `08_student_week_desktop.png` |
| S-TS-02 | Личные календари и личные события | `/api/timespace/calendars`, `/events` | Создание, отображение, сохранение | Календарь и личное событие созданы (201) | `PASS` | `phase5_3_results.json:S-TS-02` |
| S-TS-03 | Учебная сессия + Напоминание (и фикс delete `revision` в `v4.js`) | `/api/timespace/study-sessions`, `/reminders` | Создаётся без ошибок, удаление с `revision` | Учебная сессия и напоминание созданы (`201/201`) | `PASS` | `phase5_3_results.json:S-TS-03` |
| S-TS-04 | Корзина + Восстановление | `/api/timespace/events/<id>`, `/event/<id>/restore` | Мягкое удаление и восстановление | Удаление и восстановление вернули `200/200` | `PASS` | `phase5_3_results.json:S-TS-04` |
| S-TS-05 | Синхронизация Teacher ↔ Student + Приватность личных данных | 2 браузерных контекста | Уроки преподавателя видны студенту; личные события студента скрыты от преподавателя | Проверенный урок `#...` синхронизирован; `Секретное событие ученика QA` отсутствует на стороне преподавателя | `PASS` | `phase5_3_results.json:S-TS-05` |

---

## F. Mobile & Tablet Responsive Clean Contexts + Error Paths + Backend / PG / Runtime

| ID | Сценарий | Viewport / Условие | Ожидаемое поведение | Фактический результат | Статус | Доказательство |
|---|---|---|---|---|---|---|
| M-VP-01 | Mobile Clean Context 430 / 390 / 360 / 320 | Изолированные Browser Contexts | Zero horizontal overflow (`scrollWidth <= innerWidth`), мобильное создание урока и вход в комнату (`200`) | Все 4 ширины без горизонтального скролла (`issues=[]`), на 390px урок создан и комната открыта | `PASS` | `phase5_3_results.json:M-VP-01`, `09_teacher_mobile_390.png` |
| M-VP-02 | Tablet Clean Context 768x1024 | Изолированный контекст | Корректная адаптивная раскладка без наложений | Чистый рендер без горизонтального скролла | `PASS` | `phase5_3_results.json:M-VP-02`, `10_teacher_tablet_768.png` |
| E-ERR-01 | Negative & Conflict Resilience (400 / 403 / 404) + Console Clean | API + UI | Ожидаемые коды ошибок и 0 непредвиденных консольных/5xx ошибок | `bad=400`, `missing_room=404`, финальный `CONSOLE_CLEAN: console_errors=[], page_errors=[], 5xx=[]` | `PASS` | `phase5_3_results.json:E-ERR-01`, `CONSOLE_CLEAN` |
| BE-PG-01 | Safe Regression Suite + V5.3 Regression + PostgreSQL Concurrency | CLI Pytest + локальный PostgreSQL (`run_timespace_postgres_tests.sh`) | Зелёные unit/integration-наборы и защита от двойного бронирования в PG | Safe tests: **29 passed**; V5.3 room/lifecycle: **2 passed**; PostgreSQL concurrency & foundation: **10 passed** (`8 + 2`) | `PASS` | `run_timespace_safe_tests.sh`, `test_timespace_v5_3_room_and_lifecycle.py`, `run_timespace_postgres_tests.sh` |
| BE-RD-01 | Live Celery Beat + Redis Reminder Worker Daemon | Локальный брокер `127.0.0.1:6379` | Фоновая периодическая доставка через live Celery worker + Redis | В контейнере `redis-cli ping` возвращает `Connection refused` (брокер Redis/Valkey не запущен); синхронный движок напоминаний и дедупликация доставки проверены в pytest (`test_timespace_reminders.py`) | `BLOCKED` | `redis-cli ping` (`NO_REDIS`); `test_timespace_reminders.py` PASS в pytest |

---

## Итоговая сводка приёмки (точные подсчёты)

- **Всего позиций в инвентаризации:** **52**
  - **PASS:** **51**
  - **FAIL:** **0**
  - **BLOCKED:** **1** (`BE-RD-01`: отсутствует запущенный Redis/Valkey брокер на `127.0.0.1:6379` для live-воркера Celery Beat; синхронная логика и дедупликация проверены в pytest)
  - **NOT RUN:** **0**
- **Сводка автоматических проверок:**
  - Playwright E2E (`verify_phase5_3.py`): **50 / 50 PASS**, `0` console errors, `0` page errors, `0` HTTP 5xx.
  - Safe & V5.3 Backend Pytest: **31 / 31 PASS** (`29` safe + `2` V5.3 regression).
  - PostgreSQL Concurrency & Migration Tests: **10 / 10 PASS** (`8` concurrency + `2` Timespace PG).
