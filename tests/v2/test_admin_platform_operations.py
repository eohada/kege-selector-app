import json
from datetime import datetime, timedelta, timezone

from app.admin.platform_operations import read_host_status_snapshot
from app.utils.timezone import format_utc_iso_z


def _snapshot(generated_at):
    return {
        'schema_version': 1,
        'generated_at_utc': format_utc_iso_z(generated_at),
        'application': {
            'readiness': 'ok',
            'active_slot': 'green',
            'active_revision': 'a' * 40,
            'standby_slot': 'blue',
            'standby_revision': 'b' * 40,
        },
        'services': {
            'postgres': 'ok', 'redis': 'ok', 'celery_worker': 'unknown',
            'celery_beat': 'ok', 'python_worker': 'ok', 'livekit': 'degraded',
        },
        'host': {'disk_free_bytes': 1024, 'memory_available_bytes': 2048, 'server_errors_5m': 1},
        'backups': {'last_success_at_utc': format_utc_iso_z(generated_at - timedelta(hours=1)), 'last_snapshot_at_utc': None},
    }


def _write_snapshot(tmp_path, payload):
    path = tmp_path / 'host-status.json'
    path.write_text(json.dumps(payload), encoding='utf-8')
    path.chmod(0o600)
    return path


def test_missing_snapshot_is_reported_as_not_configured(tmp_path):
    result = read_host_status_snapshot(tmp_path / 'missing.json', now=datetime.now(timezone.utc))
    assert result == {'available': False, 'reason': 'not_configured'}


def test_fresh_snapshot_is_strictly_allowlisted_and_normalized(tmp_path):
    now = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
    path = _write_snapshot(tmp_path, _snapshot(now - timedelta(minutes=1)))
    result = read_host_status_snapshot(path, now=now)
    assert result['available'] is True
    assert result['age_seconds'] == 60
    assert result['data']['application']['active_slot'] == 'green'
    assert result['data']['services']['python_worker'] == 'ok'
    assert result['data']['backups']['last_success_at_utc'].endswith('Z')


def test_stale_snapshot_is_not_returned_as_current(tmp_path):
    now = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
    path = _write_snapshot(tmp_path, _snapshot(now - timedelta(minutes=11)))
    result = read_host_status_snapshot(path, now=now)
    assert result == {
        'available': False,
        'reason': 'stale',
        'generated_at_utc': format_utc_iso_z(now - timedelta(minutes=11)),
    }


def test_naive_timestamp_and_extra_fields_fail_closed(tmp_path):
    now = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
    payload = _snapshot(now)
    payload['generated_at_utc'] = '2026-12-05T10:00:00'
    path = _write_snapshot(tmp_path, payload)
    assert read_host_status_snapshot(path, now=now)['reason'] == 'invalid_snapshot'

    payload = _snapshot(now)
    payload['hostname'] = 'must-not-be-exported'
    path = _write_snapshot(tmp_path, payload)
    assert read_host_status_snapshot(path, now=now)['reason'] == 'invalid_snapshot'


def test_future_timestamp_duplicate_keys_and_invalid_values_fail_closed(tmp_path):
    now = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
    path = _write_snapshot(tmp_path, _snapshot(now + timedelta(minutes=2)))
    assert read_host_status_snapshot(path, now=now)['reason'] == 'invalid_snapshot'

    path.write_text('{"schema_version":1,"schema_version":1}', encoding='utf-8')
    path.chmod(0o600)
    assert read_host_status_snapshot(path, now=now)['reason'] == 'invalid_snapshot'

    payload = _snapshot(now)
    payload['services']['postgres'] = {'status': 'ok'}
    path = _write_snapshot(tmp_path, payload)
    assert read_host_status_snapshot(path, now=now)['reason'] == 'invalid_snapshot'


def test_symlink_and_group_writable_snapshot_are_rejected(tmp_path):
    now = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
    target = _write_snapshot(tmp_path, _snapshot(now))
    link = tmp_path / 'link.json'
    link.symlink_to(target)
    assert read_host_status_snapshot(link, now=now)['reason'] == 'invalid_snapshot'

    target.chmod(0o660)
    assert read_host_status_snapshot(target, now=now)['reason'] == 'invalid_snapshot'


def test_oversized_snapshot_is_rejected(tmp_path):
    path = tmp_path / 'host-status.json'
    path.write_text(' ' * 20_000, encoding='utf-8')
    path.chmod(0o600)
    assert read_host_status_snapshot(path)['reason'] == 'invalid_snapshot'
