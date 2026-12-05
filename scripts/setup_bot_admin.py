#!/usr/bin/env python3
"""Enable BotAdmin for one explicit privileged account in a disposable local test database."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env', override=False)
except ImportError:
    pass

from safety_gate import require_disposable_database


def main() -> int:
    parser = argparse.ArgumentParser(description='Enable BotAdmin for one account in an allowlisted test database')
    parser.add_argument('--user-id', type=int, required=True)
    parser.add_argument('--apply', action='store_true', help='Apply to the exact allowlisted test database')
    parser.add_argument('--confirm-target', help='Exact database identity from the dry run')
    parser.add_argument('--reason', help='Short audit reason; required with --apply')
    args = parser.parse_args()
    database_url = os.environ.get('DATABASE_URL') or os.environ.get('SQLALCHEMY_DATABASE_URI') or ''
    try:
        identity = require_disposable_database(
            database_url,
            script_name='setup_bot_admin.py',
            apply=args.apply,
            confirm_target=args.confirm_target,
        )
    except (RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not args.apply:
        print(f'Dry run: would inspect user ID {args.user_id} in {identity}; no database query was made.')
        return 0
    if not args.reason or not args.reason.strip() or len(args.reason) > 300:
        print('A short audit reason is required.', file=sys.stderr)
        return 2

    from app import create_app, db
    from app.models import User, BotAdmin
    from core.db_models import AuditLog

    app = create_app()
    actual_identity = require_disposable_database(
        app.config.get('SQLALCHEMY_DATABASE_URI', ''),
        script_name='setup_bot_admin.py',
        apply=True,
        confirm_target=args.confirm_target,
    )
    if actual_identity != identity:
        print('Configured database changed after validation; refusing to continue.', file=sys.stderr)
        return 2

    with app.app_context():
        user = db.session.get(User, args.user_id)
        if not user or not user.is_active or not set(user.roles()).intersection({'creator', 'chief_admin', 'admin'}):
            print('An active privileged account with that ID was not found.', file=sys.stderr)
            return 2
        bot_admin = BotAdmin.query.filter_by(user_id=user.id).first()
        if bot_admin:
            bot_admin.is_active = True
        else:
            db.session.add(BotAdmin(user_id=user.id, is_active=True))
        db.session.add(AuditLog(
            action='bot_admin_enabled',
            entity='BotAdmin',
            entity_id=user.id,
            status='success',
            meta_data=json.dumps({'source': 'setup_bot_admin.py', 'reason': args.reason.strip()}),
        ))
        try:
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            print(f'BotAdmin update failed ({type(exc).__name__}).', file=sys.stderr)
            return 1
    print('BotAdmin access enabled for the selected test account.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
