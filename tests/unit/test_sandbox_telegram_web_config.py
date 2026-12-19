import os
from pathlib import Path
import sys

import pytest
import yaml

from scripts.ops import verify_telegram_sandbox_web_env as config


@pytest.fixture
def credential_file(tmp_path):
    path = tmp_path / 'telegram-web.env'
    path.write_text('TELEGRAM_BOT_TOKEN=123456789:' + 'A' * 35 + '\n'
                    'TELEGRAM_BOT_USERNAME=OristeraTestBot\n'
                    'TELEGRAM_MINI_APP_ALLOWLIST_CHAT_IDS=12345,67890\n', encoding='ascii')
    path.chmod(0o600)
    return path


def test_web_credentials_require_private_regular_file(credential_file, tmp_path):
    config.validate(credential_file, owner_uid=os.getuid())
    with pytest.raises(ValueError):
        config.validate(credential_file, owner_uid=os.getuid() + 1)
    credential_file.chmod(0o640)
    with pytest.raises(ValueError):
        config.validate(credential_file, owner_uid=os.getuid())
    credential_file.chmod(0o600)
    link = tmp_path / 'link'
    link.symlink_to(credential_file)
    with pytest.raises(OSError):
        config.validate(link, owner_uid=os.getuid())
    fifo = tmp_path / 'fifo'
    os.mkfifo(fifo, 0o600)
    with pytest.raises(ValueError):
        config.validate(fifo, owner_uid=os.getuid())


@pytest.mark.parametrize('extra', [
    'TELEGRAM_DELIVERY_DISABLED=0\n', 'TELEGRAM_BOT_TOKEN=duplicate\n',
    'UNEXPECTED=value\n', 'invalid-line\n',
])
def test_web_credentials_reject_extra_values_without_logging(credential_file, extra, monkeypatch, capsys):
    with credential_file.open('a', encoding='ascii') as stream:
        stream.write(extra)
    validate = config.validate
    monkeypatch.setattr(config, 'validate', lambda path: validate(path, owner_uid=os.getuid()))
    monkeypatch.setattr(sys, 'argv', ['verify', '--file', str(credential_file)])
    assert config.main() == 1
    output = capsys.readouterr()
    assert output.out == '' and output.err.strip() == 'Sandbox Web credential file: FAIL'


@pytest.mark.parametrize(('key', 'value'), [
    ('TELEGRAM_BOT_TOKEN', '000000000:STAGING_ONLY_NO_DELIVERY'),
    ('TELEGRAM_BOT_USERNAME', 'not-a-bot'),
    ('TELEGRAM_MINI_APP_ALLOWLIST_CHAT_IDS', ''),
    ('TELEGRAM_MINI_APP_ALLOWLIST_CHAT_IDS', '123,123'),
    ('TELEGRAM_MINI_APP_ALLOWLIST_CHAT_IDS', '123,$OTHER'),
])
def test_web_credentials_reject_invalid_values(credential_file, key, value):
    lines = credential_file.read_text(encoding='ascii').splitlines()
    credential_file.write_text('\n'.join(
        key + '=' + value if line.startswith(key + '=') else line for line in lines), encoding='ascii')
    with pytest.raises(ValueError):
        config.validate(credential_file, owner_uid=os.getuid())


def test_web_credentials_are_only_passed_to_web_slots():
    root = Path(__file__).resolve().parents[2]
    overlay = yaml.safe_load((root / 'ops/compose/production/docker-compose.sandbox-telegram.yml').read_text())
    services = overlay['services']
    for service in ('web', 'standby'):
        assert services[service]['env_file'][-1] == config.DEFAULT_PATH
        assert services[service]['environment']['TELEGRAM_MINI_APP_PILOT_ONLY'] == '1'
        assert services[service]['environment']['BOOSTUDY_TIMESPACE_PERSONAL_ENABLED'] == '1'
    for service in ('worker', 'telegram-beat'):
        assert 'env_file' not in services[service]
        assert services[service]['environment'] == {
            'TELEGRAM_ECOSYSTEM_V1_ENABLED': '1', 'TELEGRAM_DELIVERY_DISABLED': '1',
            'BOOSTUDY_TIMESPACE_PERSONAL_ENABLED': '1'}


def test_poller_identity_file_is_private_and_cannot_override_environment(tmp_path):
    path = tmp_path / 'poller.env'
    valid = 'TELEGRAM_SANDBOX_BOT_ID=123456789\nTELEGRAM_PRODUCTION_BOT_ID=987654321\n'
    path.write_text(valid, encoding='ascii')
    path.chmod(0o600)
    config.validate_poller(path, owner_uid=os.getuid())
    for data in (valid + 'DATABASE_URL=other\n', valid.replace('987654321', '123456789'),
                 valid.replace('987654321', 'invalid')):
        path.write_text(data, encoding='ascii')
        with pytest.raises(ValueError):
            config.validate_poller(path, owner_uid=os.getuid())
    path.write_text(valid, encoding='ascii')
    path.chmod(0o644)
    with pytest.raises(ValueError):
        config.validate_poller(path, owner_uid=os.getuid())


def test_poller_overlay_keeps_only_relay_on_egress_network():
    root = Path(__file__).resolve().parents[2]
    overlay = yaml.safe_load((root / 'ops/compose/production/docker-compose.sandbox-telegram-poller.yml').read_text())
    relay, poller = (overlay['services'][name] for name in ('telegram-egress', 'telegram-poller'))
    assert set(relay['networks']) == {'sandbox', 'telegram-egress'}
    assert poller['networks'] == ['sandbox'] and not poller.get('ports')
    assert poller['environment']['TELEGRAM_PROXY_URL'] == 'http://oristera-telegram-egress:3128'
    assert poller['environment']['BOOSTUDY_TIMESPACE_PERSONAL_ENABLED'] == '1'
    assert poller['depends_on']['telegram-egress']['condition'] == 'service_healthy'
    assert all(service['read_only'] and service['restart'] == 'no' for service in (relay, poller))
    assert not relay.get('env_file')
