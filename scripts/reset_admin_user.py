"""Provision or recover one synthetic account in an allowlisted local test database."""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sys

from safety_gate import require_disposable_database


SAFE_ROLES = {'student', 'parent', 'tutor', 'teacher', 'tester'}
SECRET_RE = re.compile(r'(?i)(password|парол|token|токен|secret|секрет|api[_ -]?key)\s*[:=]')
EMAIL_RE = re.compile(r'^[^\s@]+@[^\s@]+\.[^\s@]+$')


def main() -> int:
    parser = argparse.ArgumentParser(description='Provision or recover a synthetic user in a disposable test database')
    parser.add_argument('--username', required=True)
    parser.add_argument('--email', required=True)
    parser.add_argument('--role', choices=sorted(SAFE_ROLES), default='student')
    parser.add_argument('--reason', help='Short audit reason; required with --apply')
    parser.add_argument('--apply', action='store_true', help='Write only to the exact allowlisted test database')
    parser.add_argument('--confirm-target', help='Exact database identity from the dry run')
    args = parser.parse_args()

    database_url = os.environ.get('DATABASE_URL') or os.environ.get('SQLALCHEMY_DATABASE_URI') or ''
    try:
        identity = require_disposable_database(
            database_url,
            script_name='reset_admin_user.py',
            apply=args.apply,
            confirm_target=args.confirm_target,
        )
    except (RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not re.match(r'^(qa|test)[_-]', args.username, re.IGNORECASE):
        print('Only usernames prefixed with qa_ or test_ are accepted.', file=sys.stderr)
        return 2
    if not EMAIL_RE.fullmatch(args.email):
        print('A valid recovery email is required.', file=sys.stderr)
        return 2
    if not args.apply:
        print(f'Dry run: would recover {args.username!r} as {args.role} in {identity}; no database query was made.')
        return 0
    if not args.reason or len(args.reason.strip()) > 300 or SECRET_RE.search(args.reason):
        print('A non-sensitive audit reason of 1–300 characters is required.', file=sys.stderr)
        return 2

    from app import create_app, db
    from core.db_models import AuditLog, User, UserRole
    from werkzeug.security import generate_password_hash

    app = create_app()
    actual_identity = require_disposable_database(
        app.config.get('SQLALCHEMY_DATABASE_URI', ''),
        script_name='reset_admin_user.py',
        apply=True,
        confirm_target=args.confirm_target,
    )
    if actual_identity != identity:
        print('Configured database changed after validation; refusing to continue.', file=sys.stderr)
        return 2

    with app.app_context():
        user = User.query.filter_by(username=args.username).first()
        email_owner = User.query.filter_by(email=args.email).first()
        if email_owner and (user is None or email_owner.id != user.id):
            print('Recovery email is already assigned to another account.', file=sys.stderr)
            return 2
        if user and set(user.roles()).intersection({'creator', 'chief_admin', 'admin'}):
            print('Privileged accounts cannot be changed by this helper.', file=sys.stderr)
            return 2
        created = user is None
        if user is None:
            user = User(username=args.username, email=args.email, role=args.role, is_active=True)
            db.session.add(user)
            db.session.flush()
        user.email = args.email
        user.role = args.role
        user.is_active = True
        user.password_hash = generate_password_hash(secrets.token_urlsafe(48))
        user.must_change_password = True
        user.session_version = int(user.session_version or 0) + 1
        UserRole.query.filter_by(user_id=user.id).delete(synchronize_session=False)
        db.session.add(UserRole(user_id=user.id, role=args.role))
        db.session.add(AuditLog(
            action='script_user_recovery',
            entity='User',
            entity_id=user.id,
            status='success',
            meta_data=json.dumps({'source': 'reset_admin_user.py', 'reason': args.reason.strip()}),
        ))
        try:
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            print(f'Account update failed ({type(exc).__name__}).', file=sys.stderr)
            return 1

        from app.auth.routes import send_password_reset_link
        recovery_sent = bool(send_password_reset_link(user))
        print(f"Synthetic account {'created' if created else 'recovered'}; recovery email {'sent' if recovery_sent else 'not sent'}.")
        if not recovery_sent:
            print('The user can retry through the standard password recovery flow.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
