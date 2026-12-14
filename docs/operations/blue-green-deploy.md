# Production Blue-Green runbook

Единая процедура переключения web production BooStudy. Целевая схема: PostgreSQL как источник данных, Redis для очередей и realtime, один активный Nginx upstream и два web-слота. Старый сервер R-A09.1 остаётся изолированным восстановительным узлом: его production writers не запускать, DNS-мост не отключать до отдельного решения после rollback-периода.

## Последнее подтверждённое состояние

Контрольная точка R-A09.2:

- Новый сервер: prod-01.boostudy.ru, 194.190.70.135.
- Рабочая ревизия: a09b78aa4e342806127d8da01e34932f71e32abc, слот green.
- Green остаётся активным: `/ready` HTTP 200 на `127.0.0.1:8002`; `/opt/boostudy/.deploy/active_color` содержит `green`; Nginx upstream указывает на порт 8002.
- Blue запущен с сохранённым независимым образом `boostudy-web_blue:archived-850d6598`, revision `850d65985095a1b811718d8ea9265f52fe0e1196`, image ID `sha256:1d4eb74cc70889c986c06c1e924bf880dd2ffbada73216558f2b39bdb5c8f82c`.
- Кандидат Blue прошёл изолированную репетицию на копии только схемы и прямые проверки на текущей production БД: `/ready` со всеми пятью checks, `/health` и GET `/login` вернули 200. Переключения Nginx не было; образ с ревизией Green `a09b78aa` сохранён отдельным тегом как same-release резерв.
- Blue закреплён через `/opt/boostudy-release/docker-compose.bluegreen-rollback-r-a092.yml`; фоновые Worker, Beat и Poller в этой проверке не менялись.
- Чистый release checkout: /opt/boostudy-release-a09.
- Общая deploy state directory: /opt/boostudy/.deploy; активный цвет: /opt/boostudy/.deploy/active_color.
- Nginx upstream: /etc/nginx/snippets/boostudy-active-upstream.conf.
- Подготовленный release helper ожидает `docker-compose.bluegreen.prod.yml`.
- Живой Green фактически создан из `/opt/boostudy-release/docker-compose.bluegreen.yml` и `/opt/docker-compose.r-a091-runtime.override.yml`; оба SHA записаны в Infrastructure Registry.
- Background, Admin/Sandbox, PostgreSQL, Redis и LiveKit Compose definitions были вне Git в `/opt/boostudy-infra/deploy/migration/`; точные копии без `.env` секретов сохранены в `ops/compose/production/` с SHA в реестре. Они ещё не выбраны единым production source of truth.
- /opt/boostudy содержит локальные данные и незакоммиченные изменения; не применять к нему reset, clean или принудительную смену ветки.

Перед любой операцией заново сверить hostname, активный слот, ревизию, readiness, lock и фактические Compose labels. Не считать подготовленный `docker-compose.bluegreen.prod.yml` активным определением: живые слоты используют отдельный файл из `/opt/boostudy-release`, а остальные сервисы запускаются другими Compose проектами. Blue readiness подтверждена, но фактический production rollback не репетировался, поскольку он переключил бы трафик; текущий helper также ещё не координирует обновление Worker, Beat и Poller. Снимки в `ops/compose/production/` фиксируют происхождение конфигураций.

## Адрес и состояние

Локальный production alias — `boostudy-admin` (`boostudy-admin@194.190.70.135`); recovery alias `boostudy-prod` остаётся привязан к старому `72.56.239.25`. Оба профиля и независимые SSH-сессии проверены. У нового сервера hostname `prod-01.boostudy.ru`; это имя пока не разрешается в локальном DNS, поэтому профиль использует IP с закреплённым host key. Перед каждой изменяющей операцией проверять `hostname -f`, `hostname -I` и `sudo -n whoami`. Подробности: [Production access](production-access.md).

Штатный запуск — ручной workflow .github/workflows/deploy.yml. Он проверяет pinned host key, передаёт helper из выбранной ветки во временный файл, сверяет его SHA-256 и запускает именно его. Рабочий checkout остаётся в APP_DIR; старый helper из /opt/boostudy не используется.

Workflow использует ephemeral alias `boostudy-admin`, целевой IP `194.190.70.135`, host-key pin для IP и GitHub secrets `SSH_PRIVATE_KEY`/`SSH_KNOWN_HOSTS`. Перед передачей helper он проверяет ожидаемый hostname, адрес интерфейса и `sudo -n`; операторский SSH-agent в CI не копируется. Фактический CI deploy зависит от наличия валидных repo secrets и соответствующего уже установленного доступа на сервере.

Пример проверки состояния из чистого release checkout:

    sudo env \
      APP_DIR=/opt/boostudy-release-a09 \
      COMPOSE_FILE=docker-compose.bluegreen.prod.yml \
      STATE_DIR=/opt/boostudy/.deploy \
      ACTIVE_FILE=/opt/boostudy/.deploy/active_color \
      COMPOSE_PROJECT_NAME=boostudy \
      NGINX_UPSTREAM_FILE=/etc/nginx/snippets/boostudy-active-upstream.conf \
      /opt/boostudy-release-a09/scripts/deploy_blue_green.sh status

Перед переключением убедиться, что /ready на активном цвете возвращает HTTP 200 и все проверки db, migrations, redis, schema, socketio успешны. Подтвердить текущую ревизию именно у web, worker, Beat, Telegram poller и sandbox runtime; не считать один Git HEAD доказательством версии уже запущенных контейнеров.

## Подготовка и переключение

1. Зафиксировать точный полный SHA release candidate и его ветку. Не подменять SHA тегом или main.
2. Убедиться, что checkout чистый, окно безопасно для операций, активных QA/production data-fix процессов нет, backup-проверка актуальна, а другую deployment-операцию не выполняют.
3. Если релиз содержит миграции, отдельно проверить их backward-compatible / expand-only свойства. Оставлять RUN_MIGRATIONS=0, если миграции не нужны; включать RUN_MIGRATIONS=1 только для проверенного набора.
4. Подготовить неактивный цвет без переключения трафика:

    sudo env \
      APP_DIR=/opt/boostudy-release-a09 \
      BRANCH=<release-branch> EXPECTED_COMMIT_SHA=<full-40-character-sha> \
      COMPOSE_FILE=docker-compose.bluegreen.prod.yml \
      STATE_DIR=/opt/boostudy/.deploy \
      ACTIVE_FILE=/opt/boostudy/.deploy/active_color \
      COMPOSE_PROJECT_NAME=boostudy \
      NGINX_UPSTREAM_FILE=/etc/nginx/snippets/boostudy-active-upstream.conf \
      /opt/boostudy-release-a09/scripts/deploy_blue_green.sh prepare

5. Проверить локальный /ready, release SHA и image ID неактивного web. Выполнить smoke-проверки сайта, admin redirect, sandbox, demo, Socket.IO и используемого LiveKit signaling. Не посылать тестовые Telegram-сообщения ученикам.
6. Переключить трафик только после успешных проверок:

    sudo env \
      APP_DIR=/opt/boostudy-release-a09 \
      BRANCH=<release-branch> EXPECTED_COMMIT_SHA=<full-40-character-sha> \
      COMPOSE_FILE=docker-compose.bluegreen.prod.yml \
      STATE_DIR=/opt/boostudy/.deploy \
      ACTIVE_FILE=/opt/boostudy/.deploy/active_color \
      COMPOSE_PROJECT_NAME=boostudy \
      NGINX_UPSTREAM_FILE=/etc/nginx/snippets/boostudy-active-upstream.conf \
      /opt/boostudy-release-a09/scripts/deploy_blue_green.sh promote

7. Повторно проверить внешний /ready, HTTP-коды и realtime. Оставить прежний web-слот и образы на 10–15 минут минимум. Не запускать cleanup во время окна наблюдения.

prepare, promote, deploy и rollback должны удерживать общий non-blocking flock в $STATE_DIR/release.lock; при занятом lock операция обязана завершиться без изменений. status read-only и lock не удерживает. Эта защита добавлена в R-A09.2 ветку и действует на production только после её отдельной поставки.

R-A09.2 helper дополнительно проверяет, что на target работают ровно один PostgreSQL, Redis, worker, Beat и production poller. Кандидат, меняющий application/background runtime-файлы, останавливается до переключения: полноценная согласованная замена worker, Beat и poller ещё не прошла production validation. Каждый prepare/promotion записывает root-only JSON manifest в `/opt/boostudy/.deploy/manifests/` с commit, image IDs, наблюдаемыми runtime image/revision, миграциями, локальными health checks и явным статусом cross-host writer проверки. Legacy writer не считается проверенным, если legacy host недоступен.

Команда deploy держит lock от подготовки до post-smoke и promotion. Отдельные prepare и promote удерживают lock каждый только на время своей команды; между ними нельзя менять candidate или начинать другую release-операцию. При несовпадении prepared SHA helper обязан отказать без переключения трафика.

## Background runtime и текущий release gap

Web Blue-Green и фоновые сервисы — отдельные Compose projects. В последней контрольной точке R-A09.1 на target работали один worker, один Beat и один Telegram poller; исходные worker/Beat/poller были остановлены. Это состояние сохранить: не запускать poller или Beat на обоих серверах.

Текущий Blue-Green helper строит web slot и Python sandbox controller, но не обновляет Celery worker, Beat или poller. Новый version gate отказывает на runtime-sensitive diff и фиксирует фактические runtime image/revision в deployment manifest, однако это ещё не синхронизирует версии и не доказывает task/payload совместимость. Поэтому web-only release не является полной процедурой релиза для изменений фоновых задач. До валидированной замены singleton-сервисов:

- не выпускать изменения с новыми/удалёнными Celery task names или несовместимыми payloads;
- перед promotion подтвердить, что активный worker содержит все задачи, которые web начнёт ставить;
- держать web/worker изменения backward-compatible на время переключения и rollback;
- Beat и poller обновлять только при подтверждённой сериализации и без второй активной копии.

Это P1-gap для завершения R-A09.2; не обходить его ручным docker compose up по памяти.

## Rollback

Rollback возвращает Nginx на предыдущий готовый web-слот. Схему БД назад не понижать. Сначала убедиться, что предыдущий слот жив и /ready возвращает 200.

Текущий Blue проверен на readiness, но фактическую rollback-команду для него ещё нельзя считать подтверждённой: контейнер запущен с дополнительным `docker-compose.bluegreen-rollback-r-a092.yml`, а приведённый helper сейчас ожидает отдельный `docker-compose.bluegreen.prod.yml` и не фиксирует атомарное состояние Worker, Beat и Poller. При явном запрете повторного переключения production трафика Nginx не переключался. Перед применением rollback необходимо свести helper и активный Compose-набор к одной конфигурации и включить проверку фоновых image IDs.

После такой проверки выполнить то же согласованное окружение и:

    /opt/boostudy-release-a09/scripts/deploy_blue_green.sh rollback

После переключения проверить внешний /ready, Socket.IO и ключевые пользовательские страницы. Сохранить обе версии образов и базы. Rollback web не откатывает миграции и сам по себе не возвращает предыдущую ревизию фоновых процессов.

## Эксплуатационные правила

- Единственная production-процедура описана здесь; deploy-and-environments.md и docs/operations/README.md служат только навигацией.
- Все изменяющие операции используют один общий lock path, независимо от release checkout.
- Для Nginx сначала выполнять nginx -t, затем reload; не перезапускать web container напрямую для deploy.
- Не выполнять docker system prune -a; удалять образы только после rollback-периода и проверки резервной копии.
- Не отключать старый сервер, DNS-мост или его rollback-critical данные в течение минимум семи дней после R-A09.1.
- PostgreSQL/Redis не публиковать в интернет; наружу доступны только необходимые web, SSH и LiveKit порты.
- Любые системные настройки применять только после фиксации baseline, проверки отсутствия активных уроков и подготовки обратного изменения.
- Read-only диагностика: `sudo python3 /opt/boostudy-release-a09/scripts/infrastructure_doctor.py --json`; локальная фикстурная проверка: `python3 scripts/infrastructure_doctor.py --self-check`.
- Не удалять временные GPG-секреты без отдельного распоряжения. Независимая byte-identical KDBX-копия находится на другом физическом NTFS-накопителе: `/mnt/Musor/ORISTERA-Recovery/boostudy-backups.kdbx`. База KDBX зашифрована; шифрование всего NTFS-накопителя не подтверждено.

## Backup, restore drill и monitoring automation

Ежедневный uploader установлен на production и использует OAuth scope `drive.file`. Root-owned конфигурация находится в `/etc/oristera-backups/google-drive-oauth.json` с mode 0600; закрытый GPG-ключ и KeePassXC в Drive не загружаются. Перед загрузкой проверяются исходные SHA-256, после resumable upload каждый объект скачивается потоком и сверяется по размеру, MD5 и SHA-256; completion marker появляется только после полного readback. 14 декабря 2026 в приватной папке обнаружен завершённый комплект `r-a09.1-20261214T021807Z`: шесть ожидаемых файлов и completion marker; автоматический статус marker означает, что все шесть readback-проверок прошли. Первый комплект `r-a09.1-20261213T022457Z` сохранён.

`boostudy-drive-backup-upload.timer` запускается ежедневно в 04:00 UTC с задержкой до 15 минут; после перезагрузки пропущенный запуск догоняется. Ошибки повторяются через 5 минут, максимум четыре попытки за 6 часов; параллельный запуск блокируется `flock`. Retention составляет 30 дней, хранит минимум два полных комплекта и защищает начальный комплект; только проверенные завершённые папки перемещаются в восстанавливаемую корзину, постоянное удаление не выполняется. При первой установке старые комплекты не затрагивались.

Production timer inventory содержит ежедневное резервирование и выгрузку, а также read-only Infrastructure Doctor timer с сохранением отчётов на 14 дней. Последний Doctor запуск завершился успешно; единственная деградация была связана с `baseline_status=INCOMPLETE`. Telegram-уведомления отложены владельцем и не блокируют остальные работы.

Локальный полноценный restore drill запускается одной командой из обычного терминала Arch Linux. Она обновляет Google OAuth access token, скачивает newest complete set из Drive, сверяет SHA-256 и запускает harness внутри no-swap systemd scope с `MemoryMax=6G` и `MemorySwapMax=0`. Harness до расшифровки проверяет доступную память, tmpfs, контрольные суммы и объём. 14 декабря 2026 полный прогон комплекта `r-a09.1-20261214T021807Z` завершился за 51 секунду от Drive refresh/download до проверок: 3 PostgreSQL databases, 411 tables, 397297 rows, 10 roles, 3 memberships, 3 database ACLs, 382 sequences, 1411 relation ACLs, production `Users=91` and `Lessons=292`, 3259 живых Redis keys, 669 user files и 178 private-config files. Restored migration heads matched the observed production heads: `time_engine_recurring_fold_20261126` for production and `f7b8c9d0e1f2` for Admin/Sandbox.

    bash /mnt/Main/projects/boostudy_r_a092_infrastructure_hardening/scripts/run_arch_restore_drill.sh

Локальный GPG-ключ и пароль читаются из пользовательских файлов с mode 0600 внутри каталога mode 0700; содержимое не выводится, исходные файлы не удаляются. Основная KDBX проверяется как user-owned mode 0600. Копия на NTFS проверяется по отдельной файловой системе и SHA-256; её emulated POSIX mode игнорируется, `chmod` не запускается. Harness явно сообщает, что шифрование всего накопителя не проверено. Redis backup создан Redis 7.4.8 с RDB v12; локальный Valkey 9.2.2 принял его только с `rdb-version-check relaxed` после успешной структурной проверки RDB. PostgreSQL dump source 17.8 восстановлен в локальную версию 18.7; нужная `en_US.utf8` locale создаётся только в защищённом tmpfs. Restore использует отдельные loopback Unix sockets и tmpfs и удаляет собственный временный каталог; production data и исходные secret files не изменяются.

Backup `release.txt` currently reports `850d65985095a1b811718d8ea9265f52fe0e1196`, but the active Green image label reports `a09b78aa4e342806127d8da01e34932f71e32abc`. This is a backup metadata provenance mismatch and remains under investigation; it does not change the verified running Green revision. The restore drill still needs explicit checks for restored database roles, extensions, sequences, and migration heads before the backup path is considered fully qualified.
