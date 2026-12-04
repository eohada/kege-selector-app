"""Seed a disposable local user pool without shared credentials or user deletion."""

from __future__ import annotations

import os
import secrets

from werkzeug.security import generate_password_hash

from app import create_app, db
from core.db_models import User


TARGET_ACCOUNTS = (
    ("creator", "creator", "creator@boostudy.local"),
    ("admin_1", "admin", "admin1@boostudy.local"),
    ("admin_2", "admin", "admin2@boostudy.local"),
    ("admin_3", "admin", "admin3@boostudy.local"),
    ("teacher_1", "teacher", "teacher1@boostudy.local"),
    ("teacher_2", "teacher", "teacher2@boostudy.local"),
    ("teacher_3", "teacher", "teacher3@boostudy.local"),
    ("student_1", "student", "student1@boostudy.local"),
    ("student_2", "student", "student2@boostudy.local"),
    ("student_3", "student", "student3@boostudy.local"),
    ("parent_1", "parent", "parent1@boostudy.local"),
    ("parent_2", "parent", "parent2@boostudy.local"),
    ("parent_3", "parent", "parent3@boostudy.local"),
    ("tester_1", "tester", "tester1@boostudy.local"),
    ("tester_2", "tester", "tester2@boostudy.local"),
    ("tester_3", "tester", "tester3@boostudy.local"),
)


def cleanup_and_seed_user_pool() -> int:
    environment = (os.environ.get("ENVIRONMENT") or "").strip().lower()
    if environment not in {"local", "development", "dev", "sandbox"}:
        raise RuntimeError("The disposable user pool is restricted to local or sandbox environments")
    if os.environ.get("BOOSTUDY_ENABLE_DEMO_USER_POOL") != "1":
        raise RuntimeError("Set BOOSTUDY_ENABLE_DEMO_USER_POOL=1 to seed the disposable user pool")

    app = create_app()
    with app.app_context():
        changed = 0
        try:
            for username, role, email in TARGET_ACCOUNTS:
                user = User.query.filter_by(username=username).first()
                if user and user.role != role:
                    raise RuntimeError("Existing account role does not match the demo pool")
                if not user:
                    user = User(username=username, role=role, email=email, is_active=True)
                    db.session.add(user)
                else:
                    user.email = email
                    user.is_active = True
                    user.session_version = (user.session_version or 0) + 1
                user.password_hash = generate_password_hash(secrets.token_urlsafe(32))
                user.must_change_password = True
                changed += 1
            db.session.commit()
        except Exception:
            db.session.rollback()
            raise
    print(f"Disposable local user pool is ready ({changed} accounts); no credentials were displayed or persisted in plaintext.")
    return 0


if __name__ == "__main__":
    raise SystemExit(cleanup_and_seed_user_pool())
