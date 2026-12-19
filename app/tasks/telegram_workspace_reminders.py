"""Queue workspace lesson and assignment reminders through the existing Celery runtime."""
import os

from celery_app import celery


@celery.task(name='app.tasks.telegram_workspace_reminders.workspace_reminders_task')
def workspace_reminders_task():
    from app.telegram.reminders import (produce_assignment_overdue, produce_lesson_reminders,
                                        produce_personal_task_reminders)
    result = {'queued': produce_lesson_reminders(), 'personal_tasks_queued': produce_personal_task_reminders(),
              'overdue_queued': produce_assignment_overdue(), 'deadlines_queued': 0}
    if os.environ.get('TELEGRAM_DEADLINE_REMINDERS_DISABLED', '').strip().lower() not in ('1', 'true', 'yes'):
        from app.tasks.telegram_deadlines import produce_deadline_reminders
        deadlines = produce_deadline_reminders()
        if not deadlines['ok']:
            raise RuntimeError('Workspace deadline reminder generation failed')
        result['deadlines_queued'] = deadlines['sent']
    return result
