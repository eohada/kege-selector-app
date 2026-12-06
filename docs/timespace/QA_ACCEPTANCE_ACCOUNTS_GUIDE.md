# BooStudy — Руководство по постоянным тестовым аккаунтам приёмки

Инструкция по безопасному созданию, наполнению, обновлению и восстановлению двух постоянных QA-аккаунтов (`qa_accept_teacher` и `qa_accept_student`) и пула из 15 синтетических учеников (`qa_accept_pool_01..15`) для совместной ручной приёмки.

---

## 1. Учётные записи и правила безопасности

- **Преподаватель (роль `tutor`):** `qa_accept_teacher` (`qa.accept.teacher@qa.example.invalid`)
- **Основной ученик (роль `student`, баланс `24`):** `qa_accept_student` (`qa.accept.student@qa.example.invalid`)
- **Дополнительный пул (15 синтетических учеников):** `qa_accept_pool_01..15` (`@qa.example.invalid`), привязаны через `Student.mentor_id`, `TeacherStudent` и `Enrollment`.
- **Изоляция и безопасность:**
  - Пароли **не хранятся в репозитории** и задаются индивидуально при запуске CLI (через переменные окружения или `--generate-passwords`).
  - Вне `local` запрещены пароли короче 14 символов, одинаковые пароли преподавателя/ученика и старый локальный шаблон.
  - Аккаунты создаются без прав администратора (`tutor`/`student`), помечаются `is_qa_pool=True` (исключены из регулярной статистики `regular_students_count` в `_regular_student_filter()`), используют фиктивные контакты `@qa.example.invalid`, без Telegram ID и без реальных платежей.
  - Автоматический сид при старте приложения отсутствует (`scripts/manage_qa_accounts.py` запускается только вручную).

---

## 2. Первичное развёртывание и приёмка на согласованном серверном окружении

Рекомендуется отдельный серверный QA/staging-контур со своей PostgreSQL и Redis, максимально близкой к production.

### Шаг А. Переменные окружения по сервисам
Для production feature flags задаются только в runtime-файле веб-сервисов `.env.web_runtime`. Worker и Beat получают флаги напоминаний из отдельных `.env.worker` и `.env.beat`:
```env
BOOSTUDY_TIMESPACE_PROD_OPT_IN=1
BOOSTUDY_TIMESPACE_PERSONAL_ENABLED=1
BOOSTUDY_TIMESPACE_STUDENT_V4_ENABLED=1
BOOSTUDY_TIMESPACE_TEACHER_V5_ENABLED=1
BOOSTUDY_TIMESPACE_REMINDERS_ENABLED=1
# Только для `.env.worker` и `.env.beat`:
TIMESPACE_REMINDERS_WORKER_ENABLED=1
# Только для `.env.beat`:
TIMESPACE_REMINDERS_BEAT_SECONDS=15
```
Feature flags веб-приложения глобальные: отдельного ограничения на QA-пользователей в текущем коде нет. При их включении новое расписание доступно всем подходящим преподавателям и ученикам. Пересоздание только web-слотов не обновляет Celery. Worker и единственный Beat обновляются отдельно через их service-specific Compose-конфигурации; не пересоздавайте их из общего `.env`.

### Шаг Б. Проверка миграций и готовности
```bash
flask db upgrade -d migrations
curl -fsS https://<qa-host>/ready
```
- Миграция `20261205_video_learning.py` защищена идемпотентными проверками существования таблиц и индексов (`sa.inspect`), поэтому не падает с `DuplicateTable: video_learning_courses` при обновлении существующей схемы.
- Предупреждение: историческая цепочка `flask db upgrade head` с **полностью пустой** БД по-прежнему останавливается на старой миграции `TheoryGroups -> ExamCourses`; на действующей базе сервера (где `ExamCourses` уже создана) цепочка от `typing_lab_core_20261107` до `video_learning_core_20261205` проходит чисто.

### Шаг В. Создание и наполнение QA-аккаунтов
```bash
venv/bin/python scripts/manage_qa_accounts.py init \
  --env production \
  --allow-production-qa \
  --expected-db-host db \
  --expected-db-name boostudy_prod \
  --json
```
Перед запуском проверьте, что процесс использует именно production runtime и ожидаемую PostgreSQL-базу. Пароли передаются из локального защищённого хранилища через зашифрованный SSH stdin; не вводите их в shell-команду или историю, не печатайте в лог и не используйте `--generate-passwords --credentials-out` на сервере. Записывайте файл с доступом только владельца на его компьютере.

---

## 3. Ежедневная работа, ближайший совместный урок и восстановление

| Действие | Команда | Поведение |
| :--- | :--- | :--- |
| Проверка состояния и ID уроков | `venv/bin/python scripts/manage_qa_accounts.py status --json` | Показывает текущие количества уроков, баланс, XP/уровень и ID целевых уроков |
| Идемпотентное до-наполнение | `venv/bin/python scripts/manage_qa_accounts.py seed --env qa` | Добавляет недостающие записи без дубликатов и не перезаписывает результаты ручных тестов |
| Срочный совместный урок через N мин | `venv/bin/python scripts/manage_qa_accounts.py soon-lesson --env qa --in-minutes 10` | Ставит/переносит урок `[QA Скоро начало]` на `+10` минут, выдаёт `/lesson/<id>/room` |
| Обновление будущих дат | `venv/bin/python scripts/manage_qa_accounts.py refresh-dates --env qa` | Актуализирует относительный горизонт расписания и личных блоков без сброса данных |
| Полный сброс QA-данных и повторный сид | `venv/bin/python scripts/manage_qa_accounts.py reset --env qa --confirm-reset` | Хирургически удаляет **только** записи `qa_accept_*` (чужих пользователей не трогает) и пересоздаёт наполнение от текущей даты |
