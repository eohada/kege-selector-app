import os

import pytest

from scripts.ops import verify_telegram_sandbox_transport as preflight


@pytest.fixture
def setup(tmp_path):
    mounts = tmp_path / 'mounts'
    mounts.mkdir()
    sources = {name: ('source ' + name).encode() for name in preflight.MOUNTS}
    for name, content in sources.items():
        (mounts / name).write_bytes(content)
    web = tmp_path / 'web.env'
    web.write_text('TELEGRAM_BOT_TOKEN=123456789:' + 'A' * 35 + '\n'
                   'TELEGRAM_BOT_USERNAME=OristeraTestBot\n'
                   'TELEGRAM_MINI_APP_ALLOWLIST_CHAT_IDS=12345\n')
    web.chmod(0o600)
    poller = tmp_path / 'poller.env'
    poller.write_text('TELEGRAM_SANDBOX_BOT_ID=123456789\nTELEGRAM_PRODUCTION_BOT_ID=987654321\n')
    poller.chmod(0o600)
    candidate, image = 'a' * 40, 'sha256:' + 'b' * 64
    overrides = {}

    def run(args):
        key = tuple(args[:3])
        if key in overrides:
            return overrides[key]
        if args[:2] == ['hostname', '-f']:
            return preflight.HOST.encode()
        if args[:2] == ['hostname', '-I']:
            return preflight.ADDRESS.encode()
        if args[:3] == ['docker', 'network', 'inspect']:
            return b'true'
        if args[:3] == ['docker', 'image', 'inspect']:
            return (image + '|' + candidate).encode()
        if args[:2] == ['docker', 'ps']:
            return b'other-container\n'
        if args[0] == 'git':
            return sources[args[-1].split('/')[-1]]
        raise AssertionError('Unexpected command')

    def verify():
        preflight.verify(candidate, image, repo=tmp_path, mount_dir=mounts, web_env=web,
                         poller_env=poller, owner_uid=os.getuid(), run=run)

    return verify, overrides, mounts, poller


def test_preflight_requires_internal_network_pinned_image_and_no_existing_transport(setup):
    verify, overrides, _, _ = setup
    verify()
    for key, value in ((('docker', 'network', 'inspect'), b'false'),
                       (('docker', 'image', 'inspect'), b'wrong'),
                       (('docker', 'ps', '-a'), b'oristera-sandbox-telegram-poller\n')):
        overrides[key] = value
        with pytest.raises(ValueError):
            verify()
        overrides.clear()


def test_preflight_rejects_modified_sources_and_mismatched_bot(setup):
    verify, _, mounts, poller = setup
    poller.write_text('TELEGRAM_SANDBOX_BOT_ID=111111111\nTELEGRAM_PRODUCTION_BOT_ID=987654321\n')
    with pytest.raises(ValueError, match='identity mismatch'):
        verify()
    poller.write_text('TELEGRAM_SANDBOX_BOT_ID=123456789\nTELEGRAM_PRODUCTION_BOT_ID=987654321\n')
    (mounts / 'sandbox_telegram_poller.py').write_text('changed')
    with pytest.raises(ValueError, match='differs'):
        verify()
