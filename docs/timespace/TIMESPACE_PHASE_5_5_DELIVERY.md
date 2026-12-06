# BooStudy TimeSpace — Отчёт этапа Phase V.5 (Regression Recovery & Product Completeness)

**Статус этапа:** Локальная QA-верификация пройдена (`Teacher TimeSpace Pro` + `Student TimeSpace V4`). Требуется финальная ручная приёмка владельцем по [TIMESPACE_OWNER_MANUAL_ACCEPTANCE.md](qa/TIMESPACE_OWNER_MANUAL_ACCEPTANCE.md).

---

## 1. Реестр устранимых дефектов и завершённых сценариев

### А. Регрессии модальных окон, выпадающих списков и прокрутки (P0)
- **Корень проблемы в Phase V.4:** элементы `[popover="manual"]` для кастомных `<select>`, Time Picker, Date Picker и меню оставались в DOM-дереве родителя вне открытого `<dialog open>`. В Chromium top-layer открытый модальный `<dialog>` переводит остальной документ в состояние `inert`, из-за чего списки поверх модалки переставали реагировать на наведение (`hover`), прокрутку колесом мыши и клики.
- **Исправление (`static/js/teacher-timespace-v5.js`, `static/js/student-timespace-v4.js`):**
  - При открытии поповера внутри `dialog[open]` (`anchorEl.closest('dialog[open]')`) поповер временно переносится внутрь открытого диалога перед `showPopover()` и возвращается в исходный контейнер при закрытии.
  - Восстановлена навигация с клавиатуры (`ArrowUp` / `ArrowDown` / `Enter` / `Esc`) на кастомных селектах.
  - Добавлен `MutationObserver` (`syncModalScrollLock` у преподавателя, `syncStudentModalScrollLock` у ученика) + обработчик `wheel` (`passive: false`): при открытом `<dialog>` прокрутка страницы и сетки за модалкой заблокирована (`ttp-modal-open` / `ts4-modal-open`), при этом внутренние области диалога и списки выбора прокручиваются свободно.

### Б. Визуальное восстановление и плотность интерфейса
- **Правки CSS/шаблонов (`static/css/teacher-timespace-v5.css`, `static/css/student-timespace-v4.css`, `templates/sandbox/teacher_timespace_v5.html`, `templates/sandbox/student_timespace_v4.html`):**
  - Убраны тяжёлые «выпуклые» многослойные градиенты и вдавленные внутренние тени у `.ttp-btn--primary`, `.ts4-btn--primary`, опасных кнопок и сегментных переключателей.
  - Усилены визуальные отклики (`hover` / `focus`) у `.ttp-menu-item`, `.ts4-menu-item`, `.ttp-select-trigger`, `.ts4-select-trigger` с аккуратным левым акцентом и подсветкой.
  - Исправлена вёрстка `.ttp-dialog-head` / `.ttp-dialog--compact .ttp-dialog-head`, чтобы кнопка закрытия `×` всегда фиксировалась справа сверху даже при переносе заголовка на две строки.
  - Исправлен перенос в `.ttp-canvas-bar` и обрезка `.ttp-tz-chip` (`ellipsis`), чтобы кнопка «Найти окно» не наезжала на сводку нагрузки (`N ур.`) и часовой пояс.
  - Версии статических ресурсов обновлены до `?v=5.5.0` (Teacher) и `?v=24` (Student).

### В. Гибкий ввод времени (`ЧЧ:ММ`) и связанный пересчёт длительности
- В обоих интерфейсах жёсткая сетка кнопок по 15 минут заменена на компактный Time Picker с ручным вводом `ЧЧ:ММ` (`Enter` подтверждает, `Esc` закрывает, проверка формата через `aria-invalid`), отдельными прокручиваемыми колонками `Часы (00–23)` и `Минуты (00–59)` с автоцентровкой на текущем значении и быстрыми пресетами (`+duration`).
- Связанный выбор `Начало` → `Конец` сохраняет текущую длительность (у преподавателя поддержана произвольная длительность `15..360` мин, у ученика — в `QuickComposer`, `openEventModal` и `openStudyModal`).

### Г. Завершение рабочих сценариев (Backend + UI)
1. **Полноценный редактор и пауза регулярных серий (`app/schedule/recurrence_service.py`, `app/schedule/routes.py`, `static/js/teacher-timespace-v5.js`):**
   - Бэкенд поддерживает `reschedule_recurring_instance` с необязательным `reason`, `update_series_from_date` (`end_date`, `clear_end_date`, проверка дня недели `0..6` и длительности `15..360`), `update_whole_series` (`new_weekday`, `end_date`, `clear_end_date`, пересчёт `slot_origin_date` и `recurrence_key`, предпроверка пересечений преподавателя и ученика до мутации), а `/schedule/recurring/list` возвращает `future_planned_count` и `exceptions`.
   - В интерфейсе `openSeriesManager` встроен полноценный «Редактор серии» (день недели, время старта, вычисляемое время окончания, длительность, предмет, тема, `end_date` с очисткой и пояснением про 28-дневный горизонт, область `update-future` vs `update-series`, список исключений и детализация конфликтов `409`) + диалог «Приостановить» с двумя явными режимами (`stop_generation_only` vs `cancel_future_lessons` + причина) и «Возобновить».
2. **Полный редактор напоминаний для преподавателя и ученика (`teacher-timespace-v5.js`, `student-timespace-v4.js`):**
   - Преподаватель: `openPersonalComposer('reminder', ...)` с человекочитаемым отображением цели, созданием и `PATCH`-редактированием с `revision`, относительными пресетами и произвольным интервалом (минуты/часы/дни) или абсолютным временем, живым предпросмотром `«Напомним: ...»` и действиями в Инспекторе и Центре уведомлений.
   - Ученик: `openReminderModal` интегрирован в `QuickPeek`, `openEventModal`, `renderNotifHub` и `QuickComposer`; нативный `<input type="date">` в повторах событий заменён на кастомный `openDatePopover` с очисткой.
3. **Причины отмены и переноса + фильтрация отменённых уроков:**
   - Бэкенд сохраняет `reason` (до `255` символов) в `AuditLog` / `RecurringSlotException`, возвращает `schedule_history`, `last_cancel_reason`, `last_reschedule_reason` через `get_lesson_details_api`, а при восстановлении `cancelled -> planned` проверяет занятость преподавателя и ученика (`409`).
   - В интерфейсе отменённые уроки скрыты по умолчанию у преподавателя и ученика (`state.showCancelled` / `Показывать отменённые` в блоке «Слои» преподавателя), не сжимают соседние карточки в `layoutTimedBlocks`, в `refreshAllData()` сбрасывается `_detailsFetched: false` для загрузки свежей причины, добавлены диалог отмены (`cancelLessonWithConfirm`), причина переноса и кнопки «Вернуть в план» / «Удалить».
4. **Интерактивный конструктор рабочих часов (`openAvailabilityStudio`):**
   - Перемещение существующих интервалов по вертикали и между днями недели, верхняя и нижняя ручки изменения размера, встроенный точный редактор интервала по клику (селект дня недели, `openTimePicker`, подпись, копирование на `Пн–Пт`), стек `Undo/Redo` черновиков (`draftUndo`, `draftRedo`), сброс и баннер предупреждения о пересечении с существующими уроками.

---

## 2. Выполненные проверки

| Проверка | Область | Результат |
| :--- | :--- | :--- |
| `node --check` (`teacher-timespace-v5.js`, `student-timespace-v4.js`) | Синтаксис клиентского JS | Exit `0` |
| `venv/bin/python -m py_compile` (`app/schedule/recurrence_service.py`, `app/schedule/routes.py`) | Синтаксис бэкенда расписания | Exit `0` |
| `scripts/run_timespace_safe_tests.sh` | Безопасные модульные тесты TimeSpace | Exit `0` |
| `pytest tests/v2/test_timespace_personal.py tests/v2/test_timespace_v5_3_room_and_lifecycle.py` | Personal TimeSpace + жизненный цикл урока и `/lesson/<id>/room` | `12 passed` |
| Изолированный PostgreSQL (`/tmp/pg_socket`, порт `54331`/`54329`, `db.metadata.create_all()`) | `tests/v2/test_postgresql_concurrency_sprint2_3_1.py` + `tests/v2/test_timespace_postgresql.py` | `10 passed` |
| `venv/bin/python scripts/verify_phase5_5.py` (Chromium Playwright) | 12 сквозных сценариев Teacher + Student, desktop + mobile 390×844 | `passed=12, failed=0, console_errors=0, page_errors=0, http_5xx=0` |
| Визуальная проверка скриншотов (`screenshots/timespace_phase5_5/01..20.png`) | Вёрстка, наложения, hover, модальные диалоги, 9 видео + `trace.zip` | Все ключевые кадры проверены визуально |
| Изолированный Redis (`:6399`) + Celery Worker (`app.tasks.timespace_reminders.process_reminders_task`) | Доставка просроченного `ReminderSchedule` и идемпотентность повторного прогона | `pass1`: `sent=1`, `pass2`: `sent=0`, `sent_deliveries=1`, создано `UserNotification` (`Напоминание: Smoke Celery Reminder`); воркер и Redis остановлены |

---

## 3. Известные ограничения и честные оговорки

- **Скрипт `scripts/run_timespace_postgres_tests.sh` без правки не проходит этап Alembic:** из-за предсуществующей коллизии миграции `20261205_video_learning.py` (`DuplicateTable: video_learning_courses` после `db.create_all()`). Сами PostgreSQL-тесты (`test_postgresql_concurrency_sprint2_3_1.py` и `test_timespace_postgresql.py`) пройдены на изолированном инстансе PostgreSQL (`10 passed`).
- **Постоянный Celery Beat и реальный Telegram Bot на QA-стенде отключены** (`BOOSTUDY_ENABLE_CELERY_WORKERS=0`): для локального стенда проверка Celery выполнялась отдельным изолированным запуском Redis + Worker на временной БД, а отправка в Telegram вне production-конфигурации не запускалась.
- Финальный статус приёмки зависит от ручной проверки интерфейса владельцем.
