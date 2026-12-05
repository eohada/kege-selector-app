"""Delete one synthetic account from an explicitly allowlisted local test database."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR.parent))

from safety_gate import require_disposable_database


def main() -> int:
    parser = argparse.ArgumentParser(description='Remove one synthetic account from a disposable test database')
    parser.add_argument('username')
    parser.add_argument('--apply', action='store_true', help='Apply deletion to the exact allowlisted test database')
    parser.add_argument('--confirm-target', help='Exact database identity shown by the dry run')
    parser.add_argument('--reason', help='Short audit reason; required with --apply')
    args = parser.parse_args()

    database_url = os.environ.get('DATABASE_URL') or os.environ.get('SQLALCHEMY_DATABASE_URI') or ''
    try:
        identity = require_disposable_database(
            database_url,
            script_name='delete_user.py',
            apply=args.apply,
            confirm_target=args.confirm_target,
        )
    except (RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not args.apply:
        print(f'Dry run: would inspect {args.username!r} in {identity}; no database query was made.')
        return 0
    if not args.reason or len(args.reason.strip()) > 300 or re.search(
        r'(?i)(password|парол|token|токен|secret|секрет|api[_ -]?key)\s*[:=]', args.reason
    ):
        print('A non-sensitive audit reason of 1–300 characters is required.', file=sys.stderr)
        return 2
    if not re.match(r'^(qa|test)[_-]', args.username, re.IGNORECASE):
        print('Only usernames prefixed with qa_ or test_ can be deleted.', file=sys.stderr)
        return 2

    from app import create_app, db
    from core.db_models import AuditLog, User

    app = create_app()
    actual_identity = require_disposable_database(
        app.config.get('SQLALCHEMY_DATABASE_URI', ''),
        script_name='delete_user.py',
        apply=True,
        confirm_target=args.confirm_target,
    )
    if actual_identity != identity:
        print('Configured database changed after validation; refusing to continue.', file=sys.stderr)
        return 2
    with app.app_context():
        user = User.query.filter_by(username=args.username).first()
        if not user:
            print('Synthetic user not found.')
            return 1
        if set(user.roles()).intersection({'creator', 'chief_admin', 'admin'}):
            print('Privileged accounts cannot be deleted by this helper.', file=sys.stderr)
            return 2
        db.session.add(AuditLog(
            action='script_delete_user',
            entity='User',
            entity_id=user.id,
            status='success',
            meta_data=json.dumps({'source': 'delete_user.py', 'reason': args.reason.strip()}),
        ))
        db.session.delete(user)
        try:
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            print(f'Deletion failed ({type(exc).__name__}).', file=sys.stderr)
            return 1
        print('Synthetic user deleted from the allowlisted test database.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
