"""Async notification tasks."""
from celery_app import celery


@celery.task(bind=True, max_retries=3, default_retry_delay=30)
def send_notification_task(self, user_id: int, message: str, notification_type: str = 'info'):
    """Create an in-app notification without dispatching external messages."""
    try:
        from app.models import UserNotification, db

        notification = UserNotification(
            user_id=user_id,
            kind=(notification_type or 'generic').strip() or 'generic',
            title='Новое уведомление',
            body=message,
        )
        db.session.add(notification)
        db.session.commit()
        return {
            'status': 'sent',
            'user_id': user_id,
            'notification_id': notification.notification_id,
        }
    except Exception as exc:
        self.retry(exc=exc)
