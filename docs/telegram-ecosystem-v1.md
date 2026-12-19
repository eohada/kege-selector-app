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

Уведомления о работе открывают конкретную сдачу из Telegram и из списка уведомлений Mini App. Сервер определяет сдачу по данным платформы и проверяет доступ получателя. После отзыва семейной связи уведомление и переход к работе становятся недоступны.

При старте занятия преподавателем ученик получает уведомление платформы и, если включена доставка, приглашение в Telegram. Повторный запуск обработчика не создаёт второе уведомление. Перед доставкой проверяются владелец, разрешение на расписание, статус и срок занятия. Самостоятельный старт ученика не создаёт приглашение самому себе.

Для несданной работы Telegram формирует уведомление о просрочке в течение 15 минут после срока. Повторный запуск не дублирует событие. Перенос срока, сдача, отзыв прав или отключение категории отменяют устаревшую доставку. Старые просрочки массово не рассылаются.

Ученик может начать работу, сохранить текстовые ответы и варианты выбора, затем подтвердить сдачу прямо в боте. Черновики записываются через общий сервис платформы. При изменении работы на другом устройстве устаревший ответ не перезаписывает новый. Сопоставление, файлы и сложные форматы доступны в Mini App.

Уровни семейного доступа проверяются при чтении и перед доставкой. Приватные заметки преподавателя и внутренние комментарии родителю не передаются. Сводки включаются отдельно по роли и периоду; время учитывает часовой пояс и тихие часы. В настройках можно выбрать окна напоминаний об уроках (30 и 60 минут) и дедлайнах (24 и 1 час), изменить часы доставки и часовой пояс платформы. Для преподавателя и родителя дополнительные окна включаются явно. Тихие часы задаются в часах МСК по действующему контракту профиля. Перед доставкой повторно проверяются права, настройки и время события; перенос или отзыв доступа отменяет устаревшее напоминание. Повторная доставка ограничивается существующим outbox.

В истории расписания бот и Mini App показывают посещаемость за последние 30 дней в пределах доступных занятий. Пропуски учитываются только при записанном статусе `missed`. Прошедшие занятия без подтверждения показаны отдельно и автоматически пропусками не считаются.

В боте и Mini App можно включать и выключать необязательные события целой категории для выбранной роли. Обязательные события сохраняют свои настройки. Изменение категории применяется одной транзакцией и заменяет индивидуальные настройки её необязательных событий. Приоритеты и общая доставка Telegram проверяются отдельно.

Личные задачи преподавателя и ученика используют записи TimeSpace. В Mini App можно создать задачу, изменить её название, описание, дату и срок, завершить или вернуть в работу. Напоминание о сроке включается отдельно для роли. Оно открывает конкретную задачу, проверяет владельца и актуальность перед доставкой и истекает через 15 минут после срока. Повторный запуск Worker не создаёт дубликат.

Сводки Sandbox учитывают только синтетические записи и получателей. Перед отправкой сервер повторно строит сводку и отменяет доставку, если её содержание или доступ изменились.

Раздел «Доставка Telegram» показывает статус, время и число попыток собственных сообщений выбранной роли. Для родителя повторно проверяется доступ к ребёнку. Текст сообщения, идентификатор чата и ошибки транспорта не раскрываются. Платформа хранит итоговый статус и число попыток, поэтому подробный журнал каждой попытки недоступен.

Утренний план преподавателя показывает до трёх непересекающихся свободных окон по 60 минут на текущий день. Окна рассчитываются по рабочим часам и исключениям преподавателя с проверкой конфликтов его уроков. Если график не настроен или подходящих окон нет, строка не выводится.

## Архитектура и ограничения

- `app/telegram/workspace.py` собирает данные платформы с проверкой роли и прав; `app/telegram/v3/screens/workspace.py` использует тот же слой для бота. `app/assignments/telegram_workflow.py` и `app/schedule/telegram_commands.py` вызывают общие сервисы платформы. Повторяемые команды защищены квитанциями в PostgreSQL.
- `app/telegram/sessions.py` хранит в Redis хеши отзываемых сессий; подписанные данные Telegram проверяются на сервере и обмениваются на сессию однократно. Роль и принадлежность объекта проверяются заново. Redis недоступен — новая сессия не выдаётся.
- Код привязки действует 15 минут и расходуется под блокировкой строки профиля. Новые коды содержат восемь шестнадцатеричных символов, ранее выданные коды с указанным сроком поддерживаются до его истечения. Привязка доступна только в личном чате отправителя. Отключение в профиле или административной карточке очищает все поля идентичности и делает старые сессии недействительными. Запросы изменения настроек в браузере требуют CSRF-токен.
- Административный запрос привязки подтверждает только адресат в личном чате в течение 15 минут. Повторное нажатие, старые кнопки и запросы от администратора с отозванными правами отклоняются. Отвязка также отменяет ожидающий запрос. Резервная команда создателя проверяет заданный на сервере числовой Telegram ID и не выдаёт роли пользователям по имени Telegram.
- Последний выбранный рабочий контекст хранится в PostgreSQL. После очистки Redis пользователь входит заново и возвращается к выбранной роли. Если право отозвано, используется доступная роль, а запрос к отозванному контексту отклоняется.
- `app/telegram/registry.py`, `delivery.py`, `digests.py` и `app/notifications/service.py` определяют события, доставку и сводки. Сводки строятся по данным платформы без внешней модели. Работают существующие Poller и Worker; второй Poller того же бота запрещён.
- В V1 рабочий планировщик формирует напоминания об уроках и дедлайнах. В Sandbox он работает только с синтетическими аккаунтами и объектами. Перед доставкой повторно проверяются связи, настройки и актуальность данных. Отдельное планирование дедлайнов отключено во избежание дублей.
- Напоминание о перенесённом дедлайне создаётся для нового срока. Повтор одного срока не создаёт дубль. В тихие часы напоминание остаётся в очереди до разрешённого времени или истечения срока.
- Очередь учитывает приоритет из реестра. Критические и срочные события идут перед обычными, затем информационные, аналитические и мотивационные. При равном приоритете сначала обрабатываются более ранние сообщения. Старые значения `high` и `low` сохраняют свой порядок. В боте и Mini App можно отключить необязательные сообщения по приоритету отдельно для каждой роли. Настройки проверяются перед доставкой, критические события этими переключателями не отключаются.
- Баланс показывает учтённые занятия, записи тарифов и планируемые списания после подтверждения занятия. Единицы прошлых списаний берутся из журнала уроков, если они записаны. Для старых записей без журнала количество единиц не показывается. Ученик и родитель с финансовым доступом также видят изменения баланса из уведомлений, которые могут быть неполными. Продление может обновлять существующую подписку, поэтому её запись не доказывает оплату. Полный платёжный журнал и сведения о будущих денежных платежах в этой версии платформы отсутствуют. Финансовых операций в Mini App нет. Модель заявок преподавателей требует отдельного продуктового контракта.
- Метрика возвращаемости опирается на записанные события входа в `AuditLog`: её полнота ограничена покрытием этого журнала. Полная доска и сложные задания остаются в рабочем пространстве платформы. Редактирование приватных заметок в Telegram не добавлено.
- Настоящий Telegram WebView, физическое мобильное устройство, доставка через Telegram и публичный Sandbox ещё не проверены. Локальные браузерные проверки используют подписанные синтетические данные и имитацию оболочки Telegram.

Отдельного согласования требуют два контракта платформы. Для пропуска нет подтверждённого перехода состояния, который мог бы безопасно создавать событие и учитывать списание. Для реальных платежей нет платёжного журнала. Telegram показывает только записанные пропуски и изменения баланса, не создавая событий об оплате. Для комментариев родителю предусмотрена явная публикация с отзывом.

Комментарий для семьи создаётся отдельно от личных заметок и комментариев к проверке. Преподаватель выбирает закреплённого ученика и подтверждает публикацию. Родитель видит текст только при действующей подтверждённой связи с полным доступом. Отзыв скрывает текст и отменяет ещё не отправленное уведомление. Веб-кабинет, бот и Mini App используют один сервис и одну запись.

Учебный прогресс показывает динамику опубликованных результатов, темы завершённых занятий и проверенные навыки. Слабые навыки и сроки повторения берутся из карты навыков платформы. Рекомендации появляются только при наличии этих данных. Преподаватель видит динамику работ, назначенных им или на его уроках. Родитель видит учебные сведения только для детей с полным доступом.

### Предложения для отдельных согласованных этапов

Эти контракты требуют решения владельца продукта. До согласования действующие данные и переходы состояний остаются без изменений.

**Посещаемость.** Согласовать, кто и когда подтверждает пропуск, допустимые переходы из состояния урока и правила списания. Общий сервис должен блокировать запись урока на время перехода, проверять текущую версию и фиксировать решение, аудит и событие в одной транзакции. Повторный запрос возвращает прежний результат. Списание выполнять только по согласованному правилу через существующий учёт занятий. Проверить конкурирующее завершение урока и отмену, отсутствие двойного списания и уведомления после отмены решения.

**Платежи.** Сначала определить источник подтверждённых платежей, возвратов и связи с балансом занятий. При наличии такого журнала предоставить ограниченное чтение по владельцу и подтверждённой семейной связи. Событие доставки связывать с неизменяемым идентификатором записи и повторно проверять доступ. Изменения баланса сами по себе не подтверждают оплату. Проверить возвраты, повторные события и разграничение финансового доступа.

## Локальная приёмка

Из корня отдельной ветки, с установленными зависимостями Python, Redis и Node:

~~~bash
python scripts/qa/serve_telegram_ecosystem.py
~~~

Открыть [локальный выбор ролей](http://127.0.0.1:19876/tg-app/qa-review/). Выберите роль, проверьте её разделы; для другой роли вернитесь к выбору кнопкой браузера. Все данные вымышлены, изменения живут до остановки процесса. Сервер слушает только `127.0.0.1`, использует отдельный Redis и SQLite в памяти, блокирует исходящие сетевые соединения. Остановить `Ctrl+C`. Это средство локальной проверки, оно не подключается к Telegram.

Для ручного прохода: преподаватель переносит или отменяет занятие и назначает работу; ученик сохраняет черновик и сдаёт работу; преподаватель публикует результат; родитель проверяет доступ двух детей; администратор меняет статус обращения; создатель открывает детализацию показателя и настраивает сводку. Сверьте результат в соответствующем разделе платформы при проверке на Sandbox.

Сводки показывают ближайший доступный урок, срочную работу, просрочки и открытые обращения. Ссылка выбирает конкретный объект или разрешённого ребёнка. Для преподавателя учитываются только закреплённые за ним работы и уроки, для родителя отдельно проверяются права на расписание и учебные данные. Текст названий экранируется перед отправкой. Переходы к работе и обращению проверены в браузере на синтетических данных.

## Проверки и фактические результаты

~~~bash
python scripts/qa/run_telegram_postgres.py
python scripts/qa/run_telegram_postgres.py --platform-pg
python scripts/qa/run_telegram_postgres.py --worker
python scripts/qa/run_telegram_postgres.py --load
TELEGRAM_QA_PYTHON="$(command -v python)" npx playwright test --config=playwright.telegram.config.ts
BOOSTUDY_E2E_SKIP_SERVER=1 npx playwright test tests/e2e/visual/telegram-ecosystem.visual.spec.ts --project=desktop-chromium --workers=1
~~~

Для PostgreSQL нужны `initdb`, `pg_ctl`, `createdb` в `PATH` и непривилегированный пользователь. Скрипт создаёт временный сервер с Unix-сокетом и удаляет его после проверки. `--platform-pg` запускает проверки расписания и связанных публикаций на отдельной базе вместо фиксированного сокета. Для системного Chromium можно установить `PLAYWRIGHT_CHROMIUM_PATH`; визуальный тест использует `/usr/bin/chromium`.

Локальный прогон включает проверки PostgreSQL, браузерных сценариев и визуальной геометрии на размерах 390, 1024, 1366 и 1440 пикселей. Браузерные проверки воспроизводят потерю ответа после записи, повтор команды с прежним ключом, тайм-аут и некорректный ответ сервера. Mini App прерывает зависший запрос через 15 секунд и оставляет повторное действие пользователю.

После потери ответа при начале, сохранении или сдаче работы приложение перечитывает доступное состояние. Черновик считается сохранённым только при совпадении всех ответов, чтобы не скрыть изменения другого устройства. Повторная загрузка того же файла использует существующее вложение по контрольной сумме. Браузерный сценарий проверяет повторную загрузку и скачивание файла из работы.

`--load` выполняет 200 запросов чтения через HTTP на `127.0.0.1` с четырьмя потоками. Используются пять синтетических ролей, главные экраны и профильные разделы, временные PostgreSQL и Redis. В отдельном прогоне получены p50 64,7 мс, p95 116,8 мс и 57,6 запроса/с. Замеры зависят от нагрузки рабочей станции и не характеризуют пропускную способность production.

Связь сценариев с результатами локального прогона приведена ниже. Названия соответствуют тестам в [браузерном наборе](../tests/e2e/telegram/ecosystem.journey.spec.ts) и [наборе PostgreSQL](../tests/v2/test_telegram_ecosystem_access.py).

| Роль | Браузер | PostgreSQL |
| --- | --- | --- |
| Преподаватель | `teacher schedule and student context survive navigation` | `test_teacher_lesson_commands_are_scoped_atomic_and_replayable` |
| Ученик | `student submits and teacher publishes through the platform` | `test_student_work_and_teacher_review_follow_platform_lifecycle` |
| Родитель | `parent cannot access learning data for a schedule only child` | `test_attendance_history_uses_recorded_statuses_and_schedule_scope` |
| Администратор | `admin handles support with confirmation` | `test_admin_support_and_moderation_require_permissions_confirmation_and_audit` |
| Создатель | `creator inspects metrics and configures a digest` | `test_progress_metrics_and_teacher_home_use_scoped_published_records` |

Отдельно проверены отзыв сессии, повторные нажатия, уведомления и ограничения доступа в `test_telegram_ecosystem_access.py` и [тестах доставки](../tests/v2/test_telegram_delivery.py). Визуальный прогон использует [синтетический WebView](../tests/e2e/visual/telegram-ecosystem.visual.spec.ts). Проверка в настоящем Telegram остаётся частью публичной приёмки.

Проверки изоляции Sandbox Worker дали 20 успешных тестов вместе с тестами прежней точки входа. Для нового режима зарегистрированы только разрешённые задачи уведомлений и сводок. Отдельный прогон `--worker` выполнил задачи сводок и напоминаний через настоящий Celery и Redis с временным Unix-сокетом, проверив записи в изолированном PostgreSQL. Внешняя доставка и передача токена Worker остаются запрещены. Публичный Web и Worker должны получать разные наборы переменных, если Web проверяет подпись настоящего тестового бота.

Подготовленный профиль Compose `telegram` добавляет один изолированный Beat на том же закреплённом образе Worker. Он запускает только две задачи рабочих сводок и напоминаний с интервалом 60 секунд, не получает токен и не публикует порты. По умолчанию профиль выключен. При будущем серверном переходе общий контроллер должен остановить предыдущий Beat и опустошить очередь перед заменой Worker. Профиль пока не развёрнут и не принят на сервере.

Дополнительный файл `ops/compose/production/docker-compose.sandbox-telegram.yml` включает функции только в Sandbox. Отдельный файл `oristera-sandbox-telegram-web.env` передаётся только Web и резервному Web. Его проверяет `scripts/ops/verify_telegram_sandbox_web_env.py` без вывода содержимого. Ожидаются токен отдельного тестового бота, его имя и список разрешённых Telegram ID. Web запускает Mini App с ограниченным доступом, внешняя доставка выключена. Worker и Beat получают только общие настройки без тестового токена. Профиль не запускает Poller. Для проверки бота нужен отдельно квалифицированный единственный тестовый Poller и изолированная доставка. Не выводите итоговую конфигурацию Compose с переменными в журнал.

Для такого теста подготовлен `scripts.ops.sandbox_telegram_poller`. Он требует включённого режима Sandbox, подтверждённых ID тестового и production-ботов и изолированной сети. До получения обновлений проверяются идентичность бота, отсутствие webhook и блокировка PostgreSQL. При конфликте Poller останавливается. Обрабатываются только личные сообщения разрешённых пользователей, заранее привязанных к аккаунтам `is_qa_pool`; Mini App также проверяет этот признак при каждом запросе в Sandbox. Реальные сетевые вызовы и запуск службы ещё не проверены. Перед запуском серверный контроллер должен подтвердить отдельный токен, ограниченный выход к Telegram и отсутствие другого Poller этого бота.

Для Poller подготовлен отдельный опциональный файл `docker-compose.sandbox-telegram-poller.yml`. Poller подключается только к внутренней сети Sandbox. Отдельный relay принимает только CONNECT к `api.telegram.org:443`, проверяет публичный IP и не журналирует запросы. TLS проверяет клиент Telegram. Общие запросы и получение обновлений используют этот relay. Прямой выход Poller в интернет запрещён изоляцией сети.

До запуска штатный серверный механизм должен выполнить read-only проверку из корня установленного кода через `python -m scripts.ops.verify_telegram_sandbox_transport --candidate-revision "$CANDIDATE_SHA" --image-id "$CANDIDATE_IMAGE_ID" --source-repo "$SOURCE_REPO"`. Она требует root на подтверждённом хосте, внутреннюю сеть, точный образ, отсутствие существующего тестового транспорта и совпадение исходников монтируемых файлов с кандидатом. Конфигурацию Web проверяет `verify_telegram_sandbox_web_env`, а файл `/etc/boostudy-redis/oristera-sandbox-telegram-poller.env` содержит только `TELEGRAM_SANDBOX_BOT_ID` и `TELEGRAM_PRODUCTION_BOT_ID` и проверяется тем же скриптом с `--poller`. Оба файла должны принадлежать root и иметь права 0600. Значения не выводятся. Отдельный compose-файл требует `SANDBOX_TELEGRAM_IMAGE` с проверенным ID образа. Серверный запуск, изоляция сети и реальная доставка остаются непроверенными.

Дополнительный прогон критических модулей: 70 тестов на SQLite и 4 проверки на отдельном PostgreSQL прошли. Исходные ошибки воспроизводились на `cfd5ff60`: фикстуры не задавали рабочие часы, привязку Telegram и включение TimeSpace; также исправлен конфликт учёта задания, опубликованного одновременно в уроке и связанной работе. Добавлена проверка запрета повторной выдачи в несвязанных публикациях.

Отдельная квалификация выполняется на копии фактической структуры Sandbox. `scripts/qa/qualify_telegram_runtime.py` принимает доверенный `pg_dump --schema-only --no-owner --no-acl` через stdin и не подключается к рабочей базе. Требуются `initdb`, `pg_ctl`, `psql`, `pg_dump`, `createdb`, `redis-server` и зависимости приложения. Запускать от обычного пользователя с полными SHA коммитов.

~~~bash
python scripts/qa/qualify_telegram_runtime.py \
  --candidate-revision "$CANDIDATE_SHA" \
  --rollback-revision 4bf5c990f5d143210f1f1da875055c2e894e2023 \
  --base-revision time_engine_recurring_fold_20261126 < "$SCHEMA_ONLY_DUMP"
~~~

`scripts/qa/render_telegram_schema.py` формирует SQL для проверки процедуры Sandbox без подключения к БД. Он принимает полный SHA и OID базы из проверенной серверной аттестации. Проверяются точные исходники миграций, имя и OID базы, исходная ревизия, блокировка транзакции и права роли. Все четыре миграции и точечные права на новые таблицы применяются одной транзакцией. Квалификатор проверяет отказ при неверном OID, лишних правах и членстве в роли, повторном запуске и ошибке после каждой миграции.

Этот SQL не является самостоятельным способом выпуска. Серверный контроллер удерживает общий release lock, проверяет аттестацию образов и схемы, изоляцию, резервирование и отсутствие активных задач. Роль `boostudy_sandbox_migrator` создаётся внутри той же транзакции без входа и членства в других ролях, с правом создания в `public`, ссылками на `Users.id` и `Students.student_id` и чтением и обновлением `alembic_version`. Процедура останавливается при расхождении. Серверные образы ещё не аттестованы.

Проверяются все миграции, неизменность существующей структуры, готовность резервного Web после каждого шага и чтение результатов после отката. На синтетических данных проверяются пять ролей, изоляция детей, сохранение роли после очистки Redis и её отзыв, повторный вход, сдача и проверка работы с файлом, отмена урока, административные действия и журнал, показатели создателя. Через маршрутизатор бота проверяются навигация, скрытие только своей карточки и подтверждение отмены урока. Celery Worker и Beat проверяются с отдельными PostgreSQL и Redis, включая дедупликацию, перезапуск, опустошение очереди перед откатом и обработку задач резервным Worker. Telegram заменён локальным транспортом без сетевых подключений. Серверные образы и публичный Sandbox требуют штатной квалификации.

## Синтетические профили публичного Sandbox

Общая отправка Telegram в Sandbox отключена. После проверки личности выделенного тестового бота его единственный Poller также обрабатывает outbox только для активных синтетических профилей из явного списка. Прямые адресаты запрещены. Перед отправкой повторно проверяются привязка, актуальность события, настройки и тихие часы. Повторные попытки учитывают ограничение Telegram. При остановке новые сообщения не отправляются. Доставка через настоящий Telegram остаётся непроверенной.

После аттестации изолированного Web и схемы можно подготовить профили командой `python -m app.telegram.sandbox_qa_seed --run-id "$QA_RUN_ID"`. Запускать внутри Sandbox Web с `PYTHON_DOTENV_DISABLED=1`. `QA_RUN_ID` содержит 12–32 строчных шестнадцатеричных символа. Через стандартный ввод передаётся защищённый JSON-файл с двумя объектами. `chat_ids` содержит числовые Telegram ID пяти специально выделенных тестовых аккаунтов с ключами `teacher`, `student`, `parent`, `admin`, `creator`. `passwords` содержит отдельные случайные пароли для входа на сайт с теми же ключами и дополнительным ключом `child2`. Каждый пароль содержит 20–128 печатных ASCII-символов без пробелов. Хранить файл с правами `0600` в защищённом хранилище, не выводить его содержимое и не передавать секреты в аргументах командной строки.

Первый запуск выполняет только проверку. Для создания повторить команду с `--apply` и теми же данными. Утилита проверяет имя и роль базы, изоляцию среды, отключённую доставку и принадлежность ID явному списку разрешённых аккаунтов. Она создаёт шесть профилей, связи двух детей с разными уровнями доступа, расписание, задание, сдачу и обращение. Повторный запуск проверяет существующие идентичности и ничего не перезаписывает. При конфликте транзакция отменяется. Профили Sandbox Telegram имеют отдельный префикс и признак QA. Административные списки, действия и показатели ограничены этими профилями. Для проверки использовать выделенный тестовый бот и отдельный Poller с защитой от повторного запуска.

## Выпуск и откат

Состояние: локальная квалификация выполнена; публичный Sandbox и продуктовая приёмка ожидаются. Production не изменён. Ветка содержит изменения Web, Worker и Beat; образы и аттестация сервера ещё не получены. Точный SHA берётся из финального коммита ветки.

1. Доступ `boostudy-admin` проверен на `prod-01.boostudy.ru`. Старый recovery-сервер не использовать. Для штатной квалификации требуется опубликованная ветка с полным SHA.
2. На изолированной копии структуры Sandbox проверяется цепочка `time_engine_recurring_fold_20261126` → `telegram_commands_20261218` → `telegram_digests_20261218` → `telegram_roles_20261219` → `family_comments_20261220`. Добавляются таблицы команд, настроек сводок, ролей и семейных комментариев. Повторить проверку можно через `scripts/qa/rehearse_telegram_schema.py --base-revision time_engine_recurring_fold_20261126`, передав доверенный `pg_dump --schema-only --no-owner --no-acl` через stdin. Скрипт запускает временный PostgreSQL с Unix-сокетом и не принимает подключение к рабочей базе.
3. Для резервного слота подготовлена ветка `codex/telegram-rollback-readiness`, SHA `4bf5c990f5d143210f1f1da875055c2e894e2023`, на базе `cfd5ff60`. Её проверка готовности принимает только четыре указанные ревизии для точной базовой версии. Контроллер сначала переводит Sandbox на совместимый резервный Web и Worker, затем применяет расширение схемы и готовит новый Web. При откате он останавливает Poller и Beat, возвращает маршрут на резервный Web, дожидается опустошения очереди и восстанавливает резервный Worker. Данные и новые таблицы сохраняются. Массовый upgrade, reset, stamp и downgrade не использовать.
4. Для проверки полного контура нужны согласованные Web, Worker и Beat, отдельная тестовая учётная запись бота и HTTPS `TELEGRAM_MINI_APP_URL`. У Sandbox сейчас нет отдельного рабочего токена. Внешнюю доставку в проверках оставить отключённой. При настоящей проверке Telegram использовать только отдельный тестовый транспорт и один Poller. Для V1 нужны Redis, `TELEGRAM_ECOSYSTEM_V1_ENABLED=1` и `TELEGRAM_MINI_APP_ENABLED=1` только в изолированном окружении. Личные задачи зависят от разрешения TimeSpace (`BOOSTUDY_TIMESPACE_PERSONAL_ENABLED=1`).
5. Контроллер использует отдельные команды `telegram-*` под общим release lock. Они применяются только к Sandbox. Владелец проходит сценарии в публичном Sandbox и фиксирует решение о приёмке. До этого production не продвигать.
6. Для отката Sandbox использовать `telegram-rollback`. После прерывания сначала выполнить `telegram-recover`, затем `status`. Production rollback выполняется только штатным `boostudy-release-async` после проверки слота, схемы и фоновых процессов.

Владелец проверяет в публичном Sandbox вход из тестового Telegram-бота, переключение роли, расписание, сдачу и проверку работы, доступ двух детей, обращения и сводки. При проверке мобильного клиента отдельно проверить системную кнопку назад, светлую и тёмную темы, открытие прямой ссылки и повторный вход. Доставку проверять в изолированном тестовом транспорте. Для приёмки указать SHA и перечень пройденных сценариев.

Подготовка профилей также создаёт синтетический текстовый материал в хранилище Sandbox. Повторный запуск проверяет содержимое файла и владельца записи. Список и скачивание материалов в Telegram Sandbox ограничены синтетическими преподавателями.

Подготовка профилей создаёт также синтетическую подборку заданий. В Sandbox банк и подборки ограничены заданиями преподавателя из QA-набора. Подборка с внешним заданием отклоняется при выборе, а принадлежность каждого задания повторно проверяется при назначении. Прямая ссылка на материал открывает его карточку после проверки текущего доступа. При скачивании сохраняется исходное имя файла.

## Серверная процедура Sandbox

Команды выполняются на `prod-01.boostudy.ru` после публикации обеих веток и проверки SSH-профиля `boostudy-admin`. На момент подготовки ветки не опубликованы, отдельный тестовый токен не предоставлен. Серверные сборка, квалификация и переключение не выполнялись. Production-приложение эта процедура не развёртывает.

В защищённой административной сессии получить точные опубликованные коммиты. Переключать рабочий checkout не требуется.

~~~bash
set -euo pipefail
REPO=/opt/boostudy-release
BRANCH=codex/telegram-ecosystem-v1
ROLLBACK_BRANCH=codex/telegram-rollback-readiness
git -C "$REPO" fetch --no-tags origin \
  "refs/heads/$BRANCH:refs/remotes/origin/$BRANCH" \
  "refs/heads/$ROLLBACK_BRANCH:refs/remotes/origin/$ROLLBACK_BRANCH"
CANDIDATE_SHA=$(git -C "$REPO" rev-parse "refs/remotes/origin/$BRANCH^{commit}")
ROLLBACK_SHA=$(git -C "$REPO" rev-parse "refs/remotes/origin/$ROLLBACK_BRANCH^{commit}")
test "$ROLLBACK_SHA" = 4bf5c990f5d143210f1f1da875055c2e894e2023
git -C "$REPO" show "$CANDIDATE_SHA:scripts/ops/install_sandbox_telegram_tools.py" |
  python3 - --sha "$CANDIDATE_SHA" --branch "$BRANCH" --apply
~~~

Установщик проверяет опубликованный SHA и исходные версии инструментов. Он сохраняет предыдущие файлы в защищённом каталоге `telegram-tool-install/<SHA>` внутри `/opt/boostudy/.deploy/sandbox-baseline`. Контейнеры, база и маршрут при установке не меняются. Если исходные версии отличаются, установка останавливается.

Сборка и квалификация не требуют Telegram-токена. Сборка использует опубликованные исходники и штатную сеть для зависимостей. Квалификация проверяет содержимое образов и запускает изолированные PostgreSQL и Redis без внешней сети. Для длительных операций использовать отдельную systemd-службу с ожиданием кода завершения.

~~~bash
RELEASE=/opt/boostudy-infra/scripts/ops/sandbox_release.py
sudo -n systemd-run --system --wait --collect --property=Type=oneshot \
  --property=TimeoutStartSec=4200 /usr/bin/python3 "$RELEASE" telegram-build \
  --sha "$CANDIDATE_SHA" --branch "$BRANCH" --rollback-branch "$ROLLBACK_BRANCH"
sudo -n systemd-run --system --wait --collect --property=Type=oneshot \
  --property=TimeoutStartSec=2700 /usr/bin/python3 "$RELEASE" telegram-qualify \
  --sha "$CANDIDATE_SHA" --branch "$BRANCH" --rollback-branch "$ROLLBACK_BRANCH"
~~~

Квалификация фиксирует идентификаторы образов, исходную схему и действующие Sandbox-слоты. Перед `telegram-stage` должны быть установлены защищённые файлы выделенного тестового бота и двух различных идентификаторов ботов. Секреты вводятся через защищённое хранилище владельца. Тестовые профили создаются по инструкции выше. Успешная квалификация не подтверждает доставку через Telegram.

~~~bash
sudo -n python3 "$RELEASE" telegram-stage --sha "$CANDIDATE_SHA"
sudo -n python3 "$RELEASE" telegram-verify --sha "$CANDIDATE_SHA"
sudo -n python3 "$RELEASE" telegram-publish
sudo -n python3 "$RELEASE" telegram-verify --sha "$CANDIDATE_SHA"
~~~

После создания синтетических профилей и проверки изоляции отдельного бота можно запустить `telegram-transport`. Команда проверяет личность бота, единственный Poller и готовность после успешного запроса Telegram. Общая внешняя доставка остаётся выключенной. Для проверки и восстановления после прерывания доступны следующие команды.

~~~bash
sudo -n python3 "$RELEASE" telegram-transport
sudo -n python3 "$RELEASE" telegram-verify --sha "$CANDIDATE_SHA"
sudo -n python3 "$RELEASE" telegram-recover
sudo -n python3 "$RELEASE" status
~~~

`telegram-rollback` возвращает совместимый резервный комплект без отката данных. После него тот же SHA можно снова подготовить через `telegram-stage`. При ошибке восстановления журнал сохраняется для диагностики. Production promotion требует отдельной приёмки владельца.

## Матрица приёмки TG-00–16

Имена ниже относятся к локальным тестам. Успех подтверждает указанный сценарий на синтетических данных. Публичный Sandbox, доставка через Telegram, настоящий WebView и приёмка владельца остаются отдельными проверками.

| Этап | Результат и доказательство |
| --- | --- |
| TG-00 | Аудит и матрица ролей приведены выше. Сопоставление существующих и новых сценариев проверяется наборами [backend][qa-backend] и [браузерных сценариев][qa-browser]. |
| TG-01 | Общий слой и данные платформы проверяют `test_student_work_and_teacher_review_follow_platform_lifecycle` и `test_teacher_recurring_lessons_use_platform_series_and_replay` в [backend][qa-backend]. |
| TG-02 | Привязка, отзыв и роли проверяются `test_session_exchange_replay_revocation_and_link_check`, `test_link_code_is_consumed_once_under_postgres_concurrency`, `test_role_selection_survives_redis_loss_and_rechecks_revocation` в [backend][qa-backend]. |
| TG-03 | `test_navigation_back_and_temporary_cards_are_scoped` проверяет сообщения бота. Возврат выбранного ребёнка и фильтра проверяет `returning from family comments restores the selected child and schedule filter` в [браузере][qa-browser]. |
| TG-04 | [Экраны бота][qa-screens] и [визуальные проверки][qa-visual] проверяют навигацию, формы и геометрию четырёх ширин. Реальные клиенты Telegram ещё не проверены. |
| TG-05 | `test_teacher_lesson_commands_are_scoped_atomic_and_replayable`, `test_teacher_assignment_builder_uses_scoped_bank_and_is_idempotent` и `test_teacher_digest_free_slots_respect_schedule_and_exceptions` в [backend][qa-backend]. |
| TG-06 | Сдача, проверка и вложения проверяются `test_student_work_and_teacher_review_follow_platform_lifecycle` в [backend][qa-backend] и `student submits and teacher publishes through the platform` в [браузере][qa-browser]. |
| TG-07 | `test_parent_scope_uses_account_link_and_access_level`, `test_family_comments_are_explicit_scoped_replayable_and_revocable`, `test_finance_history_uses_recorded_deductions_and_scoped_plans` в [backend][qa-backend]. Полный журнал платежей отсутствует. |
| TG-08 | `test_admin_support_and_moderation_require_permissions_confirmation_and_audit` в [backend][qa-backend] и `admin handles support with confirmation` в [браузере][qa-browser]. Контракт заявок преподавателей требует отдельного решения. |
| TG-09 | `creator inspects metrics and configures a digest` в [браузере][qa-browser]. Метрика возвращаемости ограничена записями AuditLog; денежные показатели без платёжного журнала не рассчитываются. |
| TG-10 | [Outbox и повторные попытки][qa-delivery], `test_delivery_history_is_scoped_and_never_exposes_message_payload`, `test_assignment_overdue_is_bounded_deduplicated_and_revalidated` в [backend][qa-backend]. Подтверждение пропуска требует согласованного перехода состояния. |
| TG-11 | `test_digest_schedules_deduplicate_and_recheck_family_scope`, `test_digest_links_prioritize_scoped_actionable_objects` в [backend][qa-backend]. Сводки строятся детерминированно. |
| TG-12 | [Браузерные сценарии][qa-browser] и [визуальные проверки][qa-visual] используют синтетическую оболочку Telegram. Подпись и повторное использование проверяет `test_signed_proof_rejects_duplicate_fields_and_malformed_user` в [backend][qa-backend]. |
| TG-13 | `student submits and teacher publishes through the platform` и `student opens the assigned work from the notification inbox` в [браузере][qa-browser]. Платформа и Mini App используют общие сервисы. |
| TG-14 | `test_parent_cannot_read_private_notes_and_task_files_require_visible_work`, `test_revoked_link_and_inactive_account_cannot_read` и `test_sandbox_workspace_requires_synthetic_accounts_on_every_request` в [backend][qa-backend]. |
| TG-15 | [Прогон PostgreSQL][qa-runner] включает `test_postgresql_bounded_workspace_read_load` и `test_workspace_tasks_execute_on_isolated_celery_worker`. Браузер, визуальная геометрия и обработка потери ответа проверены в [браузере][qa-browser] и [визуальных проверках][qa-visual]. |
| TG-16 | [Квалификатор][qa-qualify] проверяет точный SHA, миграции и резервный слот. Серверная аттестация, публичный Sandbox, реальная доставка и приёмка владельца ожидаются. Production не изменён. |

[qa-backend]: ../tests/v2/test_telegram_ecosystem_access.py
[qa-browser]: ../tests/e2e/telegram/ecosystem.journey.spec.ts
[qa-screens]: ../tests/v2/test_telegram_v3_screens.py
[qa-visual]: ../tests/e2e/visual/telegram-ecosystem.visual.spec.ts
[qa-delivery]: ../tests/v2/test_telegram_delivery.py
[qa-runner]: ../scripts/qa/run_telegram_postgres.py
[qa-qualify]: ../scripts/qa/qualify_telegram_runtime.py
