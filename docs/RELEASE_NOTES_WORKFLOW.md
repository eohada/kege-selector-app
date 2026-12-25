# Release Notes Inbox («Предложка обновлений»)

После каждого пользовательского релиза на `boostudy.ru` агент отправляет черновик обновления в `@boostudy_bot` лично создателю (`role='creator'`) в виде **двух отдельных превью-сообщений**:
1. `[Превью vX.Y.Z · Ученикам]` — чистый текст `text_students`.
2. `[Превью vX.Y.Z · Преподавателям]` — чистый текст `text_teachers` + inline-кнопки выбора аудитории (`Только ученикам` / `Только преподавателям` / `Обе версии (всем)` / `Выбрать получателей`), переключатель `Тихая: ВКЛ/ВЫКЛ`, `Запланировать` (`Asia/Tomsk` → UTC), `Отклонить` и `Список (/updates)`.

## Запуск скрипта после релиза
```bash
python3 scripts/propose_release_update.py \
  --version 3.0.2 \
  --title "Короткий заголовок" \
  --students-text "Текст для учеников..." \
  --teachers-text "Текст для преподавателей..." \
  --sha "$(git rev-parse --short HEAD)"
```
Для следующих релизов используйте `--bump patch` или `--bump minor`, чтобы автоматически обновить `VERSION`.

## Внутреннее API для ORISTERA Command Center
Защита — тот же `TELEGRAM_MONITOR_TOKEN` (`Authorization: Bearer ...` или `X-Telegram-Monitor-Token`):
- `GET /internal/release-updates`
- `GET /internal/release-updates/<id>` (включая `deliveries` и `linked_recipients`)
- `PATCH /internal/release-updates/<id>`
- `POST /internal/release-updates/<id>/send` (`{audience, silent, target_user_ids, variant}`)
- `POST /internal/release-updates/<id>/schedule` (`{audience, silent, target_user_ids, variant, scheduled_for_tomsk}`)
- `POST /internal/release-updates/<id>/cancel`
- `POST /internal/release-updates/<id>/retry-failed`
