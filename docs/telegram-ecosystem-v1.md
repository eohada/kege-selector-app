# ORISTERA Telegram Ecosystem V1

## Baseline and scope

Work starts from the accepted R-A09.2 infrastructure branch, with the qualified Web revision `dde785e1` as the application baseline. The work is isolated on `codex/telegram-ecosystem-v1`. Tutor Core remains untouched. Production promotion requires owner acceptance through the Blue-Green runbook. The educational bot retains the single existing Poller and outbox. The technical bot and Operations Center are outside this work.

Исходный коммит ветки — `cfd5ff60`. Сравнение `app`, `core`, `migrations`, `static`, `templates` и `celery_app.py` с `dde785e1` показало единственное отличие в инфраструктурном `app/sandbox_worker_entrypoint.py`. Сохранена версия принятой инфраструктуры; остальные продуктовые файлы соответствуют принятому Web. С рабочим overlay Worker также сверены эти каталоги.

## TG-00 audit

The current implementation already has a V3 command and callback router, role resolution, individual screens, account linking, notification preferences, an outbox with retry and freshness checks, Celery scheduling, and a Mini App with signed Telegram initialization. The application read models use existing platform records. The existing Mini App is primarily read oriented. Its sensitive actions mostly open web pages. This baseline does not provide the requested full mobile workspace.

| Area | Existing implementation | Work needed |
| --- | --- | --- |
| Identity | `linking.py`, `link_api.py`, `v3/identity.py`, `mini_app.py` | Verify revocation and active accounts on each request, enforce object scope, add server sessions and replay controls. |
| Navigation | `v3/router.py`, `v3/ui.py`, role screens | Existing callbacks edit their message. Add durable navigation history, protect the active screen from old callbacks, and distinguish temporary cards from notifications. |
| Scheduling | `application.py`, `v3/screens/teacher.py`, schedule ownership and recurrence services | Existing read and cancellation flows. Add scoped calendar actions through the scheduling rules and test time zones and conflicts. |
| Homework | `application.py`, assignment routes and submission lifecycle service | Existing lists and review links. Add safe actions for supported tasks, drafts, review and publication, preserving the platform lifecycle. Complex tasks keep their platform workspace. |
| Parent | `FamilyTie`, `v3/screens/parent.py`, `application.py` | Confirmed links reference account IDs. Map to student records and enforce full, schedule and financial access separately. Keep private teacher notes out of parent views. |
| Finance | `Student.lessons_balance`, billing and subscription access services | Use existing balances and recorded payment information only. Do not expose payment mutation without the platform authorization and confirmation. |
| Notifications | `registry.py`, `event_policy.py`, `user_notify.py`, `delivery.py`, Celery tasks | Retain outbox, deduplication and retry. Map missing events and role preferences; check recipient scope and freshness at delivery. |
| Analytics | `application.py` role summaries, gradebook and platform statistics | Extend real scoped summaries and period comparisons. Report unavailable measurements explicitly. |
| Materials | lesson materials and theory routes | Reuse authorized platform sources and links. Add scoped mobile access where the platform supports it. |
| Mini App | `mini_app.py`, `templates/telegram/mini_app.html` | Existing signed requests and role tabs. Add verified sessions, complete role workflows, responsive navigation and secure handling of untrusted content. |
| Operations | R-A09.2 Blue-Green, Sandbox, Doctor and backup | Use the qualified release workflow and synthetic Sandbox accounts. Keep production unchanged until owner acceptance. |

### Role capability matrix at baseline

| Role | Available in the existing bot or Mini App | Gaps to implement or qualify |
| --- | --- | --- |
| Teacher | Today, schedule, students, homework lists, review queue, lesson cancellation | Calendar creation and rescheduling, task and material selection, review and publication, finance and personal reminders. |
| Student | Today, schedule, homework list and detail, progress, theory and notification preferences | Safe drafts, supported answer submission and attachments, results and personal planning. |
| Parent | Child list, schedule, homework summaries and digest | Correct account mapping and access levels, published results and permitted financial history. |
| Admin | User search, operational summaries, problems and notification inspection | Scoped administrative workflows, applications, moderation and audited actions. |
| Creator | Product counts, user search, reports and broadcasts | Real period comparisons, product metrics and scoped detail. Infrastructure operations remain in the technical system. |

The audit describes code paths, not product acceptance. Individual test results and remaining limitations are recorded as work is verified.

## Security findings and decisions

- The old assignment detail endpoint could return an unassigned item or a mismatched submission. Resolve the current role, permission and object scope before returning it.
- `FamilyTie.student_id` references `Users.id`, while lessons and submissions reference `Students.student_id`. Use the joined student record and enforce each link's access level.
- Only published results are visible to students and parents through these summaries. Parent views omit private feedback.
- Telegram initialization follows the [official validation procedure](https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app). Never authorize from `initDataUnsafe`.

## Delivery order

1. Close object scope and identity issues with synthetic cross-account tests.
2. Add durable bot navigation and a scoped Mini App session boundary.
3. Extend role services, supported commands, notification policy and deterministic digests using existing platform rules.
4. Build and verify the mobile interface, including direct links and Telegram BackButton behavior.
5. Exercise complete synthetic role journeys, concurrency and failure cases. Qualify an isolated Sandbox release and prepare rollback and owner handoff.

## Реализованные сценарии

| Роль | Рабочие сценарии | Проверка |
| --- | --- | --- |
| Преподаватель | Расписание, свободные окна, создание, перенос, отмена и повторение уроков; поиск ученика, карточка и личные заметки; подбор заданий из доступной базы, назначение, проверка и возврат работы; материалы, баланс занятий, личные задачи | Браузер: карточка ученика, расписание и отмена; backend: права на уроки, конструктор, сдача и проверка |
| Ученик | Расписание и комната урока, работа с заданиями, черновиками и вложениями, опубликованные результаты, прогресс, XP, достижения, теория, баланс и личные задачи | Браузер: сдача работы и публикация результата преподавателем; backend: версии черновиков, файлы и разграничение доступа |
| Родитель | Выбор подтверждённого ребёнка, расписание, доступные работы и опубликованные результаты, баланс, сводки | Браузер: выбор ребёнка по ссылке и запрет учебных данных при доступе только к расписанию; backend: уровни доступа и фильтрация приватных данных |
| Администратор | Поиск пользователей, обращения с подтверждением и причиной изменения, модерация задач, разрешённая история действий и показатели | Браузер: изменение статуса обращения; backend: полномочия, подтверждение и аудит |
| Создатель | Продуктовые показатели за период и детализация, доступные административные сценарии, сводки | Браузер: детализация регистраций и настройка сводки; backend: метрики и область доступа |

Бот открывает основные разделы и конкретные объекты в Mini App. Навигация хранит контекст, страницу и поиск в Redis; устаревшие кнопки проверяются повторно. Временная карточка скрывает только своё сообщение. Постоянные уведомления сохраняют отдельный статус. Сложные интерактивные задания открываются в рабочем пространстве платформы.

Уровни семейного доступа проверяются при чтении и перед доставкой. Приватные заметки преподавателя и внутренние комментарии родителю не передаются. Сводки включаются отдельно по роли и периоду; время учитывает часовой пояс и тихие часы. В настройках можно выбрать окна напоминаний об уроках (30 и 60 минут) и дедлайнах (24 и 1 час), изменить часы доставки и часовой пояс платформы. Для преподавателя и родителя дополнительные окна включаются явно. Тихие часы задаются в часах МСК по действующему контракту профиля. Перед доставкой повторно проверяются права, настройки и время события; перенос или отзыв доступа отменяет устаревшее напоминание. Повторная доставка ограничивается существующим outbox.

## Архитектура и ограничения

- `app/telegram/workspace.py` собирает данные платформы с проверкой роли и прав; `app/telegram/v3/screens/workspace.py` использует тот же слой для бота. `app/assignments/telegram_workflow.py` и `app/schedule/telegram_commands.py` вызывают общие сервисы платформы. Повторяемые команды защищены квитанциями в PostgreSQL.
- `app/telegram/sessions.py` хранит в Redis хеши отзываемых сессий; подписанные данные Telegram проверяются на сервере и обмениваются на сессию однократно. Роль и принадлежность объекта проверяются заново. Redis недоступен — новая сессия не выдаётся.
- `app/telegram/registry.py`, `delivery.py`, `digests.py` и `app/notifications/service.py` определяют события, доставку и сводки. Сводки строятся по данным платформы без внешней модели. Работают существующие Poller и Worker; второй Poller того же бота запрещён.
- Платформа хранит баланс и списания занятий. Отдельный полный платёжный журнал, история будущих платежей и модель заявок преподавателей в этой версии платформы не обнаружены. Для них требуется отдельный продуктовый контракт. Финансовых операций в Mini App нет.
- Метрика возвращаемости опирается на записанные события входа в `AuditLog`: её полнота ограничена покрытием этого журнала. Полная доска и сложные задания остаются в рабочем пространстве платформы. Редактирование приватных заметок в Telegram не добавлено.
- Настоящий Telegram WebView, физическое мобильное устройство, доставка через Telegram и публичный Sandbox ещё не проверены. Локальные браузерные проверки используют подписанные синтетические данные и имитацию оболочки Telegram.

## Локальная приёмка

Из корня отдельной ветки, с установленными зависимостями Python, Redis и Node:

~~~bash
python scripts/qa/serve_telegram_ecosystem.py
~~~

Открыть [локальный выбор ролей](http://127.0.0.1:19876/tg-app/qa-review/). Выберите роль, проверьте её разделы; для другой роли вернитесь к выбору кнопкой браузера. Все данные вымышлены, изменения живут до остановки процесса. Сервер слушает только `127.0.0.1`, использует отдельный Redis и SQLite в памяти, блокирует исходящие сетевые соединения. Остановить `Ctrl+C`. Это средство локальной проверки, оно не подключается к Telegram.

Для ручного прохода: преподаватель переносит или отменяет занятие и назначает работу; ученик сохраняет черновик и сдаёт работу; преподаватель публикует результат; родитель проверяет доступ двух детей; администратор меняет статус обращения; создатель открывает детализацию показателя и настраивает сводку. Сверьте результат в соответствующем разделе платформы при проверке на Sandbox.

## Проверки и фактические результаты

~~~bash
python scripts/qa/run_telegram_postgres.py
python scripts/qa/run_telegram_postgres.py --platform-pg
TELEGRAM_QA_PYTHON="$(command -v python)" npx playwright test --config=playwright.telegram.config.ts
BOOSTUDY_E2E_SKIP_SERVER=1 npx playwright test tests/e2e/visual/telegram-ecosystem.visual.spec.ts --project=desktop-chromium --workers=1
~~~

Для PostgreSQL нужны `initdb`, `pg_ctl`, `createdb` в `PATH` и непривилегированный пользователь. Скрипт создаёт временный сервер с Unix-сокетом и удаляет его после проверки. `--platform-pg` запускает проверки расписания и связанных публикаций на отдельной базе вместо фиксированного сокета. Для системного Chromium можно установить `PLAYWRIGHT_CHROMIUM_PATH`; визуальный тест использует `/usr/bin/chromium`.

Локальный прогон: 28 тестов Telegram на PostgreSQL, 8 браузерных сценариев и 6 визуальных тестов. Проверены размеры 390, 1024, 1366 и 1440 пикселей: 0 ошибок геометрии и 0 предупреждений. На синтетических данных 60 чтений с 4 потоками дали p50 52,3 мс и p95 455,7 мс; это не оценка пропускной способности production. Отдельный автономный прогон Telegram: 184 теста прошли, 2 проверки требуют PostgreSQL и включены в прогон выше.

Дополнительный прогон критических модулей: 70 тестов на SQLite и 4 проверки на отдельном PostgreSQL прошли. Исходные ошибки воспроизводились на `cfd5ff60`: фикстуры не задавали рабочие часы, привязку Telegram и включение TimeSpace; также исправлен конфликт учёта задания, опубликованного одновременно в уроке и связанной работе. Добавлена проверка запрета повторной выдачи в несвязанных публикациях.

## Выпуск и откат

Состояние: локальная квалификация выполнена; публичный Sandbox и продуктовая приёмка ожидаются. Production не изменён. Ветка содержит изменения Web, Worker и Beat; образы и аттестация сервера ещё не получены. Точный SHA берётся из финального коммита ветки.

1. Восстановить независимый доступ `boostudy-admin` и проверить хост командой из [runbook](operations/blue-green-deploy.md). Старый recovery-сервер не использовать. Собрать чистый integration worktree из принятого SHA и получить опубликованный SHA по разрешённому процессу.
2. Установить фактическую ревизию и структуру **изолированной базы Sandbox**. Два изменения схемы добавляют только `telegram_command_receipts` и `telegram_digest_preferences` с внешними ключами и уникальными ограничениями. Цепочка: `time_engine_recurring_fold_20261126` → `telegram_commands_20261218` → `telegram_digests_20261218`. Сверить отсутствие конфликтующих таблиц, существование `Users.id`, текущие heads и резервную копию. При несовпадении остановить применение и подготовить отдельный план.
3. На изолированной копии актуальной структуры проверить ровно эти две миграции, совместимость старого Web и фоновых процессов с добавленными таблицами, регистрацию задач, готовность и восстановление. Затем по штатной процедуре применить только проверенную цепочку к целевой базе Sandbox. Стандартный `--run-migrations`, массовый upgrade, reset, stamp и downgrade не использовать. Production требует отдельной квалификации схемы после приёмки.
4. Собрать и квалифицировать неизменяемый образ по runbook. Подключить только синтетические учётные записи, отдельные очереди и отключённую внешнюю доставку. Проверить Web, Worker, Beat, Poller и отсутствие второго Poller с тем же токеном. Для V1 нужны Redis, `TELEGRAM_ECOSYSTEM_V1_ENABLED=1`, `TELEGRAM_MINI_APP_ENABLED=1` и HTTPS `TELEGRAM_MINI_APP_URL`; флаги включать согласованно для целевого Sandbox с действующими ограничениями пилота. Личные задачи зависят от отдельного разрешения TimeSpace (`BOOSTUDY_TIMESPACE_PERSONAL_ENABLED=1`); production дополнительно требует действующего разрешения TimeSpace.
5. Только после квалификации применить `stage`, `publish`, `verify` из [runbook](operations/blue-green-deploy.md) к одному SHA. Перед переключением проверить активные занятия, очереди и текущий слот. Владелец проходит сценарии в публичном Sandbox и фиксирует решение о приёмке. До этого production не продвигать.
6. При проблеме до публикации использовать `cancel`, после публикации Sandbox — `rollback` из runbook. Данные и добавленные таблицы сохраняются; старый образ должен быть проверен на совместимость. При прерывании сначала `recover`, затем `status`. Production rollback выполняется только штатным `boostudy-release-async` по runbook после проверки слота, схемы и фоновых процессов.

Владелец проверяет в публичном Sandbox вход из тестового Telegram-бота, переключение роли, расписание, сдачу и проверку работы, доступ двух детей, обращения и сводки. При проверке мобильного клиента отдельно проверить системную кнопку назад, светлую и тёмную темы, открытие прямой ссылки и повторный вход. Доставку проверять в изолированном тестовом транспорте. Для приёмки указать SHA и перечень пройденных сценариев.
