"""Optional local-only creator bootstrap; never resets an existing account."""

import os

from werkzeug.security import generate_password_hash

from app.models import User, UserProfile, UserRole, db


RESERVED_CREATOR_USERNAME = 'creator'


def ensure_reserved_creator() -> User | None:
    """Create a local creator only when explicitly enabled with a supplied password."""
    environment = (os.environ.get('ENVIRONMENT') or 'local').strip().lower()
    enabled = (os.environ.get('BOOSTUDY_LOCAL_CREATOR_BOOTSTRAP') or '').strip().lower() in {
        '1', 'true', 'yes', 'on',
    }
    password = os.environ.get('RESERVED_CREATOR_PASSWORD') or ''
    if environment not in {'local', 'development', 'dev'} or not enabled or len(password) < 12:
        return None

    username = (os.environ.get('RESERVED_CREATOR_USERNAME') or RESERVED_CREATOR_USERNAME).strip()
    user = User.query.filter_by(username=username).first()
    if user is not None:
        if (user.role or '').lower() != 'creator':
            return None
        return user

    user = User(
        username=username,
        email=(os.environ.get('RESERVED_CREATOR_EMAIL') or '').strip() or None,
        role='creator',
        password_hash=generate_password_hash(password),
        is_active=True,
    )
    db.session.add(user)
    db.session.flush()
    db.session.add(UserRole(user_id=user.id, role='creator'))
    if user.profile is None:
        db.session.add(UserProfile(user_id=user.id, first_name='Creator'))
    db.session.commit()
    return user


def is_reserved_creator(user: User | None) -> bool:
    return bool(user and user.username == RESERVED_CREATOR_USERNAME)
