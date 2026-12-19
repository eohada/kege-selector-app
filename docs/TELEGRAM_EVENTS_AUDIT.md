# Аудит событий уведомлений Telegram (`app/telegram/registry.py`)

Проверка выполнена по реальным `.py`-ссылкам в `app/` и `core/` (без `__pycache__`, `registry.py`, `notification_templates.py`, `user_notify.py`, `family_access.py`, `handlers.py`).

## Сводка
- **Всего зарегистрировано:** 54 типа событий
- **Активных (живых):** **40** (включая починенный `bug_report_reply` / `support_public_reply`)
- **Починено в этом цикле:** **1** (`bug_report_reply` — добавлена постановка в `TelegramDeliveries` при ответе поддержки в `app/telegram/support.py`)
- **Убрано из активных / переведено в `retired`:** **14** (11 ранее выведенных + 3 мёртвых без продюсеров: `family_link_revoked`, `assignment_deadline_24h`, `assignment_deadline_1h`)

## Активные (живые) события (40)
| Ключ | Статус | Где вызывается |
|------|--------|----------------|
| `system_critical_error` | Живое | `app/notifications/service.py` |
| `operational_alert` | Живое | `app/services/telegram_notifications.py`, `app/students/routes.py`, `app/telegram/role_management.py` |
| `system_errors` | Живое | `app/api/routes.py`, `app/utils/db_migrations.py`, `core/db_models.py` |
| `lesson_reminder_response` | Живое | `app/telegram/lesson_rsvp.py`, `app/telegram/notifications.py` |
| `bug_report_reply` | **Починено** | `app/telegram/support.py`, `app/telegram/mini_app.py`, `app/telegram/notifications.py` |
| `lesson_scheduled` | Живое | `app/schedule/routes.py`, `app/schedule/telegram_commands.py`, `app/api/routes.py` |
| `lesson_batch_scheduled` | Живое | `app/schedule/routes.py`, `app/schedule/telegram_commands.py`, `app/telegram/batching.py` |
| `lesson_rescheduled` | Живое | `app/schedule/routes.py`, `app/schedule/telegram_commands.py`, `app/telegram/delivery.py` |
| `lesson_cancelled` | Живое | `app/schedule/routes.py`, `app/schedule/recurrence_service.py`, `app/schedule/telegram_commands.py` |
| `lesson_reminder` | Живое | `app/services/telegram_notifications.py`, `app/schedule/routes.py` |
| `lesson_reminder_30` | Живое | `app/tasks/telegram_lesson_reminders.py`, `app/telegram/reminders.py` |
| `lesson_reminder_60` | Живое | `app/telegram/reminders.py` |
| `lesson_started` | Живое | `app/lessons/routes.py`, `app/schedule/routes.py`, `app/students/routes.py` |
| `lesson_started_student` | Живое | `app/telegram/lesson_events.py`, `app/telegram/notifications.py` |
| `lesson_material_added` | Живое | `app/lessons/routes.py`, `app/lessons/lesson_socket.py` |
| `lesson_finished` | Живое | `app/lessons/routes.py`, `app/lessons/lesson_socket.py` |
| `assignment_assigned` | Живое | `app/assignments/routes.py`, `app/assignments/telegram_builder.py`, `app/notifications/service.py` |
| `teacher_homework_submitted` | Живое | `app/assignments/routes.py`, `app/telegram/v3/screens/teacher_student_notifications.py` |
| `homework_submitted` | Живое | `app/assignments/routes.py`, `app/services/telegram_notifications.py` |
| `homework_checked` | Живое | `app/services/telegram_notifications.py`, `app/telegram/mini_app.py` |
| `homework_returned` | Живое | `app/telegram/notifications.py`, `app/telegram/mini_app.py` |
| `assignment_deadline` | Живое | `app/tasks/telegram_deadlines.py`, `app/assignments/routes.py`, `app/telegram/reminders.py` |
| `assignment_overdue` | Живое | `app/tasks/telegram_workspace_reminders.py`, `app/telegram/reminders.py` |
| `review_queue` | Живое | `app/assignments/routes.py`, `app/lessons/routes.py` |
| `teacher_hw_note_reminder` | Живое | `app/telegram/delivery.py`, `app/telegram/notifications.py` |
| `lesson_comment` | Живое | `app/assignments/routes.py`, `app/lessons/routes.py`, `app/notifications/service.py` |
| `lesson_balance_changed` | Живое | `app/billing/routes.py`, `app/lessons/routes.py`, `app/students/routes.py` |
| `low_lessons` | Живое | `app/billing/routes.py`, `app/lessons/lifecycle.py` |
| `package_exhausted` | Живое | `app/telegram/delivery.py`, `app/telegram/notifications.py` |
| `family_link_created` | Живое | `app/admin/family_management.py`, `app/notifications/service.py` |
| `family_link_confirmed` | Живое | `app/admin/family_management.py`, `app/notifications/service.py` |
| `family_learning_comment` | Живое | `app/family_comments.py`, `app/telegram/delivery.py` |
| `child_digest` | Живое | `app/telegram/v3/router.py`, `app/telegram/v3/screens/parent.py` |
| `workspace_digest` | Живое | `app/tasks/telegram_workspace_digest.py`, `app/telegram/digests.py` |
| `daily_digest` | Живое | `app/tasks/telegram_daily_digest.py`, `app/telegram/digests.py` |
| `personal_task_due` | Живое | `app/telegram/reminders.py`, `app/telegram/workspace.py` |
| `achievement` | Живое | `app/assignments/routes.py`, `app/lessons/routes.py` |
| `news` | Живое | `app/tasks/telegram_broadcast.py`, `app/telegram/v3/screens/broadcast.py` |
| `announcement` | Живое | `app/telegram/v3/screens/broadcast.py` |
| `broadcast` | Живое | `app/telegram/v3/screens/broadcast.py`, `app/admin/remote_admin_api.py` |

## Убранные / выведенные события (`retired`, 14)
- **Переведены в `retired` в этом аудите (0 продюсеров в коде):** `family_link_revoked`, `assignment_deadline_24h`, `assignment_deadline_1h`.
- **Ранее выведены (`retired`):** `new_gradebook_entry`, `subscription_expiring`, `package_expiring`, `payment_received`, `schedule_conflict`, `system_announcement`, `user_linked_telegram`, `streak_saved`, `streak_broken`, `parent_weekly_digest`, `monthly_report`.
