# Production Blue-Green runbook

Единая процедура переключения web production BooStudy. Целевая схема: PostgreSQL как источник данных, Redis для очередей и realtime, один активный Nginx upstream и два web-слота. Старый сервер R-A09.1 остаётся изолированным восстановительным узлом: его production writers не запускать, DNS-мост не отключать до отдельного решения после rollback-периода.

## Последнее подтверждённое состояние

Контрольная точка R-A09.2:

- Новый сервер: prod-01.boostudy.ru, 194.190.70.135.
- Рабочая ревизия: `d9f466f755067e5820b42dd726460931d75b36ff`, слот Blue.
- Blue сейчас активен: `/ready` HTTP 200 на `127.0.0.1:8001`; `/opt/boostudy/.deploy/active_color` содержит `blue`; Nginx upstream указывает на порт 8001.
- Green сейчас — здоровый, подготовленный, но не продвинутый кандидат `31fe48c60a965ee61c31da0de8b8d132573155af`, image ID `sha256:28bb0575e881f224afc67a38b83664173f49a23ddee70923b25d055bcf1bb370`, порт 8002. `/ready` Blue и Green вернул HTTP 200 в 20:22:33Z; helper подтверждает, что Blue остаётся активным. Blue `d9f466f` — текущая стабильная production-версия и должна оставаться запущенной как непосредственная rollback-цель при будущей проверенной promotion Green. Ранее стабильный образ `a09b78aa4e342806127d8da01e34932f71e32abc` сохранён с ID `sha256:5b12935770217092eca301f7cc593311f66b2876f3e6daa7054106ecda301e5a` под тегом `boostudy-web_blue:reserve-a09b78aa`, но не запущен. Архивный образ `850d6598` также сохранён и не является текущим слотом.
- Blue `d9f466f` добавляет только 15-секундный кэш успешных проверок схемы; ошибки не кэшируются, TTL 0 отключает кэш. Миграций не было. Worker, Beat и Poller остались на прежних immutable images.
- Фактическая репетиция Green→Blue→Green была выполнена ранее, когда Green содержал стабильный образ `a09b78aa`; оба слота были healthy, а после переключений HTTPS `/health`, `/ready`, `/login` вернули 200. Не было пересоздания контейнеров, миграций, DNS-изменений, записи во вторую БД или перезапуска Worker/Beat/Poller; PostgreSQL оставался единственным writer. После этого Green заменён на кандидат `31fe`. Для `31fe` подтверждены readiness, health, login и совместимый статический task/schema contract, но traffic promotion и обратное переключение не выполнялись. Поэтому прежняя репетиция подтверждает механику helper и совместимость прежней пары, но не является live rollback-тестом `31fe`; Blue d9 остаётся запущенным fallback для будущего проверенного переключения.
- Чистый release checkout: `/opt/boostudy-release`.
- Общая deploy state directory: /opt/boostudy/.deploy; активный цвет: /opt/boostudy/.deploy/active_color.
- Nginx upstream: /etc/nginx/snippets/boostudy-active-upstream.conf.
- Root-owned release runner: `/usr/local/sbin/boostudy-deploy-bluegreen`. Он использует checkout `/opt/boostudy-release`, private env `/opt/boostudy/.env`, Compose project `boostudy` и runtime override `/opt/docker-compose.r-a091-runtime.override.yml`.
- Updated: 15 December 2026, 22:39 UTC; latest read-only slot/readiness check 22:39Z. Root-owned async entrypoint: `/usr/local/sbin/boostudy-release-async` (`root:root`, mode `0750`, SHA-256 `2a1b2f8e7d66a288fc48590f1a26ee2de1427a34092c822cf8ca6f40711f8210`). It launches the runner as a transient systemd service, retains the unit result, and survives SSH client disconnects. The installed deploy helper is `root:root`, mode `0750`, SHA-256 `846c2e51cc4854cf4186b687220676fc856f4f1e64671261bd934b0e678dffd0`.
- Живые слоты созданы из `/opt/boostudy-release/docker-compose.bluegreen.yml` и runtime override. Снимки reserve/rollback overlays сохранены вне Git checkout в `/opt/boostudy-infra/deploy/migration/bluegreen-overlays/`.
- Background, Admin/Sandbox, PostgreSQL, Redis and LiveKit Compose definitions are tracked under `ops/compose/production/`; deployed copies are under `/opt/boostudy-infra/deploy/migration/` and their hashes are recorded in the Infrastructure Registry. The current live Blue/Green application checkout remains `/opt/boostudy-release`; do not replace its files outside the helper.
- The helper attaches a candidate to `boostudy_production_runtime` before readiness if needed, and a web-only build does not rebuild the Docker-socket-backed Python sandbox controller. The first d9 deployment had to attach Blue to that runtime network; it then passed readiness and smoke checks.
- Automatic image pruning is disabled in the installed helper. The d9 deployment journal records `Skipping image prune`; the active Blue and Python controller image IDs are absent from Docker's image index but their content-addressed OCI blobs remain present and SHA-256 verified in containerd. Their configured same-version tags point to different image IDs. Green 907a was promoted and rolled back after 701 seconds; Blue d9 is active, and a09 remains a reserve image tag. The superseded Green 31fe digest is no longer present in the image store; no prune ran and its recoverability is unproven. The exact cause of the image-ID mismatch is unproven; do not restart either service to investigate.
- Deployment `boostudy-release-20261215T040052Z-886677-deploy.service` completed with exit code 0. Its manifest is `/opt/boostudy/.deploy/manifests/20261215T040103Z-886681-d9f466f75506.json`. External checks passed: main site 200, `/ready` 200, LiveKit 200, Admin redirect 302, Sandbox 200, Demo 404. First external ready probe took 1.68 seconds; the following four were near 0.30 seconds. Direct Blue readiness measured 40–47 ms.
- Latest preparation: Green `63b95131545e800828173265e44b4688b0418525` is healthy and inactive; `/ready`, `/health`, and `/login` returned 200, and public production `/ready` returned 200. No migration or traffic switch occurred. Its runtime sources match 907a, which previously served production traffic for 701 seconds and rolled back successfully. The replaced 907a Green image ID is not in Docker's image database; no image prune ran, and stable Blue d9 plus the independent a09 reserve remain.
- /opt/boostudy содержит локальные данные и незакоммиченные изменения; не применять к нему reset, clean или принудительную смену ветки.

Перед изменяющей операцией сверить hostname, active slot, revision и readiness. Prepare фиксирует image IDs PostgreSQL, Redis, Worker, Beat и Poller; promotion отказывает, если один из этих runtime изменился между prepare и promotion. Rollback работает только с уже запущенными healthy слотами, сверяет upstream и проверяет HTTPS `/ready` с корректным SNI. Стандартные источники Compose очищены от временных серверных правок; происхождение production overlays записано в реестре.

## Адрес и состояние

Локальный production alias — `boostudy-admin` (`boostudy-admin@194.190.70.135`); recovery alias `boostudy-prod` остаётся привязан к старому `72.56.239.25`. Оба профиля и независимые SSH-сессии проверены. У нового сервера hostname `prod-01.boostudy.ru`; это имя пока не разрешается в локальном DNS, поэтому профиль использует IP с закреплённым host key. Перед каждой изменяющей операцией проверять `hostname -f`, `hostname -I` и `sudo -n whoami`. Подробности: [Production access](production-access.md).

Штатный production runner — `/usr/local/sbin/boostudy-deploy-bluegreen`; установленная копия сверяется с Git-версией по SHA-256. Все изменяющие операции запускаются через `/usr/local/sbin/boostudy-release-async`, который выполняет runner в transient systemd service и сохраняет его exit status, даже если SSH-клиент отключится. Runner разворачивает чистый checkout `/opt/boostudy-release` и использует отдельный `/opt/boostudy/.deploy` state directory. GitHub workflow сверяет версию установленного runner и запускает тот же async entrypoint; он не копирует helper во временный каталог и не запускает deployment прямо в SSH-сессии.

Проверенный production control plane: helper SHA-256 `846c2e51cc4854cf4186b687220676fc856f4f1e64671261bd934b0e678dffd0`, async runner SHA-256 `2a1b2f8e7d66a288fc48590f1a26ee2de1427a34092c822cf8ca6f40711f8210`; оба установлены атомарно из commit `63b95131545e800828173265e44b4688b0418525` в `codex/r-a092-integration-release`. Предыдущая пара сохранена под `/opt/boostudy/.deploy/helpers/`. Текущая ветка `codex/r-a092-infrastructure-hardening` содержит другую, web-only пару; её workflow откажет по SHA guard. Не обходите защиту и не устанавливайте другую пару вручную.

Workflow использует ephemeral alias `boostudy-admin`, целевой IP `194.190.70.135`, host-key pin для IP и GitHub secrets `SSH_PRIVATE_KEY`/`SSH_KNOWN_HOSTS`. До запуска он проверяет hostname, адрес интерфейса, `sudo -n`, чистый release checkout и совпадение SHA установленного helper. После старта workflow извлекает transient unit name и собирает точный exit code через `wait`; при потере SSH он повторно подключается для чтения результата, не создавая второй deploy. Операторский SSH-agent в CI не копируется. Фактический CI deploy зависит от наличия валидных repo secrets и соответствующего уже установленного доступа на сервере.

До первого SSH-подключения workflow запускает `tests/v2/test_deploy_bluegreen_contract.py` с тремя pinned зависимостями из `tests/requirements-deploy-tests.txt`, SQLite in-memory и отключёнными bootstrap/background workers. На commit `63b95131545e800828173265e44b4688b0418525` целевой набор прошёл 18 тестов. Это gate для deployment contract, не замена полному application test/lint pipeline.

Штатная read-only проверка состояния:

    sudo -n /usr/local/sbin/boostudy-deploy-bluegreen status

Запуск изменения возвращает transient unit name и сразу завершает SSH-команду. Проверять результат или дождаться выхода можно из новой SSH-сессии:

    sudo -n /usr/local/sbin/boostudy-release-async status <unit-name>
    sudo -n /usr/local/sbin/boostudy-release-async wait <unit-name>

Unit использует `TimeoutStartSec=infinity`, `RemainAfterExit=yes` и `RuntimeMaxSec=24h`; SSH disconnect и обычный долгий build не прерывают запуск, а результат и код процесса доступны до явной остановки unit или 24 часов. Не запускать повторную операцию, пока исходная не завершилась и её состояние не разобрано.

Перед переключением убедиться, что /ready на активном цвете возвращает HTTP 200 и все проверки db, migrations, redis, schema, socketio успешны. Подтвердить текущую ревизию именно у web, worker, Beat, Telegram poller и sandbox runtime; не считать один Git HEAD доказательством версии уже запущенных контейнеров.

## Подготовка и переключение

1. Зафиксировать точный полный SHA release candidate и его ветку. Не подменять SHA тегом или main.
2. Убедиться, что checkout чистый, окно безопасно для операций, активных QA/production data-fix процессов нет, backup-проверка актуальна, а другую deployment-операцию не выполняют.
3. Если релиз содержит миграции, отдельно проверить их backward-compatible / expand-only свойства. Оставлять RUN_MIGRATIONS=0, если миграции не нужны; включать RUN_MIGRATIONS=1 только для проверенного набора.
4. Для кандидата без миграций подготовить неактивный цвет без переключения трафика:

    sudo -n /usr/local/sbin/boostudy-release-async start prepare \
      --branch <release-branch> --sha <full-40-character-sha>

5. Сохранить напечатанное имя unit и дождаться завершения через `wait`. Проверить локальный /ready, release SHA и image ID неактивного web. Выполнить smoke-проверки сайта, admin redirect, sandbox, demo, Socket.IO и используемого LiveKit signaling. Не посылать тестовые Telegram-сообщения ученикам.
6. Переключить трафик только после успешных проверок:

    sudo -n /usr/local/sbin/boostudy-release-async start promote \
      --branch <release-branch> --sha <full-40-character-sha>

7. Дождаться `wait`, затем повторно проверить внешний /ready, HTTP-коды и realtime. Оставить прежний web-слот и образы на 10–15 минут минимум. Не запускать cleanup во время окна наблюдения.

Для принятого кандидата с expand-only миграциями использовать только единый operation, чтобы migration, readiness, switch и safety window оставались под одной блокировкой:

    sudo -n /usr/local/sbin/boostudy-release-async start deploy \
      --branch <release-branch> --sha <full-40-character-sha> --run-migrations

Обычный `deploy` без `--run-migrations` применяет стандартный `RUN_MIGRATIONS=0`. `--run-migrations` не принимается для отдельно запускаемых `prepare` или `promote`.

prepare, promote, deploy и rollback удерживают общий non-blocking flock в `/run/lock/boostudy-release.lock`; при занятом lock операция завершается без изменений. Orchestrator может передать уже открытый descriptor через `BOOSTUDY_RELEASE_LOCK_FD`, чтобы не отпускать блокировку между этапами. `status` read-only и lock не удерживает.

Helper проверяет по одному PostgreSQL, Redis, Worker, Beat и production Poller. Prepare фиксирует их container/image IDs в mode-0600 snapshot; promotion отказывает, если background или data runtime изменился между этапами. Каждый запуск пишет root-only manifest в `/opt/boostudy/.deploy/manifests/` с commit, image IDs, миграциями и локальными health checks.

Команда deploy держит lock от подготовки до post-smoke и promotion. Отдельные prepare и promote удерживают lock каждый только на время своей команды; между ними нельзя менять candidate или начинать другую release-операцию. При несовпадении prepared SHA helper обязан отказать без переключения трафика.

## Background runtime и bundle contract

Сейчас работает один Worker 212, один Beat 212 и один production Poller 6102. Recovery-host writers остаются остановленными; Beat и Poller на старом сервере не запускать.

Текущий production bundle: активный Web Blue `d9f466f`, Green `907a8d5` (промоутирован на 701 секунду и штатно откачен), Worker/Beat `212756fa`, Poller `6102e511`. Blue, Green и Worker регистрируют одинаковые 16 task signatures; `persist_cached_board_snapshot_task(lesson_id, target_revision)` и producer payload совпадают. Схема production совпадает с head Blue и Green. Blue d9 — проверенная текущая rollback-цель; резервный образ a09 и исторический Blue `850d6598` не работают как слоты. Кандидат 907a прошёл readiness/health/login и статические контрактные проверки; после реального rollback Blue readiness и HTTPS login прошли. Миграций и DNS-изменений не было.

The installed helper builds the Web slot and snapshots exact PostgreSQL, Redis, Worker, Beat, and Poller image IDs through prepare/promote. For the reviewed runtime allowlist it builds a provenance-preserving Worker overlay from the live base image, verifies Worker/Beat health and an idle Celery queue before the rehearsal, checks that the single Poller has not changed, then applies Worker/Beat before Web promotion. Failed checks restore the captured base image and leave Web traffic unchanged. Other task, payload, schema, and background-runtime changes fail closed until their complete bundle is qualified. The live bundle remains Blue d9 / Green 63b95131 (prepared, inactive), Worker/Beat 212, and Poller 6102. Green 63 passed readiness, health, and login without migrations or a traffic switch. Its runtime sources match 907a, which passed static task/payload/schema checks, was promoted for 701 seconds, and was rolled back to Blue d9. Blue readiness and HTTPS login passed after rollback; one PostgreSQL writer remained, and the exact Worker/Beat base and Poller were restored. This gate is independent of R-A05.7; a future accepted Canvas release would require that qualification only if its concrete changes alter a task payload, serializer, or schema contract.

Для любых будущих task/runtime изменений:

- не выпускать изменения с новыми/удалёнными Celery task names или несовместимыми payloads;
- перед promotion подтвердить, что активный worker содержит все задачи, которые web начнёт ставить;
- держать web/worker изменения backward-compatible на время переключения и rollback;
- Beat и poller обновлять только при подтверждённой сериализации и без второй активной копии.

Не обходить эти проверки ручным `docker compose up` по памяти. Непринятый Canvas Pro в production не включать.

## Rollback

Rollback возвращает Nginx на предыдущий готовый web-слот. Схему БД назад не понижать. Сначала убедиться, что предыдущий слот жив и /ready возвращает 200.

Реальный rollback helper прошёл сначала на паре Blue d9 / Green a09, затем на актуальном кандидате Green 907a: кандидат обслуживал production-трафик 701 секунду, после чего штатный rollback вернул Blue d9. После переключения прошли Blue HTTPS `/ready` и `/login`; writer PostgreSQL остался один, очереди и LiveKit-комнаты были пусты, Worker/Beat восстановлены до базового образа, Poller не менялся. Миграций и DNS-изменений не было. Helper не пересоздаёт предыдущий слот из Compose-файла: если слот отсутствует, unhealthy, не имеет revision label или image ID изменился во время проверки, операция отказывает без переключения. После Nginx reload выполняется HTTPS `/ready`; при ошибке helper автоматически возвращает прежний upstream.

Штатный rollback запускается как persistent systemd operation:

    sudo -n /usr/local/sbin/boostudy-release-async start rollback

Сохранить unit name и проверить его через `wait`; после обрыва SSH использовать новую сессию и `status`/`wait`. Ненулевой exit code сохраняет точное значение helper-процесса и не должен приводить к слепому повтору.

После переключения проверить `/ready`, Socket.IO и ключевые пользовательские страницы. Сохранить обе версии образов и базы. Rollback не откатывает миграции; для записанного согласованного перехода helper возвращает прежний Worker/Beat image после восстановления Web upstream. Poller при такой операции остаётся неизменным.

## Эксплуатационные правила

- Единственная production-процедура описана здесь; deploy-and-environments.md и docs/operations/README.md служат только навигацией.
- Все изменяющие операции используют один общий lock path, независимо от release checkout.
- Для Nginx сначала выполнять nginx -t, затем reload; не перезапускать web container напрямую для deploy.
- Не выполнять docker system prune -a; удалять образы только после rollback-периода и проверки резервной копии.
- Не отключать старый сервер, DNS-мост или его rollback-critical данные в течение минимум семи дней после R-A09.1.
- PostgreSQL/Redis не публиковать в интернет; наружу доступны только необходимые web, SSH и LiveKit порты.
- Любые системные настройки применять только после фиксации baseline, проверки отсутствия активных уроков и подготовки обратного изменения.
- Read-only диагностика: `sudo python3 /usr/local/sbin/boostudy-infrastructure-doctor.py --json --registry /opt/boostudy-infra/docs/operations/infrastructure-registry.json`; локальная фикстурная проверка: `python3 scripts/infrastructure_doctor.py --self-check`.
- Не удалять временные GPG-секреты без отдельного распоряжения. Независимая byte-identical KDBX-копия находится на другом физическом NTFS-накопителе: `/mnt/Musor/ORISTERA-Recovery/boostudy-backups.kdbx`. База KDBX зашифрована; шифрование всего NTFS-накопителя не подтверждено.

## Backup, restore drill и monitoring automation

Ежедневный uploader установлен на production и использует OAuth scope `drive.file`. Root-owned конфигурация находится в `/etc/oristera-backups/google-drive-oauth.json` с mode 0600; закрытый GPG-ключ и KeePassXC в Drive не загружаются. Перед загрузкой проверяются исходные SHA-256, после resumable upload каждый объект скачивается потоком и сверяется по размеру, MD5 и SHA-256; completion marker появляется только после полного readback. Последний завершённый комплект `r-a09.1-20261215T141428Z` содержит все шесть ожидаемых файлов и completion marker; свежий download и полный restore прошли. Комплекты от 13 и 14 декабря сохранены.

После проверки обнаружен пробел в аварийном покрытии: отдельные Admin/Sandbox Redis ACL и environment-конфиги не входили в зашифрованный комплект. С 2026-12-15 backup-script включает `/etc/boostudy-redis`; restore harness проверяет шесть обязательных ACL/env/password файлов. Новая полнота подтверждена комплектом `r-a09.1-20261215T141428Z`: все шесть объектов прошли Drive readback/SHA-256 и полный изолированный restore. Скрипт установлен root:root 0750, systemd units — root:root 0644. Таймер оставлен на прежнем времени 02:15 UTC, снят только 15-минутный jitter; следующий запуск ожидается 2026-12-16T02:15:00Z. Backup ограничен 45 минутами; systemd допускает три повторных запуска с паузой 10 минут в пределах 6 часов. Отказоустойчивость и передачу ненулевого кода проверил одноразовой временной службой: после трёх retries следующий запуск блокируется лимитом. Успешный backup сразу вызывает uploader, а ежедневный uploader timer остаётся резервным запуском.

`boostudy-drive-backup-upload.timer` запускается ежедневно в 04:00 UTC с задержкой до 15 минут; после перезагрузки пропущенный запуск догоняется. Ошибки повторяются через 5 минут, максимум четыре попытки за 6 часов; параллельный запуск блокируется `flock`. Retention составляет 30 дней, хранит минимум два полных комплекта и защищает начальный комплект; только проверенные завершённые папки перемещаются в восстанавливаемую корзину, постоянное удаление не выполняется. При первой установке старые комплекты не затрагивались.

Production timer inventory содержит ежедневные backup и Drive upload, read-only Infrastructure Doctor с ограниченной retention и периодический внешний read-only мониторинг. Последний Doctor run завершился с кодом 0 и статусом PASS: 121 из 121 checks прошли, UNKNOWN и FAIL нет. Operations Center в 07:12 UTC показал HEALTHY и ноль инцидентов. Запуск Doctor не изменяет production. Telegram-уведомления отложены владельцем и не блокируют остальные работы.

Последний полный restore drill свежим скачиванием из Google Drive завершился PASS за 130 секунд для комплекта `r-a09.1-20261215T141428Z`: три PostgreSQL database, 411 таблиц, 397300 строк, 10 ролей, 3 membership, 3 database ACL, 382 sequence, 1411 relation ACL, production `Users=91` и `Lessons=292`, 5290 Redis keys после естественного истечения TTL, 669 user files и 8842 private-config files. Версия источника и `pg_dumpall` — 17.8; локальная PostgreSQL — 18.7. Harness использовал `MemoryMax=6G`, `MemorySwapMax=0`, изолированные sockets и tmpfs; production data не менялись. Redis RDB v12 прошёл структурную проверку и был восстановлен Valkey 9.2.2 в relaxed compatibility mode; Redis остановлен до PostgreSQL restore для снижения одновременного потребления памяти. Ранее измеренные свежие restore за 168 и 242 секунды сохранены как исторические; 53 секунды относились к ранее загруженному кэшу и не являются внешним RTO.

На скриншоте показана HMAC-ошибка старой интерактивной попытки разблокировать KeePassXC. Исправленный runner не открывает KDBX и не запрашивает её пароль: он сверяет SHA-256 копий и использует ранее разрешённые локальные GPG-файлы. Каждый запуск скачивает шесть файлов в новую приватную временную папку, проверяет SHA-256, выполняет restore и удаляет только созданную папку; прежний локальный комплект и исходные ключи остаются нетронутыми. Последний свежий drill завершился PASS с exit code 0 и end-to-end RTO 130 секунд; Redis RDB check также PASS.

    bash /mnt/Main/projects/boostudy_r_a092_infrastructure_hardening/scripts/run_arch_restore_drill.sh

Локальный GPG-ключ и пароль читаются из пользовательских файлов с mode 0600 внутри каталога mode 0700; содержимое не выводится, исходные файлы не удаляются. Основная KDBX проверяется как user-owned mode 0600. Копия на NTFS проверяется по отдельной файловой системе и SHA-256; её emulated POSIX mode игнорируется, `chmod` не запускается. Harness явно сообщает, что шифрование всего накопителя не проверено. Redis backup создан Redis 7.4.8 с RDB v12; локальный Valkey 9.2.2 принял его только с `rdb-version-check relaxed` после успешной структурной проверки RDB. PostgreSQL dump source 17.8 восстановлен в локальную версию 18.7; нужная `en_US.utf8` locale создаётся только в защищённом tmpfs. Restore использует отдельные loopback Unix sockets и tmpfs и удаляет собственный временный каталог; production data и исходные secret files не изменяются.

The newest complete Drive set was created after the 04:00 UTC d9 promotion; its `release.txt` records the release state captured by the automated backup. All six encrypted artifacts passed uploader readback and fresh local download/restore. The independent NTFS KeePassXC copy matched by SHA-256. Whole-volume NTFS encryption remains unverified; the encrypted KDBX and original local secret files are retained.
