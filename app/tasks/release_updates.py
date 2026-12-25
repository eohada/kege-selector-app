"""Celery beat task that dispatches scheduled release update proposals."""
from celery_app import celery


@celery.task(name='app.tasks.release_updates.process_scheduled_release_updates_task')
def process_scheduled_release_updates_task() -> dict:
    from app.telegram.release_updates import process_scheduled_release_updates
    sent = process_scheduled_release_updates()
    return {'ok': True, 'dispatched': sent}
