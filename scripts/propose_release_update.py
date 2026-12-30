#!/usr/bin/env python3
"""Create a Release Notes Inbox proposal and send the control card to the creator in @boostudy_bot."""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _read_text_arg(value: str | None, file_path: str | None) -> str:
    if file_path:
        return Path(file_path).read_text(encoding='utf-8').strip()
    return (value or '').strip()


def _detect_sha(explicit: str | None) -> str:
    if explicit:
        return explicit.strip()
    try:
        return subprocess.check_output(['git', 'rev-parse', '--short', 'HEAD'], cwd=ROOT, text=True).strip()
    except Exception:
        return ''


def main() -> int:
    parser = argparse.ArgumentParser(description='Send a release update proposal to creator in Telegram.')
    parser.add_argument('--version', help='Explicit version, e.g. 3.0.2')
    parser.add_argument('--bump', choices=['patch', 'minor'], help='Bump VERSION file before proposing')
    parser.add_argument('--title', required=True, help='Short Russian title')
    parser.add_argument('--students-text', help='Human-readable text for students')
    parser.add_argument('--students-file', help='Path to file with students text')
    parser.add_argument('--teachers-text', help='Human-readable text for teachers/tutors')
    parser.add_argument('--teachers-file', help='Path to file with teachers text')
    parser.add_argument('--parents-text', help='Human-readable text for parents')
    parser.add_argument('--parents-file', help='Path to file with parents text')
    parser.add_argument('--admins-text', '--admin-summary', dest='admins_text', help='Internal text for admins (chief_admin/admin)')
    parser.add_argument('--admins-file', help='Path to file with admins text')
    parser.add_argument('--sha', help='Git commit SHA')
    parser.add_argument('--no-send', action='store_true', help='Only create DB row without sending card')
    parser.add_argument('--draft-only', action='store_true', help='Alias for --no-send: strictly save draft without Telegram send')
    parser.add_argument('--allow-html', action='store_true', help='Skip legacy plain-text copy validator for Telegram HTML drafts')
    args = parser.parse_args()

    from wsgi import app
    from app.telegram.release_updates import (
        RELEASE_FEEDBACK_CTA,
        bump_version,
        create_proposal,
        read_version,
        validate_release_copy,
    )

    students_text = _read_text_arg(args.students_text, args.students_file)
    teachers_text = _read_text_arg(args.teachers_text, args.teachers_file)
    parents_text = _read_text_arg(args.parents_text, args.parents_file)
    admins_text = _read_text_arg(args.admins_text, args.admins_file)

    version = args.version
    if args.bump:
        version = bump_version(args.bump)
    if not version:
        version = read_version()

    if not args.allow_html:
        copy_errors = (
            validate_release_copy(students_text, field_name='text_students', version=version)
            + validate_release_copy(teachers_text, field_name='text_teachers', version=version)
        )
        if copy_errors:
            print('ERROR: Нарушены правила канонического стиля предложки:', file=sys.stderr)
            print('  Ожидаемый формат:', file=sys.stderr)
            print(f'    Вышло обновление {version} на boostudy.ru', file=sys.stderr)
            print('    ', file=sys.stderr)
            print('    - Первый пункт без точки в конце', file=sys.stderr)
            print('    - Второй пункт', file=sys.stderr)
            print('    ', file=sys.stderr)
            print(f'    {RELEASE_FEEDBACK_CTA}', file=sys.stderr)
            for err in copy_errors:
                print(f'  - {err}', file=sys.stderr)
            return 2

    sha = _detect_sha(args.sha)
    send_card = not (args.no_send or args.draft_only)

    with app.app_context():
        proposal = create_proposal(
            version=version,
            title=args.title,
            text_students=students_text,
            text_teachers=teachers_text,
            text_parents=parents_text,
            text_admins=admins_text,
            git_sha=sha,
            send_card=send_card,
            validate_copy=not args.allow_html,
        )
        print(
            f'PROPOSAL_CREATED id={proposal.id} version={proposal.version} '
            f'status={proposal.status} sent_count={proposal.sent_count} msg_id={proposal.creator_message_id}'
        )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
