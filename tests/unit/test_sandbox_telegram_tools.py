import importlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

pytestmark = pytest.mark.live_infra


@pytest.fixture
def tools(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'scripts' / 'ops'))
    return (importlib.import_module('install_sandbox_telegram_tools'),
            importlib.import_module('sandbox_telegram_qualification'))


def test_install_is_idempotent_and_preserves_backup(tools, tmp_path, monkeypatch):
    install, _ = tools
    root, backup = tmp_path / 'infra', tmp_path / 'backup'
    root.mkdir(mode=0o700)
    backup.mkdir(mode=0o700)
    sources = {name: ('new ' + name).encode() for name in install.FILES}
    previous = {}
    for name in install.PREVIOUS:
        path = install.target_path(root, name, os.getuid())
        path.write_bytes(('old ' + name).encode())
        previous[name] = path.read_bytes()
    monkeypatch.setattr(install, 'PREVIOUS', {name: install.digest(data) for name, data in previous.items()})
    install.install_files(root, backup, sources, owner=os.getuid())
    for name, data in sources.items():
        assert (root / name).read_bytes() == data
    manifest = json.loads((backup / 'manifest.json').read_text())
    assert set(manifest) == set(sources)
    for name, data in previous.items():
        assert (backup / 'files' / name).read_bytes() == data
    install.install_files(root, backup, sources, owner=os.getuid())


def test_install_rejects_unknown_file_before_writing(tools, tmp_path, monkeypatch):
    install, _ = tools
    root, backup = tmp_path / 'infra', tmp_path / 'backup'
    root.mkdir(mode=0o700)
    backup.mkdir(mode=0o700)
    sources = {name: b'new' for name in install.FILES}
    monkeypatch.setattr(install, 'PREVIOUS', {})
    target = install.target_path(root, install.FILES[-1], os.getuid())
    target.write_bytes(b'unexpected')
    with pytest.raises(RuntimeError):
        install.install_files(root, backup, sources, owner=os.getuid())
    assert target.read_bytes() == b'unexpected'
    assert not (backup / 'manifest.json').exists()


def test_install_restores_files_after_write_failure(tools, tmp_path, monkeypatch):
    install, _ = tools
    root, backup = tmp_path / 'infra', tmp_path / 'backup'
    root.mkdir(mode=0o700)
    backup.mkdir(mode=0o700)
    sources = {name: b'new' for name in install.FILES}
    old = {}
    for name in install.PREVIOUS:
        path = install.target_path(root, name, os.getuid())
        path.write_bytes(b'old')
        old[name] = b'old'
    monkeypatch.setattr(install, 'PREVIOUS', {name: install.digest(data) for name, data in old.items()})
    write = install.write_file
    failed = False
    def fail_once(path, data, mode):
        nonlocal failed
        if not failed and path == root / install.FILES[-1] and data == b'new':
            failed = True
            raise OSError('synthetic write failure')
        write(path, data, mode)
    monkeypatch.setattr(install, 'write_file', fail_once)
    with pytest.raises(OSError):
        install.install_files(root, backup, sources, owner=os.getuid())
    for name in install.FILES:
        if name in old:
            assert (root / name).read_bytes() == old[name]
        else:
            assert not (root / name).exists()


def test_rendered_sql_runs_reviewed_renderer_without_network(tools, monkeypatch):
    _, q = tools
    root = Path(__file__).resolve().parents[2]
    monkeypatch.setattr(q, 'image_revision', lambda image: 'a' * 40)
    calls = []
    def docker(args, *, data=None, timeout=180, check=True):
        calls.append(args)
        assert args[:4] == ['docker', 'run', '--rm', '-i']
        assert args[args.index('--network') + 1] == 'none'
        code = args[args.index('-c') + 1].replace('/app/migrations/versions', str(root / 'migrations/versions'))
        return subprocess.run([sys.executable, '-B', '-c', code, 'a' * 40, '123'], input=data,
                              capture_output=True, timeout=timeout, check=check)
    monkeypatch.setattr(q.b, 'run', docker)
    sql = q.rendered_sql('sha256:' + 'b' * 64, 'a' * 40, 123)
    assert sql.startswith(b'-- Candidate ' + b'a' * 40)
    assert b"current_database() <> 'boostudy_sandbox'" in sql and len(calls) == 1


def test_lab_containers_are_network_isolated_and_resource_bounded(tools, tmp_path, monkeypatch):
    _, q = tools
    commands = []
    def out(args):
        commands.append(args)
        return 'a' * 64
    def run(args, **kwargs):
        commands.append(args)
        return subprocess.CompletedProcess(args, 0, b'', b'')
    monkeypatch.setattr(q.b, 'out', out)
    monkeypatch.setattr(q.b, 'run', run)
    lab = q.Lab(tmp_path)
    lab.app('sha256:' + 'b' * 64, 'candidate')
    create = commands[0]
    assert create[create.index('--network') + 1] == 'none'
    assert create[create.index('--memory') + 1] == create[create.index('--memory-swap') + 1] == '768m'
    assert '--read-only' in create and '--cap-drop' in create
    assert not any('boostudy-prod' in value for value in create)
    assert commands[1] == ['docker', 'start', 'a' * 64]


def test_image_source_verification_checks_git_blobs_and_ignores_uploads(tools, tmp_path, monkeypatch):
    _, q = tools
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / 'app').mkdir()
    (repo / 'app' / 'module.py').write_text('value = 1\n')
    uploads = repo / 'app' / 'static' / 'uploads'
    uploads.mkdir(parents=True)
    (uploads / 'private.json').write_text('{"synthetic": true}')
    def git(*args):
        return subprocess.check_output(['git', '-C', str(repo), *args]).decode().strip()
    git('init', '-q')
    git('add', '.')
    git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
    sha = git('rev-parse', 'HEAD')
    original_run = q.b.run
    monkeypatch.setattr(q, 'image_revision', lambda image: sha)
    def run(args, *, data=None, timeout=180, check=True):
        if args[:2] == ['docker', 'run']:
            code = args[args.index('-c') + 1].replace("root=pathlib.Path('/app')", f'root=pathlib.Path({str(repo)!r})')
            result = subprocess.run([sys.executable, '-B', '-c', code], input=data, capture_output=True)
            if check and result.returncode:
                raise q.b.Failure('source-mismatch')
            return result
        return original_run(args, data=data, timeout=timeout, check=check)
    monkeypatch.setattr(q.b, 'run', run)
    q.verify_image_source('sha256:' + 'b' * 64, sha, repo)
    (uploads / 'private.json').write_text('changed')
    q.verify_image_source('sha256:' + 'b' * 64, sha, repo)
    (repo / 'app' / 'module.py').write_text('value = 2\n')
    with pytest.raises(q.b.Failure, match='source-mismatch'):
        q.verify_image_source('sha256:' + 'b' * 64, sha, repo)
