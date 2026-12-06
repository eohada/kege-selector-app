"""Local-only notification acceptance check using a synthetic fixture account."""
from __future__ import annotations

import os
import secrets
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(BASE_DIR, '.env'))
except ImportError:
    pass

os.environ["DISABLE_BACKGROUND_WORKERS"] = "1"

from app import create_app, db
from app.models import User, UserProfile, UserNotification, TelegramDelivery
from app.notifications.service import notify_user
from app.telegram.config import get_dev_allowlist_chat_ids, is_delivery_permitted
from app.telegram.delivery import claim_due_deliveries, deliver_one
from scripts.safety_gate import require_configured_mutation_target


def run_acceptance():
    app = create_app()
    with app.app_context():
        require_configured_mutation_target(app.config['SQLALCHEMY_DATABASE_URI'], script_name="e2e_live_acceptance.py")
        assert not app.config.get('_ASSIGNMENT_NOTIFY_WORKER_STARTED')
        assert not app.config.get('_LESSON_AUTO_COMPLETE_WORKER_STARTED')
        print("=" * 60)
        print("BooStudy Notifications — local dry-run acceptance")
        print("=" * 60)

        allowlist = get_dev_allowlist_chat_ids()
        from werkzeug.security import generate_password_hash
        fake_chat_id = secrets.randbelow(2_000_000_000) + 1
        while fake_chat_id in allowlist:
            fake_chat_id = secrets.randbelow(2_000_000_000) + 1
        suffix = secrets.token_hex(8)
        student = User(
            username=f"qa_notification_{suffix}",
            email=f"qa_notification_{suffix}@test.local",
            password_hash=generate_password_hash(secrets.token_urlsafe(32)),
            role='student',
            is_active=True,
            is_qa_pool=True,
            is_demo_user=False,
        )
        db.session.add(student)
        db.session.flush()
        st_prof = UserProfile(user_id=student.id, telegram_chat_id=fake_chat_id, telegram_notifications_enabled=True)
        db.session.add(st_prof)
        db.session.commit()

        assert not is_delivery_permitted(fake_chat_id)
        print("✓ Synthetic fixture chat is not allowlisted")

        notify_user(
            student.id,
            kind='assignment_assigned',
            title='Новая домашняя работа',
            body='Домашняя работа: 5 заданий. Срок сдачи: завтра.',
            link_url='/tasks',
            meta={'tasks_count': 5, 'assignment_title': 'Домашняя работа №5'}
        )
        db.session.commit()

        sim_delivery = TelegramDelivery.query.filter_by(user_id=student.id).order_by(TelegramDelivery.delivery_id.desc()).first()
        assert sim_delivery is not None, f"Simulated delivery row for student {student.id} must exist!"
        print(f"✓ Enqueued simulated delivery #{sim_delivery.delivery_id} (kind={sim_delivery.kind})")

        claimed_ids = claim_due_deliveries(limit=10)
        assert sim_delivery.delivery_id in claimed_ids, f"Synthetic delivery {sim_delivery.delivery_id} was not claimed"
        result = deliver_one(sim_delivery.delivery_id)
        db.session.commit()
        db.session.refresh(sim_delivery)
        print(f"✓ Simulated delivery #{sim_delivery.delivery_id} reached terminal status: '{sim_delivery.status}'")
        assert result.get('status') == 'simulated', f"Expected dry-run result, got: {result.get('status')}"
        assert sim_delivery.status == 'simulated', f"Expected status='simulated', got: {sim_delivery.status}"
        assert '[dev_dry_run]' in sim_delivery.last_error

        sim_user_notif = db.session.get(UserNotification, sim_delivery.notification_id)
        assert sim_user_notif.telegram_sent is False, "UserNotification.telegram_sent must be False for simulated delivery"
        print(f"✓ Delivery #{sim_delivery.delivery_id} verified 'simulated', UserNotification.telegram_sent=False")

        print("\n" + "=" * 60)
        print("ALL LOCAL DRY-RUN ACCEPTANCE CHECKS PASSED")
        print("=" * 60)

if __name__ == '__main__':
    run_acceptance()
