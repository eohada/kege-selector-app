"""Run the opt-in workspace digest scheduler through the existing Celery beat."""
from celery_app import celery


@celery.task(name='app.tasks.telegram_workspace_digest.workspace_digest_task')
def workspace_digest_task():
    from app.telegram.sessions import ecosystem_enabled
    if not ecosystem_enabled():
        return {'queued': 0}
    from app.telegram.digests import produce_digests
    return {'queued': produce_digests()}
