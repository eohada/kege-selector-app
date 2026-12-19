#!/usr/bin/env python3
"""Install only reviewed Sandbox release tools from a published Git commit.

Run from the exact published commit. This does not start containers, change
databases, reload nginx, or modify the production application.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile


INFRA = Path('/opt/boostudy-infra')
REPO = Path('/opt/boostudy-release')
STATE = Path('/opt/boostudy/.deploy/sandbox-baseline')
LOCK = Path('/run/lock/boostudy-release.lock')
FILES = (
    'scripts/ops/sandbox_baseline_worker.py',
    'ops/compose/production/docker-compose.sandbox-baseline.yml',
    'scripts/ops/sandbox_telegram_qualification.py', 'scripts/ops/sandbox_telegram_release.py',
    'scripts/ops/sandbox_telegram_poller.py', 'scripts/ops/sandbox_telegram_egress.py',
    'scripts/ops/verify_telegram_sandbox_transport.py', 'scripts/ops/verify_telegram_sandbox_web_env.py',
    'scripts/qa/telegram_runtime_probe.py', 'scripts/qa/render_telegram_schema.py',
    'ops/compose/production/docker-compose.sandbox-telegram.yml',
    'ops/compose/production/docker-compose.sandbox-telegram-poller.yml',
    # Install the entrypoint last, after all of its dependencies.
    'scripts/ops/sandbox_release.py',
)
PREVIOUS = {
    'scripts/ops/sandbox_baseline_worker.py': '44fa782df39910c7547020b3449a1d30dcdd43e9370631e4734691519c6bbc3c',
    'ops/compose/production/docker-compose.sandbox-baseline.yml': '59be38faad96e9d4d57773f6d955e5776ced81f0ac6999b2f482ae2ed7cc852a',
    'scripts/ops/sandbox_release.py': '4ae9a8cb6fea1af9b6f6cea99726029d91374cf181ddc745f801a51a64e82a1d',
}
BASE_HELPER_SHA = '539ce1afd04f8f9b1000aa4ce0cf9abc746e988457dedd91f78563dd8ac8d561'


def fail():
    raise RuntimeError('Sandbox tool installation refused')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def git(*args):
    result = subprocess.run(['git', '-C', str(REPO), *args], capture_output=True, timeout=90)
    if result.returncode:
        fail()
    return result.stdout


def check_host():
    def output(*args):
        return subprocess.check_output(args, timeout=10).decode().strip()
    if (os.geteuid() != 0 or output('hostname', '-f') != 'prod-01.boostudy.ru'
            or '194.190.70.135' not in output('hostname', '-I').split()):
        fail()


def directory(path, owner):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != owner or info.st_mode & 0o002
            or (info.st_mode & 0o020 and info.st_gid != 0)):
        fail()


def target_path(root, relative, owner):
    current = root
    directory(current, owner)
    for part in Path(relative).parts[:-1]:
        current /= part
        if not current.exists():
            current.mkdir(mode=0o755)
        directory(current, owner)
    return root / relative


def read_file(path, owner):
    if not path.exists() and not path.is_symlink():
        return None, None
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_mode & 0o002
                or (info.st_mode & 0o020 and info.st_gid != 0) or info.st_size > 4 * 1024 * 1024):
            fail()
        return stream.read(), stat.S_IMODE(info.st_mode)


def write_file(path, data, mode):
    fd, temporary = tempfile.mkstemp(prefix='.oristera-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def install_files(root, backup, sources, owner=0):
    directory(root, owner)
    directory(backup, owner)
    targets = {name: target_path(root, name, owner) for name in FILES}
    current = {name: read_file(path, owner) for name, path in targets.items()}
    manifest_path = backup / 'manifest.json'
    raw_manifest, _ = read_file(manifest_path, owner)
    if raw_manifest is None:
        manifest = {}
        for name, (old, mode) in current.items():
            old_hash = digest(old) if old is not None else None
            if name in PREVIOUS and old_hash != PREVIOUS[name]:
                fail()
            if name not in PREVIOUS and old is not None and old != sources[name]:
                fail()
            manifest[name] = {'old': old_hash, 'mode': mode, 'new': digest(sources[name])}
        for name, (old, _) in current.items():
            if old is not None:
                path = target_path(backup, 'files/' + name, owner)
                write_file(path, old, 0o600)
        write_file(manifest_path, (json.dumps(manifest, sort_keys=True) + '\n').encode(), 0o600)
    else:
        manifest = json.loads(raw_manifest)
        if set(manifest) != set(FILES):
            fail()
    for name in FILES:
        entry = manifest[name]
        old, _ = current[name]
        if entry['new'] != digest(sources[name]) or (digest(old) if old is not None else None) not in (entry['old'], entry['new']):
            fail()
        if entry['old'] is not None:
            saved, _ = read_file(backup / 'files' / name, owner)
            if saved is None or digest(saved) != entry['old']:
                fail()
    try:
        for name in FILES:
            entry = manifest[name]
            write_file(targets[name], sources[name], entry['mode'] if entry['mode'] is not None else 0o644)
    except Exception:
        for name in reversed(FILES):
            entry = manifest[name]
            actual, _ = read_file(targets[name], owner)
            if actual is None or digest(actual) != entry['new']:
                continue
            if entry['old'] is None:
                targets[name].unlink()
            else:
                saved, _ = read_file(backup / 'files' / name, owner)
                write_file(targets[name], saved, entry['mode'])
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sha', required=True)
    parser.add_argument('--branch', required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    check_host()
    if not re.fullmatch(r'[0-9a-f]{40}', args.sha) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_./-]{0,180}', args.branch):
        fail()
    ref = 'refs/heads/' + args.branch
    git('check-ref-format', ref)
    if (git('ls-remote', '--exit-code', 'origin', ref).decode().strip() != args.sha + '\t' + ref
            or git('rev-parse', '--verify', args.sha + '^{commit}').decode().strip() != args.sha):
        fail()
    if digest((INFRA / 'scripts/ops/sandbox_baseline.py').read_bytes()) != BASE_HELPER_SHA:
        fail()
    sources = {name: git('show', args.sha + ':' + name) for name in FILES}
    if not args.apply:
        print('Sandbox tool source verified. Use --apply to install.')
        return
    with LOCK.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        directory(STATE, 0)
        raw_state, _ = read_file(STATE / 'state.json', 0)
        if raw_state is None:
            fail()
        state = json.loads(raw_state)
        if state.get('release_transition') or state.get('telegram_release'):
            fail()
        base = STATE / 'telegram-tool-install'
        base.mkdir(mode=0o700, exist_ok=True)
        directory(base, 0)
        backup = base / args.sha
        backup.mkdir(mode=0o700, exist_ok=True)
        install_files(INFRA, backup, sources)
    print('Sandbox Telegram tools installed. No runtime was switched.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        print('Sandbox Telegram tool installation: FAIL', file=sys.stderr)
        raise SystemExit(1) from None
