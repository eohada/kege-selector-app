#!/usr/bin/env python3
"""Read-only host preflight for the isolated Telegram Poller."""
import argparse
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

from scripts.ops import verify_telegram_sandbox_web_env as credentials


HOST = 'prod-01.boostudy.ru'
ADDRESS = '194.190.70.135'
NETWORK = 'boostudy_sandbox_runtime'
MOUNTS = ('sandbox_baseline_worker.py', 'sandbox_telegram_poller.py', 'sandbox_telegram_egress.py')
CONTAINERS = {'oristera-sandbox-telegram-poller', 'oristera-sandbox-telegram-egress'}


def command(args):
    result = subprocess.run(args, capture_output=True, timeout=30, check=False)
    if result.returncode:
        raise ValueError('Preflight command failed')
    return result.stdout


def verify(candidate, image, *, repo, mount_dir, web_env, poller_env, owner_uid=0, run=command):
    if not re.fullmatch(r'[0-9a-f]{40}', candidate) or not re.fullmatch(r'sha256:[0-9a-f]{64}', image):
        raise ValueError('Full revision and image ID required')
    if run(['hostname', '-f']).decode().strip() != HOST or ADDRESS not in run(['hostname', '-I']).decode().split():
        raise ValueError('Unexpected host')
    if run(['docker', 'network', 'inspect', '--format', '{{.Internal}}', NETWORK]).decode().strip() != 'true':
        raise ValueError('Sandbox network must be internal')
    identity = run(['docker', 'image', 'inspect', '--format',
                    '{{.Id}}|{{index .Config.Labels "org.opencontainers.image.revision"}}', image]).decode().strip()
    if identity != image + '|' + candidate:
        raise ValueError('Image provenance mismatch')
    names = set(run(['docker', 'ps', '-a', '--format', '{{.Names}}']).decode().splitlines())
    if names & CONTAINERS:
        raise ValueError('An existing Sandbox transport requires inspection')
    credentials.validate(web_env, owner_uid=owner_uid)
    credentials.validate_poller(poller_env, owner_uid=owner_uid)
    web = credentials.read_values(web_env, credentials.KEYS, owner_uid)
    ids = credentials.read_values(poller_env, credentials.POLLER_KEYS, owner_uid)
    if web['TELEGRAM_BOT_TOKEN'].partition(':')[0] != ids['TELEGRAM_SANDBOX_BOT_ID']:
        raise ValueError('Test bot identity mismatch')
    for name in MOUNTS:
        path = Path(mount_dir) / name
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != owner_uid or info.st_mode & 0o022:
                raise ValueError('Unprotected transport source')
            content = stream.read(1024 * 1024 + 1)
        expected = run(['git', '-C', str(repo), 'show', candidate + ':scripts/ops/' + name])
        if len(content) > 1024 * 1024 or content != expected:
            raise ValueError('Transport source differs from candidate')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate-revision', required=True)
    parser.add_argument('--image-id', required=True)
    parser.add_argument('--source-repo', type=Path, required=True)
    args = parser.parse_args()
    try:
        if os.geteuid() != 0:
            raise ValueError('Root required')
        verify(args.candidate_revision, args.image_id, repo=args.source_repo,
               mount_dir=Path('/opt/boostudy-infra/scripts/ops'), web_env=credentials.DEFAULT_PATH,
               poller_env=credentials.POLLER_PATH)
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
        print('Sandbox Telegram transport: FAIL', file=sys.stderr)
        return 1
    print('Sandbox Telegram transport preflight: PASS')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
