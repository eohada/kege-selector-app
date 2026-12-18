# Выпуск и окружения

Единая процедура production находится в [Blue-Green runbook](blue-green-deploy.md). Для разработки и эксплуатации используйте [Handbook](INFRASTRUCTURE_DEVELOPMENT_HANDBOOK.md).

Production работает на `boostudy-admin`. `boostudy-prod` остаётся recovery-узлом без application writers. Повторный DNS cutover не требуется.

Публичный Sandbox, Admin и Production имеют отдельные базы и Redis. Для квалификации выпуска создаётся временный изолированный Sandbox с синтетическими данными. Его неизменяемый образ продвигается в production после проверки и приёмки.

Публичный Sandbox остаётся на отдельной версии и схеме. Не применяйте общую цепочку миграций, затрагивающую Tutor Core. Результаты репетиции и ограничения описаны в [технической передаче](technical-handoff.md).

Фактические версии и процедуры восстановления указаны в [Registry](infrastructure-registry.json) и [Release Manifest](production-release-manifest.json).
