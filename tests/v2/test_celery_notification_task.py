from app.models import TelegramDelivery, UserNotification
from app.tasks.notifications import send_notification_task


def test_send_notification_task_creates_only_an_in_app_notification(app, role_users):
    with app.app_context():
        result = send_notification_task.run(
            role_users['student_user_id'],
            'Синтетическое уведомление для проверки',
            'qa_notice',
        )

        notification = UserNotification.query.filter_by(
            notification_id=result['notification_id'],
        ).one()

        assert result['status'] == 'sent'
        assert result['user_id'] == role_users['student_user_id']
        assert notification.kind == 'qa_notice'
        assert notification.title == 'Новое уведомление'
        assert notification.body == 'Синтетическое уведомление для проверки'
        assert TelegramDelivery.query.filter_by(notification_id=notification.notification_id).count() == 0
