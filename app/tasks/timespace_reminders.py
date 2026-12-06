"""Scheduled dispatcher for owner-private TimeSpace in-app reminders."""
from celery_app import celery


@celery.task(bind=True, max_retries=0, name="app.tasks.timespace_reminders.process_reminders_task")
def process_reminders_task(self, limit: int = 100):
    from app.timespace.flags import reminders_enabled
    from app.timespace.reminder_engine import process_reminders

    if not reminders_enabled():
        return {"enabled": False}
    return {"enabled": True, **process_reminders(limit=limit)}
