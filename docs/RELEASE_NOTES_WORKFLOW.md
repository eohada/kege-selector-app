# Release Notes Inbox («Предложка обновлений»)

## Постоянное обязательное правило

После **каждого** боевого апдейта на `boostudy.ru`:
1. Поднять версию в корневом файле `VERSION`:
   - `patch` — для фиксов и небольших улучшений (`3.0.2` → `3.0.3`);
   - `minor` — для заметных новых фич (`3.0.2` → `3.1.0`).
2. Закинуть в предложку **две раздельные версии текста** — для учеников (`text_students`) и для преподавателей (`text_teachers`) — через `scripts/propose_release_update.py`.
3. **НИКОГДА не отменять предыдущие неотправленные черновики** при создании нового релиза — все прошлые черновики остаются в статусе `draft`, решение по ним принимает только создатель в ORISTERA Command Center.
4. Рассылка запускается владельцем через ORISTERA Command Center (`Платформа → Обновления`). В `@boostudy_bot` уходят два чистых превью с двумя кнопками (`Открыть в Command Center` и `Отклонить`).

## Жёсткие правила стиля (проверяются автоматически)

Для обеих версий текста (`text_students` и `text_teachers`):
- **Обязательная первая строка:** `Вышло обновление <version> на boostudy.ru`, затем пустая строка, затем живые пункты списка (`• ...`)
- **Живой человеческий язык:** коротко и по делу, без канцелярита и ИИ-штампов вроде «повысили стабильность», «улучшили пользовательский опыт», «оптимизировали работу системы»
- **Запрещены длинные тире (`—` и `–`):** вместо них используй обычный дефис `-`, запятые или разбивай мысль на две строки
- **Запрещены точки (`.`) в конце предложений и пунктов списка:** точки допустимы только внутри номеров версий (`3.0.3`), доменов (`boostudy.ru`) и чисел, но не в конце фраз или строк

Функция `validate_release_copy(text, version=...)` в `app/telegram/release_updates.py` автоматически вызывается в `scripts/propose_release_update.py` и отклоняет предложку с указанием проблемной строки, если правило нарушено.

## Запуск скрипта после релиза
```bash
python3 scripts/propose_release_update.py \
  --bump patch \
  --title "Короткий заголовок" \
  --students-text $'Вышло обновление 3.3.2 на boostudy.ru\n\n• Короткий живой пункт без тире и точек в конце' \
  --teachers-text $'Вышло обновление 3.3.2 на boostudy.ru\n\n• Короткий пункт для преподавателей без тире и точек в конце' \
  --sha "$(git rev-parse --short HEAD)"
```
Для явной версии используйте `--version X.Y.Z` вместо `--bump`.

## Внутреннее API для ORISTERA Command Center
Защита — тот же `TELEGRAM_MONITOR_TOKEN` (`Authorization: Bearer ...` или `X-Telegram-Monitor-Token`):
- `GET /internal/release-updates`
- `GET /internal/release-updates/<id>` (включая `deliveries` и `linked_recipients`)
- `PATCH /internal/release-updates/<id>`
- `POST /internal/release-updates/<id>/send` (`{audience, silent, target_user_ids, variant}`)
- `POST /internal/release-updates/<id>/schedule` (`{audience, silent, target_user_ids, variant, scheduled_for_tomsk}`)
- `POST /internal/release-updates/<id>/test-self` (`{variant, silent}` — не закрывает черновик)
- `POST /internal/release-updates/<id>/cancel`
- `POST /internal/release-updates/<id>/retry-failed`
