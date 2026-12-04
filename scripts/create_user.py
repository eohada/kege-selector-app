#!/usr/bin/env python3
"""One-time local first-user setup; production web setup is deliberately disabled."""
import argparse
import getpass
import ipaddress
import os
import sys
from urllib.parse import urlsplit

import requests


def _validate_local_endpoint(value: str) -> str:
    parsed = urlsplit(value)
    host = parsed.hostname or ''
    try:
        is_loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        is_loopback = host == 'localhost'
    if parsed.scheme not in {'http', 'https'} or not is_loopback or parsed.username or parsed.password:
        raise ValueError('Setup endpoint must use loopback only; use the local setup service.')
    return value.rstrip('/')


def main() -> int:
    parser = argparse.ArgumentParser(description='Создание первого пользователя только в локальном окружении')
    parser.add_argument('--username', required=True, help='Имя первого пользователя')
    parser.add_argument('--url', default='http://127.0.0.1:5000', help='Локальный адрес приложения')
    args = parser.parse_args()

    token = (os.environ.get('FIRST_USER_SETUP_TOKEN') or '').strip()
    if not token:
        print('FIRST_USER_SETUP_TOKEN не задан.', file=sys.stderr)
        return 2
    try:
        endpoint = _validate_local_endpoint(args.url)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    password = getpass.getpass('Пароль (не менее 12 символов): ')
    confirmation = getpass.getpass('Повторите пароль: ')
    if len(password) < 12 or len(password) > 128 or password != confirmation:
        print('Пароль не прошел проверку длины или подтверждения.', file=sys.stderr)
        return 2

    try:
        response = requests.post(
            endpoint + '/setup/first-user',
            json={'username': args.username, 'password': password, 'setup_token': token},
            headers={'X-First-User-Setup-Token': token},
            timeout=10,
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        print(f'Не удалось обратиться к локальному setup endpoint ({type(exc).__name__}).', file=sys.stderr)
        return 1
    if response.status_code != 201:
        print(f'Первый пользователь не создан (HTTP {response.status_code}).', file=sys.stderr)
        return 1
    print('Первый пользователь создан. Секреты не выводились в терминал.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
