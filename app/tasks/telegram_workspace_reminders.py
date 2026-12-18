"""Queue optional workspace lesson reminders through the existing Celery runtime."""
from celery_app import celery


@celery.task(name='app.tasks.telegram_workspace_reminders.workspace_reminders_task')
def workspace_reminders_task():
    from app.telegram.reminders import produce_lesson_reminders
    return {'queued': produce_lesson_reminders()}
