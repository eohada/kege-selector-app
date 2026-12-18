# BooStudy Infrastructure & Development Handbook

Каноническая точка входа для разработки, приемки, production-эксплуатации и восстановления. Фактическое состояние сервисов берите из [Infrastructure Registry](infrastructure-registry.json) и [Production Release Manifest](production-release-manifest.json), а не выводите из текущего Git HEAD.

## Текущие границы

- Production — `boostudy-admin`, `prod-01.boostudy.ru`, `194.190.70.135`. `boostudy-prod` — только recovery-сервер `72.56.239.25`; не направлять на него текущий трафик и не запускать там app, Worker, Beat или Poller.
- PostgreSQL — источник пользовательских данных. Старая и новая production-базы не должны одновременно принимать записи.
- Tutor Core — **STRICT NO-TOUCH**.
- Demo Experience отключена; `demo.boostudy.ru` возвращает 404 и не является алиасом production.
- Production, Admin и Sandbox имеют отдельные Redis containers, ACL-файлы, AOF volumes и runtime networks. Окружения не разделяют Celery broker, Redis keys или Socket.IO Pub/Sub.
- Последний подтверждённый Web: активный Blue `d9f466f`, подготовленный Green `63b95131` без трафика. `a09b78aa` сохранён как резервный образ; исторический `850d6598` не является rollback candidate. Green 907a ранее обслуживал трафик 701 секунду и был успешно откатан на Blue d9. Green 63 прошёл `/health`, `/ready`, `/login`; его runtime совпадает с 907a, трафик на 63 не переключался.

## 1. Начало разработки и локальная среда

1. Создайте отдельную ветку `codex/<task>` и Git worktree под `/home/eohada/.codex/worktrees/`. Не начинайте работу в занятой пользовательской директории и не переносите её незакоммиченные файлы.
2. Используйте `.env.example` и `docker-compose.example.yml`. Создайте отдельные локальные PostgreSQL database и Redis instance для задачи; production, Admin и Sandbox credentials и данные в локальную среду не копируйте.
3. Для Celery используйте отдельный локальный broker. Не запускайте локальный Telegram poller с production bot token; для интеграционных испытаний нужен отдельный QA bot.
4. Запускайте только относящиеся к изменению проверки: `pytest -q tests/<точный-файл-или-папка>`. Сначала определите требуемые тесты, затем приложите к candidate SHA список реально пройденных проверок.

## 2. Sandbox и передача candidate

Sandbox использует отдельную PostgreSQL database и runtime role. Профили для проверки должны быть синтетическими и неактивными. Не используйте production пользователей, занятия, получателей Telegram или Demo как Sandbox-данные.

Для приемки передайте точный 40-символьный commit SHA, задачу и область изменений, перечень миграций, результаты целевых тестов, ожидаемые новые task names/payloads, зависимости от внешних интеграций и безопасный сценарий rollback. R-A05.7 остается отдельной продуктовой разработкой: его незавершенность не блокирует независимые инфраструктурные работы, а неприемлемый Canvas Pro не включается в production.

## 3. Production-конфигурация и релиз

Снимки host-specific Compose-файлов хранятся в `ops/compose/production/`. Их фактические установленные SHA и Compose labels сверяйте с Infrastructure Registry перед изменением. Не редактируйте серверные файлы вслепую и не копируйте туда непроверенный файл.

Единственный production Blue-Green runbook — [blue-green-deploy.md](blue-green-deploy.md). Он требует точный SHA, immutable image IDs, проверки `/ready`, expand-only миграций, pre/post smoke и окно наблюдения 10–15 минут. Установленный production helper использует общий non-blocking lock `/run/lock/boostudy-release.lock`; локальные изменения считаются действующими на production только после сверки SHA установленной копии. GitHub workflow проверяет совпадение helper SHA и запускает установленный async entrypoint, а не загружает новую копию helper.

Установленный production helper использует общий lock, exact image-ID snapshots, readiness gate, safe promotion и rollback Web. Он отказывает, если PostgreSQL/Redis/Worker/Beat/Poller изменились после prepare или candidate затрагивает runtime без проверенного task/schema bundle. Последний проверенный live bundle: `Web d9 / Worker 212 / Beat 212 / Poller 6102`. Кандидат `63b95131` подготовлен на Green без миграций и переключения трафика. Для existing Sandbox база остаётся на `f7b8c9d0e1f2`; путь к 63b95131 проходит 60 Alembic revisions и включает `ai_lab_tutor_core3_exam_mapping`, запрещённую правилом Tutor Core STRICT NO-TOUCH. Не обходите gate ручным `docker compose up`; сохраняйте единственные экземпляры Worker, Beat и Poller. DNS cutover не повторять.

Перед запуском сверьте hostname, active slot, revision и image ID каждого компонента, lock, свежесть резервной копии и отсутствие конфликтующего deploy. `/ready` — обязательный входной gate, но сам по себе не доказывает пользовательскую совместимость или rollback.

## 4. Состояние, rollback и инциденты

Для статуса используйте authenticated Operations Center `https://admin.boostudy.ru/__oristera-ops/`; API read-only, доступ к данным требует Bearer credential из защищенного хранилища. Не помещайте ключ в URL, командную строку, логи или чат.

Для live Blue d9 и prepared Green 63b95131 проверены exact image/revision, `/ready`, `/health`, `/login`. Green 63 не переводился под трафик; live rollback проверен для 907a с теми же runtime sources. При откате 907a на Blue d9 восстановлен точный исходный Worker/Beat image, Poller не менялся, PostgreSQL оставался единственным writer. Worker/Beat overlay для 63 только собран. Blue d9 остаётся запущенным fallback; не откатывайте Worker к исторической версии, если её payload/schema совместимость не подтверждена.

При инциденте сохраните read-only Doctor snapshot, активный release manifest, `docker inspect` metadata и журнал без секретов; не удаляйте volumes/images, не выполняйте `docker system prune`, `flushdb`, `flushall`, database stamp/reset или downgrade миграций.

## 5. Восстановление и RPO/RTO

Резервирование выполняется ежедневно и проверяет полный readback загруженных объектов. Целевой RPO — один суточный интервал; Doctor считает комплект устаревшим через 30 часов. Последний подтверждённый полный локальный Restore Drill комплекта `r-a09.1-20261215T181358Z` от свежего Drive download до проверки PostgreSQL, Redis, пользовательских файлов и конфигураций завершился с кодом 0 за **152 секунды** под `MemoryMax=6G` и `MemorySwapMax=0`. Redis RDB v12 прошёл структурную проверку и был восстановлен Valkey 9.2.2 в relaxed compatibility mode; 5,141 ключ оставался неистёкшим после TTL. Проверены 3 PostgreSQL databases, 411 таблиц, 397,300 строк, 669 пользовательских файлов, 8,842 файлов конфигурации и все шесть Admin/Sandbox Redis ACL, environment и password файлов. Runner использовал утверждённые локальные GPG-файлы и не запрашивал KeePassXC; исходные секреты сохранены. Это измерение относится к локальному изолированному drill и не обещает тот же RTO на другом оборудовании или во время восстановления узла.

Команда владельца для полного локального drill:

```bash
bash /mnt/Main/projects/boostudy_r_a092_infrastructure_hardening/scripts/run_arch_restore_drill.sh
```

Harness использует отдельный tmpfs, `MemoryMax=6G`, `MemorySwapMax=0`, проверяет SHA-256 и не печатает GPG/KeePass секреты. Не удаляйте исходные GPG-файлы; файловые права KDBX на отдельном NTFS-носителе не доказывают шифрование всего тома.

## 6. Worker, Beat, Poller и Telegram

При добавлении Celery task зарегистрируйте task module в `celery_app.py`, зафиксируйте task name, аргументы, сериализацию и продюсеров. Изменения должны быть backward-compatible между Web и Worker на время релиза и rollback. Worker — один экземпляр; Beat — один экземпляр с существующим state volume; Telegram Poller — один экземпляр, `drop_pending_updates=false`. Не отправляйте тестовые Telegram-сообщения реальным пользователям и не поднимайте Poller на recovery-сервере.

Новый сервис получает отдельные health/resource limits, точную immutable image/revision, Compose source, persistent-state inventory и записи в Registry/Release Manifest. Проверяйте, что его тестовый профиль/очередь/Redis namespace не пересекается с production.

## 7. Мониторинг и эксплуатационные процедуры

Infrastructure Doctor работает периодически в read-only режиме; Operations Center сохраняет ограниченную историю. Не превращайте `UNKNOWN` в `HEALTHY` без источника измерения. При добавлении метрики укажите её producer, частоту, порог stale и политику хранения.

- Деплой и rollback: [blue-green-deploy.md](blue-green-deploy.md).
- Защищенный мониторинг: [operations-center.md](operations-center.md).
- Передача владельцу: [owner-handoff.md](owner-handoff.md); технические факты: [technical-handoff.md](technical-handoff.md).
- Host access и разрешенные SSH aliases: [production-access.md](production-access.md).
- Машиночитаемые факты и риски: [infrastructure-registry.json](infrastructure-registry.json), [production-release-manifest.json](production-release-manifest.json).

Не добавляйте отдельные инструкции, повторяющие эти документы; обновляйте реестр после подтвержденного изменения фактического состояния.
