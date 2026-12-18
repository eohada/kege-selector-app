# Production Blue-Green runbook

## Границы

Канонический production — `boostudy-admin`, `prod-01.boostudy.ru`, `194.190.70.135`. `boostudy-prod` остаётся recovery-узлом. DNS cutover не повторять. Tutor Core — **STRICT NO-TOUCH**. Непринятый Canvas Pro в production не выпускать.

Текущие версии и image ID записаны в [Registry](infrastructure-registry.json) и [Release Manifest](production-release-manifest.json). Для каждого выпуска требуется проверенный неизменяемый образ, точный SHA, совместимость схемы и фоновых задач.

## Подготовка

Проверьте независимое подключение и целевую машину.

~~~bash
ssh -o ControlMaster=no -o ControlPath=none boostudy-admin 'hostname -f; hostname -I; sudo -n whoami'
~~~

Проверьте свежесть резервирования и отсутствие активных занятий. Используйте чистый integration worktree, опубликованную ветку и полный SHA. Проверьте task contracts, сериализацию, очередь, доступные ресурсы и план отката. Все операции защищены `/run/lock/boostudy-release.lock`.

Квалификация создаёт изолированный Sandbox с копией только структуры БД и синтетическими данными. Она проверяет readiness, продуктовые сценарии, обмен между процессами, запись доски действующим Worker и запрет доступа к защищённым таблицам. Образ, схема и идентичность фонового runtime фиксируются в аттестации. Проверенный образ используется без пересборки при переключении.

~~~bash
RELEASE_SHA="$(git rev-parse HEAD)"
RELEASE_BRANCH="$(git branch --show-current)"
ssh boostudy-admin sudo -n systemd-run --system --no-block \
  --unit="oristera-qualify-`{RELEASE_SHA:0:12}`" \
  --property=Type=oneshot --property=RemainAfterExit=yes --property=TimeoutStartSec=1800 \
  /usr/bin/python3 /opt/boostudy-release/scripts/qualify_staged_release.py \
  --sha "`$RELEASE_SHA`" --branch "`$RELEASE_BRANCH`"
~~~

Дождитесь успешного завершения unit. Аттестация находится в `/opt/boostudy/.deploy/qualified/<SHA>.json`. Жизненный цикл хранится в защищённом `/opt/boostudy/.deploy/lifecycle/<SHA>.json`. После фактической приёмки точного SHA зафиксируйте её ссылку. Для продуктовых изменений нужна отдельная приёмка владельца.

## Публичный Sandbox перед приёмкой

После квалификации опубликуйте тот же неизменяемый образ в Sandbox. Команды меняют только его слоты и маршрут. Проверка использует синтетические профили и отдельный Worker. Работающие задания и подключения блокируют переключение.

~~~bash
ssh boostudy-admin sudo -n python3 /opt/boostudy-infra/scripts/ops/sandbox_release.py stage --sha "$RELEASE_SHA"
ssh boostudy-admin sudo -n python3 /opt/boostudy-infra/scripts/ops/sandbox_release.py publish
ssh boostudy-admin sudo -n python3 /opt/boostudy-infra/scripts/ops/sandbox_release.py verify --sha "$RELEASE_SHA"
~~~

`stage` проверяет неактивный слот и сохранение доски через Worker. `publish` переключает только Sandbox. При необходимости `cancel` отменяет ещё не опубликованную подготовку, а `rollback` возвращает предыдущий слот без отката данных. После прерывания сначала выполните `recover`, затем проверьте `status`. Все изменения используют общий release lock.

Production проверяет опубликованный SHA, image ID, схему и Worker при подготовке и перед переключением. При отсутствии совпадающего результата выпуск останавливается. Аттестация `requalify` предназначена только для уже работающих Sandbox-образов после изменения отпечатка схемы. Она не заменяет production-квалификацию и приёмку.

~~~bash
ssh boostudy-admin sudo -n python3 /opt/boostudy-release/scripts/release_lifecycle.py \
  --sha "`$RELEASE_SHA`" accept --scope product --reference "`$ACCEPTANCE_REFERENCE`"
~~~

Для явно разрешённого инфраструктурного выпуска используйте `--scope infrastructure` и ссылку на разрешение владельца. Состояния проходят от CREATED, BUILT, STAGING и TESTING до READY_FOR_ACCEPTANCE, ACCEPTED, READY_FOR_PRODUCTION, DEPLOYING и ACTIVE. Ошибки и откат записываются отдельно.

## Подготовка слота и переключение

~~~bash
ssh boostudy-admin sudo -n /usr/local/sbin/boostudy-release-async start prepare \
  --sha "`$RELEASE_SHA`" --branch "`$RELEASE_BRANCH`" --require-staged
~~~

Сохраните имя unit из ответа. Проверяйте его штатным `status` или `wait`. Код завершения должен быть нулевым. Служба продолжает работу при разрыве SSH.

~~~bash
ssh boostudy-admin sudo -n /usr/local/sbin/boostudy-release-async wait "`$RELEASE_UNIT`"
~~~

После успешной подготовки проверьте готовность слота, сценарии входа, очереди и согласованность Worker, Beat и Poller. Затем запустите promotion с тем же SHA.

~~~bash
ssh boostudy-admin sudo -n /usr/local/sbin/boostudy-release-async start promote \
  --sha "`$RELEASE_SHA`" --branch "`$RELEASE_BRANCH`" --require-staged
~~~

После переключения проверьте HTTPS `/ready`, вход, Socket.IO, очереди и фоновые процессы. Наблюдайте систему 10–15 минут. Предыдущий Web остаётся запущенным. Автоматическое удаление образов отключено.

Канонический путь поддерживает выпуски без изменения схемы. Флаг `--run-migrations` отклоняется. Для будущей миграции требуется отдельный проверенный план с обратной совместимостью и защитой Tutor Core. Массовый upgrade, reset, stamp и downgrade запрещены без обоснованного плана.

## Фоновый runtime

Helper сверяет имена и payload задач, регистрацию, схемы и immutable image ID. Worker и Beat переходят согласованно после проверки завершения задач. При изменении Poller старый экземпляр останавливается перед запуском нового, ожидающие обновления сохраняются. Журнал прерванного перехода проверяется перед следующей операцией. Второй Poller запускать нельзя.

Для ограниченных веб-изменений `ops/compose/production/web-only-release.json` фиксирует базовый SHA, контрольные суммы изменённых файлов и синтетической проверки. Изменения моделей, миграций, зависимостей и Tutor Core требуют отдельной процедуры.

## Откат

Проверьте готовность предыдущего слота, совместимость схемы и сохранённый набор фоновых процессов. Запустите штатный откат.

~~~bash
ssh boostudy-admin sudo -n /usr/local/sbin/boostudy-release-async start rollback
~~~

Проверьте unit через `wait`. При ошибке сначала изучите фактическое состояние и журнал unit. Helper проверяет image ID, возвращает upstream при неудачной проверке и восстанавливает записанный Worker/Beat bundle. DNS и данные не откатываются.

## Эксплуатация

Для read-only диагностики используйте Infrastructure Doctor и [Operations Center](operations-center.md). Восстановление описано в [Handbook](INFRASTRUCTURE_DEVELOPMENT_HANDBOOK.md). При инциденте сохраняйте образы, тома и исходные секреты.
