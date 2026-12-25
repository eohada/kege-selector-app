"""Unit tests for Release Notes Inbox ("Предложка обновлений")."""
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from app.telegram import release_updates as ru


def test_version_file_and_bump(tmp_path: Path):
    root_ver = Path(__file__).resolve().parents[1] / 'VERSION'
    assert ru.read_version(root_ver) == '3.0.2'

    vf = tmp_path / 'VERSION'
    vf.write_text('3.0.2\n', encoding='utf-8')
    assert ru.bump_version('patch', vf) == '3.0.3'
    assert ru.bump_version('minor', vf) == '3.1.0'
    assert ru.read_version(vf) == '3.1.0'


def test_build_message_picks_role_specific_text():
    proposal = ru.ReleaseUpdateProposal(
        version='3.0.2',
        title='Большое обновление',
        text_students='Доска стала быстрее и удобнее.',
        text_teachers='Добавлены итоги прошлого урока в комнате.',
    )
    student = SimpleNamespace(role='student')
    teacher = SimpleNamespace(role='teacher')
    creator = SimpleNamespace(role='creator')

    msg_s = ru.build_message_for_user(proposal, student)
    assert 'v3.0.2' in msg_s
    assert 'Доска стала быстрее' in msg_s
    assert 'итоги прошлого урока' not in msg_s

    for u in (teacher, creator):
        msg_t = ru.build_message_for_user(proposal, u)
        assert 'v3.0.2' in msg_t
        assert 'итоги прошлого урока' in msg_t


def test_parse_tomsk_schedule_input_converts_to_utc():
    tz = ZoneInfo('Asia/Tomsk')
    now_utc = datetime(2026, 12, 25, 10, 0, tzinfo=tz).astimezone(timezone.utc)

    dt1 = ru.parse_tomsk_schedule_input('25.12 18:30', now_utc=now_utc)
    assert dt1 == datetime(2026, 12, 25, 11, 30, tzinfo=timezone.utc)

    dt2 = ru.parse_tomsk_schedule_input('19:00', now_utc=now_utc)
    assert dt2 == datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)

    # Past time rolls forward to next day
    dt3 = ru.parse_tomsk_schedule_input('09:00', now_utc=now_utc)
    assert dt3 == datetime(2026, 12, 26, 2, 0, tzinfo=timezone.utc)


def test_silent_flag_propagates_to_telegram_send_message():
    from app.telegram import notifications

    captured = {}

    def fake_post(method, payload):
        captured['method'] = method
        captured['payload'] = payload
        return {'ok': True, 'result': {'message_id': 123}}

    with patch.object(notifications, '_tg_post', side_effect=fake_post), \
         patch.dict('os.environ', {'TELEGRAM_DELIVERY_DISABLED': '0', 'TELEGRAM_MOCK_MODE': '0'}):
        notifications.send_telegram_message(111, 'Тихое обновление', disable_notification=True)

    assert captured['method'] == 'sendMessage'
    assert captured['payload'].get('disable_notification') is True


def test_resolve_recipients_always_includes_creator():
    student = SimpleNamespace(id=10, role='student')
    creator = SimpleNamespace(id=3, role='creator')
    prof_s = SimpleNamespace(user_id=10, telegram_chat_id=10010)
    prof_c = SimpleNamespace(user_id=3, telegram_chat_id=10003)
    proposal = SimpleNamespace(send_mode='selected', target_user_ids=[10])

    with patch.object(ru, 'get_linked_recipients', return_value=[(student, prof_s), (creator, prof_c)]), \
         patch.object(ru, 'get_creator_user', return_value=creator), \
         patch.object(ru, 'UserProfile') as mock_up:
        mock_up.query.filter_by.return_value.first.return_value = prof_c
        selected = ru.resolve_recipients(proposal, send_mode='selected', target_user_ids=[10])

    assert [u.id for u in selected] == [10, 3]


def test_process_scheduled_release_updates_cleans_session():
    from unittest.mock import MagicMock

    fake_row = SimpleNamespace(id=7)
    fake_query = MagicMock()
    fake_query.filter.return_value = fake_query
    fake_query.order_by.return_value = fake_query
    fake_query.with_for_update.return_value = fake_query
    fake_query.all.return_value = [fake_row]

    fake_db = MagicMock()
    fake_db.engine.dialect.name = 'postgresql'
    fake_db.session.is_active = True

    class _FakeCol:
        def isnot(self, _v): return True
        def __le__(self, _v): return True
        def asc(self): return self

    class _FakeModel:
        query = fake_query
        status = 'scheduled'
        scheduled_for = _FakeCol()

    with patch.object(ru, 'ReleaseUpdateProposal', _FakeModel), \
         patch.object(ru, 'db', fake_db), \
         patch.object(ru, 'dispatch_proposal', return_value={'ok': True}) as mock_dispatch:
        cnt = ru.process_scheduled_release_updates()

    assert cnt == 1
    mock_dispatch.assert_called_once_with(7)
    fake_query.with_for_update.assert_called_once_with(skip_locked=True)
    fake_db.session.remove.assert_called_once()
