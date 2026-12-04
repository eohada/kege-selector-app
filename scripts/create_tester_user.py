"""Create or rotate a tester account in the sandbox environment only."""

from __future__ import annotations

import argparse
import getpass
import os
import re
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from werkzeug.security import generate_password_hash

from app import create_app, db
from core.db_models import User, moscow_now


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("username")
    args = parser.parse_args()
    username = args.username.strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,64}", username):
        parser.error("username must be 3-64 simple letters, digits, dot, underscore, or hyphen")
    if os.environ.get("ENVIRONMENT", "").lower() != "sandbox":
        parser.error("tester accounts can only be created in ENVIRONMENT=sandbox")

    password = getpass.getpass("Tester password (minimum 12 characters): ")
    confirm = getpass.getpass("Repeat password: ")
    if len(password) < 12 or password != confirm:
        parser.error("passwords must match and contain at least 12 characters")

    app = create_app()
    with app.app_context():
        user = User.query.filter_by(username=username).first()
        if user and user.role != "tester":
            print("Refusing to change an existing non-tester account")
            return 1
        if not user:
            user = User(
                username=username,
                role="tester",
                is_active=True,
                created_at=moscow_now(),
                password_hash=generate_password_hash(password),
                must_change_password=True,
            )
            db.session.add(user)
        else:
            user.password_hash = generate_password_hash(password)
            user.is_active = True
            user.must_change_password = True
            user.session_version = (user.session_version or 0) + 1
        db.session.commit()
    print(f"Tester account {username!r} is ready in sandbox; password was not displayed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
