"""Durable Telegram role preferences. Permissions are checked when the role is used."""
import logging

from sqlalchemy import CheckConstraint
from sqlalchemy.exc import SQLAlchemyError

from app.models import User, db
from app.telegram.sessions import SessionUnavailable

logger = logging.getLogger(__name__)


ROLES = ('teacher', 'tutor', 'student', 'parent', 'admin', 'creator')


class TelegramRolePreference(db.Model):
    __tablename__ = 'telegram_role_preferences'

    user_id = db.Column(db.Integer, db.ForeignKey('Users.id', ondelete='CASCADE'),
                        primary_key=True, autoincrement=False)
    role = db.Column(db.String(20), nullable=False)
    __table_args__ = (CheckConstraint("role IN ('teacher','tutor','student','parent','admin','creator')",
                                     name='ck_telegram_role_preference'),)


def preferred_role(user_id):
    try:
        row = db.session.get(TelegramRolePreference, user_id, populate_existing=True)
        if not row:
            return None
        from app.telegram.application import available_contexts
        user = db.session.get(User, user_id, populate_existing=True)
        return row.role if user and user.is_active and row.role in available_contexts(user) else None
    except SQLAlchemyError as exc:
        logger.exception("Telegram role preference read failed: %s", type(exc).__name__)
        db.session.rollback()
        raise SessionUnavailable('role_store_unavailable') from exc


def remember_role(user_id, role):
    if role not in ROLES:
        raise ValueError('Invalid Telegram role')
    try:
        dialect = db.session.get_bind().dialect.name
        if dialect == 'postgresql':
            from sqlalchemy.dialects.postgresql import insert
        elif dialect == 'sqlite':
            from sqlalchemy.dialects.sqlite import insert
        else:
            raise RuntimeError('Unsupported Telegram role store')
        statement = insert(TelegramRolePreference).values(user_id=user_id, role=role)
        db.session.execute(statement.on_conflict_do_update(index_elements=['user_id'], set_={'role': role}))
        db.session.commit()
    except SQLAlchemyError as exc:
        logger.exception("Telegram role preference read failed: %s", type(exc).__name__)
        db.session.rollback()
        raise SessionUnavailable('role_store_unavailable') from exc
