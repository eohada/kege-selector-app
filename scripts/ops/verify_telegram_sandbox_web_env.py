#!/usr/bin/env python3
"""Validate the root-only Web credential file without displaying its contents."""
import argparse
import os
import re
import stat
import sys


DEFAULT_PATH = '/etc/boostudy-redis/oristera-sandbox-telegram-web.env'
KEYS = {'TELEGRAM_BOT_TOKEN', 'TELEGRAM_BOT_USERNAME', 'TELEGRAM_MINI_APP_ALLOWLIST_CHAT_IDS'}


def validate(path, *, owner_uid=0):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != owner_uid or stat.S_IMODE(info.st_mode) != 0o600:
            raise ValueError('Unprotected credential file')
        raw = stream.read(16385)
    if len(raw) > 16384:
        raise ValueError('Invalid credential file')
    values = {}
    for line in raw.decode('ascii').splitlines():
        if not line or line.startswith('#'):
            continue
        key, separator, value = line.partition('=')
        if not separator or key not in KEYS or key in values:
            raise ValueError('Invalid credential file')
        values[key] = value
    if set(values) != KEYS:
        raise ValueError('Incomplete credential file')
    if not re.fullmatch(r'[0-9]{5,16}:[A-Za-z0-9_-]{30,80}', values['TELEGRAM_BOT_TOKEN']):
        raise ValueError('Invalid bot token format')
    if not re.fullmatch(r'(?=.{5,32}\Z)[A-Za-z][A-Za-z0-9_]*[Bb][Oo][Tt]', values['TELEGRAM_BOT_USERNAME']):
        raise ValueError('Invalid bot username format')
    ids = values['TELEGRAM_MINI_APP_ALLOWLIST_CHAT_IDS'].split(',')
    if (not ids or len(ids) != len(set(ids)) or any(not re.fullmatch(r'[1-9][0-9]{0,18}', item)
            or int(item) > 2**63 - 1 for item in ids)):
        raise ValueError('Invalid pilot allowlist')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--file', default=DEFAULT_PATH)
    args = parser.parse_args()
    try:
        validate(args.file)
    except (OSError, ValueError, UnicodeError):
        print('Sandbox Web credential file: FAIL', file=sys.stderr)
        return 1
    print('Sandbox Web credential file: PASS')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
