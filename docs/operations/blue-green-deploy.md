# Production Blue-Green runbook

Единая процедура переключения web production BooStudy. Целевая схема: PostgreSQL как источник данных, Redis для очередей и realtime, один активный Nginx upstream и два web-слота. Старый сервер R-A09.1 остаётся изолированным восстановительным узлом: его production writers не запускать, DNS-мост не отключать до отдельного решения после rollback-периода.

## Последнее подтверждённое состояние

Контрольная точка R-A09.1:

- Новый сервер: prod-01.boostudy.ru, 194.190.70.135.
- Рабочая ревизия: a09b78aa4e342806127d8da01e34932f71e32abc, слот green.
- Чистый release checkout: /opt/boostudy-release-a09.
- Общая deploy state directory: /opt/boostudy/.deploy; активный цвет: /opt/boostudy/.deploy/active_color.
- Nginx upstream: /etc/nginx/snippets/boostudy-active-upstream.conf.
- Blue-Green Compose файл в release checkout: docker-compose.bluegreen.prod.yml.
- Его migration-вариант хранится вне Git в /opt/boostudy-infra/deploy/migration/docker-compose.bluegreen.production.yml.
- /opt/boostudy содержит локальные данные и незакоммиченные изменения; не применять к нему reset, clean или принудительную смену ветки.

Это последняя проверенная контрольная точка, а не утверждение о текущем состоянии. Перед любой операцией заново сверить hostname, активный слот, ревизию, readiness, lock и фактические Compose labels. Конфигурация Compose вне Git — временный долг, который нужно перенести в версионируемую инфраструктуру после проверки на сервере.

## Адрес и состояние

Локальные production SSH/SCP/rsync операции разрешены только через canonical alias `boostudy-prod` из `/home/eohada/.ssh/config`. Сейчас этот alias разрешается в legacy `root@72.56.239.25` и соединение завершается `Permission denied (publickey,password)`; он не адресует target `prod-01.boostudy.ru`. Исторический alias `boostudy-admin` раньше использовался для read-only проверки target, но текущая инструкция проекта его не разрешает. Поэтому target-команды ниже выполняются только после восстановления canonical-профиля и проверки `ssh boostudy-prod 'hostname; uptime'`. Не подменять alias прямым адресом и не менять SSH/firewall для обхода проблемы.

Штатный запуск — ручной workflow .github/workflows/deploy.yml. Он проверяет pinned host key, передаёт helper из выбранной ветки во временный файл, сверяет его SHA-256 и запускает именно его. Рабочий checkout остаётся в APP_DIR; старый helper из /opt/boostudy не используется.

Workflow пока использует отдельный ephemeral alias `boostudy-admin` и пользовательский ключ из GitHub secrets. Он не запускался в R-A09.2; его SSH-модель требует отдельного согласования с canonical operator profile до следующего production run.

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

Rollback возвращает Nginx на предыдущий готовый web-слот. Схему БД назад не понижать. Сначала убедиться, что предыдущий слот жив и /ready возвращает 200, затем выполнить то же окружение и:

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
- Не удалять временные GPG-секреты до наличия независимой защищённой копии KeePassXC. Известная копия базы пока одна: `/home/eohada/.local/share/keepassxc/boostudy-backups.kdbx`.

## Backup, restore drill и monitoring automation

Ветка содержит uploader и unit/timer definitions, но они пока не установлены на production. После owner-side OAuth авторизации uploader проверяет SHA-256 исходного манифеста, делает resumable Drive uploads, сверяет размер и MD5, создаёт marker только после полного набора и переносит в Trash только полные наборы старше 30 дней, оставляя минимум два. OAuth config должен быть root-owned mode 0600; папка Drive проверяется как unshared.

Monitoring definitions запускают read-only Doctor каждые пять минут. Telegram alert config должен содержать отдельно подтверждённые owner `chat_id` и username, принадлежать root и иметь mode 0600. Перед отправкой script проверяет username через `getChat`; штатный test send доступен командой `sudo python3 /opt/boostudy-release-a09/scripts/monitor_infrastructure.py --test-telegram`. До настройки такого получателя сообщение никому не отправлять.

Локальный полноценный restore drill запускается с Arch Linux terminal:

    scripts/restore_drill_local.sh \
      --database /home/eohada/.local/share/keepassxc/boostudy-backups.kdbx \
      --entry '<KeePassXC entry path>' \
      --key-attachment '<private-key attachment filename>' \
      --independent-keepass-copy '<mode-0600 copy on a different encrypted filesystem>' \
      --backup-dir '<directory containing the encrypted backup set>'

KeePassXC запрашивает master password локально; GPG passphrase читается из защищённого поля. Скрипт откажет без совпадающей независимой KDBX-копии, использует только отдельные loopback Unix sockets и tmpfs, проверяет PostgreSQL, Redis и архивы файлов, затем удаляет собственный временный каталог. Он не удаляет уже существующие секретные файлы или production data.
