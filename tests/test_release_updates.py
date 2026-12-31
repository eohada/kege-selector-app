"""Unit tests for Release Notes Inbox ("Предложка обновлений")."""
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from app.telegram import release_updates as ru


def test_version_file_and_bump(tmp_path: Path):
    import re
    root_ver = Path(__file__).resolve().parents[1] / 'VERSION'
    assert re.fullmatch(r'\d+\.\d+\.\d+', ru.read_version(root_ver))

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

    msg_s, var_s = ru.build_message_for_user(proposal, student)
    assert var_s == 'students'
    assert 'v3.0.2' in msg_s
    assert 'Доска стала быстрее' in msg_s
    assert 'итоги прошлого урока' not in msg_s

    for u in (teacher, creator):
        msg_t, var_t = ru.build_message_for_user(proposal, u)
        assert var_t == 'teachers'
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


def test_build_delivery_plan_explicit_audiences():
    student = SimpleNamespace(id=10, role='student')
    teacher = SimpleNamespace(id=20, role='teacher')
    creator = SimpleNamespace(id=3, role='creator')
    prof_s = SimpleNamespace(user_id=10, telegram_chat_id=10010)
    prof_t = SimpleNamespace(user_id=20, telegram_chat_id=10020)
    prof_c = SimpleNamespace(user_id=3, telegram_chat_id=10003)
    proposal = SimpleNamespace(send_mode='all', audience='both', variant='auto', target_user_ids=[])

    with patch.object(ru, 'get_linked_recipients', return_value=[(student, prof_s), (teacher, prof_t), (creator, prof_c)]), \
         patch.object(ru, 'get_creator_user', return_value=creator), \
         patch.object(ru, 'UserProfile') as mock_up:
        mock_up.query.filter_by.return_value.first.return_value = prof_c

        p_students = ru.build_delivery_plan(proposal, audience='students')
        assert [(x['user'].id, x['variant']) for x in p_students] == [(10, 'students'), (3, 'students')]
        assert p_students[1]['copy_label'] == 'Копия рассылки · ученикам'

        p_teachers = ru.build_delivery_plan(proposal, audience='teachers')
        assert [(x['user'].id, x['variant']) for x in p_teachers] == [(20, 'teachers'), (3, 'teachers')]

        p_both = ru.build_delivery_plan(proposal, audience='both')
        assert (10, 'students') in [(x['user'].id, x['variant']) for x in p_both]
        assert (20, 'teachers') in [(x['user'].id, x['variant']) for x in p_both]
        assert (3, 'teachers') in [(x['user'].id, x['variant']) for x in p_both]
        assert (3, 'students') in [(x['user'].id, x['variant']) for x in p_both]


def test_internal_release_updates_api_auth_patch_and_detail():
    from app import create_app

    app = create_app()
    client = app.test_client()
    with patch.dict('os.environ', {'TELEGRAM_MONITOR_TOKEN': 'tok-123'}):
        assert client.get('/internal/release-updates').status_code == 403

        proposal = SimpleNamespace(
            id=1, version='3.0.2', git_sha='abc123', title='Old',
            text_students='S1', text_teachers='T1', status='draft',
            audience='both', variant='auto', silent=False,
            scheduled_for=None, created_at=None, sent_at=None, sent_count=0,
            target_user_ids=[],
        )
        with patch('app.telegram.release_updates_api.db') as fake_db, \
             patch('app.telegram.release_updates_api.serialize_proposal_summary', side_effect=lambda p: {'id': p.id, 'title': p.title, 'text_students': p.text_students}):
            fake_db.session.get.return_value = proposal
            r = client.patch(
                '/internal/release-updates/1',
                headers={'Authorization': 'Bearer tok-123'},
                json={'title': 'New', 'text_students': 'S2'},
            )
            assert r.status_code == 200
            assert proposal.title == 'New'
            assert proposal.text_students == 'S2'

        with patch('app.telegram.release_updates_api.db') as fake_db, \
             patch('app.telegram.release_updates_api.serialize_proposal_detail', return_value={'proposal': {'id': 1, 'deliveries': []}}):
            fake_db.session.get.return_value = proposal
            r2 = client.get('/internal/release-updates/1', headers={'X-Telegram-Monitor-Token': 'tok-123'})
            assert r2.status_code == 200
            assert r2.get_json()['proposal']['id'] == 1


def test_validate_release_copy_forbids_dark_theme_mentions():
    from app.telegram.release_updates import RELEASE_FEEDBACK_CTA, validate_release_copy

    for bad_bullet in (
        '- Улучшили внешний вид в светлой и тёмной темах',
        '- Обновили цвета в темной теме',
        '- Добавили поддержку dark mode',
        '- Поправили контраст для dark theme',
        '- Доработали ночную тему интерфейса',
    ):
        txt = '\n'.join([
            'Вышло обновление 3.24.0 на boostudy.ru',
            '',
            bad_bullet,
            '- Второй обычный пункт',
            '',
            RELEASE_FEEDBACK_CTA,
        ])
        errs = validate_release_copy(txt, field_name='text_students', version='3.24.0')
        assert any('тёмную тему' in e for e in errs), f'Expected dark theme rejection for: {bad_bullet}, got: {errs}'


def test_internal_release_updates_send_selected_and_test_self_keeps_draft():

    from app import create_app

    app = create_app()
    client = app.test_client()
    with patch.dict('os.environ', {'TELEGRAM_MONITOR_TOKEN': 'tok-123'}):
        with patch('app.telegram.release_updates_api.dispatch_proposal', return_value={'ok': True, 'sent_count': 1, 'audience': 'selected'}) as m_disp:
            r = client.post(
                '/internal/release-updates/2/send',
                headers={'Authorization': 'Bearer tok-123'},
                json={'audience': 'selected', 'variant': 'auto', 'target_user_ids': [3], 'silent': True},
            )
            assert r.status_code == 200
            assert r.get_json()['audience'] == 'selected'
            m_disp.assert_called_once_with(2, audience='selected', silent=True, target_user_ids=[3], variant='auto')

        # Old invalid 'custom' is rejected cleanly
        r_bad = client.post(
            '/internal/release-updates/2/send',
            headers={'Authorization': 'Bearer tok-123'},
            json={'audience': 'custom', 'target_user_ids': [3]},
        )
        assert r_bad.status_code == 400
        assert r_bad.get_json()['error'] == 'invalid_audience'

        # test-self keeps draft status and sends both variants with unique dedupe_keys
        proposal = SimpleNamespace(
            id=2, version='3.0.2', git_sha='abc12345', title='Test',
            text_students='Student text', text_teachers='Teacher text',
            status='draft', audience='both', variant='auto', silent=False,
        )
        creator = SimpleNamespace(id=3, role='creator', username='creator')
        prof = SimpleNamespace(user_id=3, telegram_chat_id=123456)
        with patch('app.telegram.release_updates.db') as fake_db, \
             patch('app.telegram.release_updates.get_creator_user', return_value=creator), \
             patch('app.telegram.release_updates.UserProfile') as fake_prof_cls, \
             patch('app.telegram.notifications.send_telegram_message', return_value={'ok': True, 'result': {'message_id': 99}}) as m_send:
            fake_db.session.get.return_value = proposal
            fake_prof_cls.query.filter_by.return_value.first.return_value = prof
            r_test = client.post(
                '/internal/release-updates/2/test-self',
                headers={'Authorization': 'Bearer tok-123'},
                json={'variant': 'both', 'silent': True},
            )
            assert r_test.status_code == 200
            body = r_test.get_json()
            assert body['ok'] is True
            assert body['sent_count'] == 2
            assert body['variants'] == ['students', 'teachers']
            assert body['status'] == 'draft'
            assert proposal.status == 'draft'
            assert len(body['dedupe_keys']) == 2
            assert body['dedupe_keys'][0] != body['dedupe_keys'][1]
            assert m_send.call_count == 2
            assert m_send.call_args_list[0].kwargs['disable_notification'] is True
            assert m_send.call_args_list[1].kwargs['disable_notification'] is True


def test_parse_tomsk_schedule_input_accepts_iso_format():
    from app.telegram.release_updates import parse_tomsk_schedule_input
    dt = parse_tomsk_schedule_input('2026-12-26 12:00')
    assert dt.year == 2026 and dt.month == 12 and dt.day == 26 and dt.hour == 5 and dt.minute == 0


def test_release_update_kind_and_delivery_tracking_includes_legacy_generic():
    from flask import Flask
    from app.telegram.user_notify import normalize_notification_kind
    from app.telegram import release_updates as ru

    assert normalize_notification_kind('release_update') == 'release_update'

    proposal = SimpleNamespace(
        id=2, version='3.0.2', git_sha='0436f53a', title='Release',
        text_students='S', text_teachers='T', status='sent',
        audience='students', variant='auto', silent=True,
        scheduled_for=None, created_at=datetime(2026, 12, 25, 0, 59, tzinfo=timezone.utc),
        sent_at=datetime(2026, 12, 25, 1, 24, tzinfo=timezone.utc), sent_count=2,
        target_user_ids=[],
    )
    row_student = SimpleNamespace(
        delivery_id=80, user_id=133, kind='generic', dedupe_key='release_update:2:133',
        status='sent', payload={'meta': {'release_variant': 'students'}},
        created_at=datetime(2026, 12, 25, 1, 24, 38, tzinfo=timezone.utc),
        sent_at=datetime(2026, 12, 25, 1, 24, 47, tzinfo=timezone.utc),
        last_attempt_at=None, last_error=None,
    )
    row_copy = SimpleNamespace(
        delivery_id=82, user_id=3, kind='generic', dedupe_key='release_update:2:3:copy_students',
        status='sent', payload={'meta': {'release_variant': 'students'}},
        created_at=datetime(2026, 12, 25, 1, 24, 38, tzinfo=timezone.utc),
        sent_at=datetime(2026, 12, 25, 1, 24, 47, tzinfo=timezone.utc),
        last_attempt_at=None, last_error=None,
    )
    u1 = SimpleNamespace(id=133, username='yara2010', role='student')
    u2 = SimpleNamespace(id=3, username='creator', role='creator')
    p1 = SimpleNamespace(user_id=133, telegram_username='yara2010')
    p2 = SimpleNamespace(user_id=3, telegram_username='creator')

    with Flask(__name__).app_context(), \
         patch.object(ru, '_delivery_rows_for_proposal', return_value=[row_copy, row_student]), \
         patch.object(ru, 'get_linked_recipients', return_value=[(u1, p1), (u2, p2)]), \
         patch.object(ru, 'db') as fake_db, \
         patch.object(ru, 'User') as fake_user, \
         patch.object(ru, 'UserProfile') as fake_prof:
        fake_db.session.query.return_value.filter.return_value.all.return_value = []
        fake_user.query.filter.return_value.all.return_value = [u1, u2]
        fake_prof.query.filter.return_value.all.return_value = [p1, p2]
        detail = ru.serialize_proposal_detail(proposal)['proposal']

    assert detail['stats'] == {'total': 2, 'sent': 2, 'pending': 0, 'failed': 0}
    by_uid = {d['user_id']: d for d in detail['deliveries']}
    assert by_uid[133]['variant_label'] == 'Ученикам'
    assert by_uid[133]['username'] == 'yara2010'
    assert by_uid[3]['variant_label'] == 'Копия создателю'
    assert by_uid[3]['status_label'] == 'Доставлено'


def test_validate_release_copy_rules():
    from app.telegram.release_updates import validate_release_copy

    clean = (
        'Вышло обновление 3.0.3 на boostudy.ru\n'
        '- Починили форму переноса урока\n'
        '- Теперь все поля сохраняются сразу'
    )
    assert validate_release_copy(clean, field_name='text_students') == []

    bad_em = 'Добавили раздел - всё работает — ура'
    assert any('—' in e for e in validate_release_copy(bad_em, field_name='text_students'))

    bad_en = 'Правки за 10–15 минут'
    assert any('–' in e for e in validate_release_copy(bad_en, field_name='text_teachers'))

    bad_eol_dot = 'Починили кнопку отправки.'
    assert any('точкой' in e for e in validate_release_copy(bad_eol_dot, field_name='text_students'))

    bad_mid_dot = 'Обновили расписание. Теперь всё быстрее'
    assert any('конце предложения' in e for e in validate_release_copy(bad_mid_dot, field_name='text_teachers'))


def test_reopen_cancelled_and_scheduled_and_reject_sent():
    from app import create_app

    app = create_app()
    client = app.test_client()
    with patch.dict('os.environ', {'TELEGRAM_MONITOR_TOKEN': 'tok-123'}):
        # 1. Cancelled -> reopen -> draft -> schedule -> send
        prop_c = SimpleNamespace(
            id=5, version='3.0.5', git_sha='1c32afed', title='Hotfix',
            text_students='S', text_teachers='T', status='cancelled',
            send_mode='all', audience='both', variant='auto', silent=False,
            scheduled_for=datetime(2026, 12, 26, 5, 0, tzinfo=timezone.utc),
            created_at=datetime(2026, 12, 25, 1, 0, tzinfo=timezone.utc),
            sent_at=None, sent_count=0, target_user_ids=[],
        )
        with patch('app.telegram.release_updates.db') as fake_db, \
             patch('app.telegram.release_updates.serialize_proposal_detail', side_effect=lambda p: {'proposal': {'id': p.id, 'status': p.status, 'scheduled_for': p.scheduled_for}}):
            fake_db.session.get.return_value = prop_c
            r = client.post('/internal/release-updates/5/reopen', headers={'Authorization': 'Bearer tok-123'})
            assert r.status_code == 200
            assert prop_c.status == 'draft'
            assert prop_c.scheduled_for is None
            assert r.get_json()['proposal']['status'] == 'draft'

        # Now schedule the reopened draft
        with patch('app.telegram.release_updates_api.db') as fake_db, \
             patch('app.telegram.release_updates_api.serialize_proposal_summary', side_effect=lambda p: {'id': p.id, 'status': p.status}):
            fake_db.session.get.return_value = prop_c
            r_sch = client.post(
                '/internal/release-updates/5/schedule',
                headers={'Authorization': 'Bearer tok-123'},
                json={'audience': 'both', 'scheduled_for_tomsk': '2026-12-26 12:00'},
            )
            assert r_sch.status_code == 200
            assert prop_c.status == 'scheduled'

        # Reopen scheduled -> draft
        with patch('app.telegram.release_updates.db') as fake_db, \
             patch('app.telegram.release_updates.serialize_proposal_detail', side_effect=lambda p: {'proposal': {'id': p.id, 'status': p.status}}):
            fake_db.session.get.return_value = prop_c
            r_uns = client.post('/internal/release-updates/5/reopen', headers={'Authorization': 'Bearer tok-123'})
            assert r_uns.status_code == 200
            assert prop_c.status == 'draft'
            assert prop_c.scheduled_for is None

        # Sent -> 409 already_sent
        prop_s = SimpleNamespace(id=2, status='sent', scheduled_for=None)
        with patch('app.telegram.release_updates.db') as fake_db:
            fake_db.session.get.return_value = prop_s
            r_sent = client.post('/internal/release-updates/2/reopen', headers={'Authorization': 'Bearer tok-123'})
            assert r_sent.status_code == 409
            assert r_sent.get_json()['error'] == 'already_sent'


def test_validate_release_copy_enforces_mandatory_header_when_version_given():
    from app.telegram.release_updates import RELEASE_FEEDBACK_CTA, validate_release_copy

    good = (
        'Вышло обновление 3.8.0 на boostudy.ru\n\n'
        '- Обновили шапку окна кода без лишних рамок\n'
        '- Ускорили подсветку скобок\n\n'
        f'{RELEASE_FEEDBACK_CTA}'
    )
    assert validate_release_copy(good, version='3.8.0') == []

    # Rejects missing mandatory feedback CTA
    no_cta = (
        'Вышло обновление 3.8.0 на boostudy.ru\n\n'
        '- Обновили шапку окна кода без лишних рамок\n'
        '- Ускорили подсветку скобок'
    )
    errs_cta = validate_release_copy(no_cta, version='3.8.0')
    assert any(RELEASE_FEEDBACK_CTA in e for e in errs_cta)

    # Rejects non-canonical bullets: '• ', '▪ ', '* ', '+ ', numbered lists, subheaders
    for bad_body in (
        '• Пункт с точкой списка\n- Второй пункт',
        '▪ Пункт с квадратом\n- Второй пункт',
        '* Пункт со звёздочкой\n- Второй пункт',
        '+ Пункт с плюсом\n- Второй пункт',
        '1. Нумерованный пункт с точкой\n2. Второй пункт',
        '2) Нумерованный пункт со скобкой\n- Второй пункт',
        'Что сделали:\n- Первый пункт\n- Второй пункт',
    ):
        errs = validate_release_copy(f'Вышло обновление 3.8.0 на boostudy.ru\n\n{bad_body}\n\n{RELEASE_FEEDBACK_CTA}', version='3.8.0')
        assert any('"- "' in e for e in errs), f'Expected "- " error for {bad_body!r}, got {errs}'

    # Enforces 2..6 bullet count
    errs_one = validate_release_copy(f'Вышло обновление 3.8.0 на boostudy.ru\n\n- Только один пункт\n\n{RELEASE_FEEDBACK_CTA}', version='3.8.0')
    assert any('от 2 до 6' in e for e in errs_one)
    seven_bullets = '\n'.join(f'- Пункт {i}' for i in range(1, 8))
    errs_seven = validate_release_copy(f'Вышло обновление 3.8.0 на boostudy.ru\n\n{seven_bullets}\n\n{RELEASE_FEEDBACK_CTA}', version='3.8.0')
    assert any('от 2 до 6' in e for e in errs_seven)

    # Missing header line
    bad_missing = f'- Обновили шапку окна кода\n- Второй пункт\n\n{RELEASE_FEEDBACK_CTA}'
    errs1 = validate_release_copy(bad_missing, version='3.8.0')
    assert any('Вышло обновление 3.8.0 на boostudy.ru' in e for e in errs1)

    # Wrong version in header
    bad_ver = f'Вышло обновление 3.7.0 на boostudy.ru\n\n- Первый пункт\n- Второй пункт\n\n{RELEASE_FEEDBACK_CTA}'
    errs2 = validate_release_copy(bad_ver, version='3.8.0')
    assert any('3.8.0' in e for e in errs2)

    # Missing blank line after header
    bad_noblank = f'Вышло обновление 3.8.0 на boostudy.ru\n- Первый пункт\n- Второй пункт\n\n{RELEASE_FEEDBACK_CTA}'
    errs3 = validate_release_copy(bad_noblank, version='3.8.0')
    assert any('пустая строка' in e for e in errs3)

    # Still catches forbidden em-dash, en-dash and trailing period
    bad_style = f'Вышло обновление 3.8.0 на boostudy.ru\n\n- Сделали — красиво.\n- И ещё 10–15 правок\n\n{RELEASE_FEEDBACK_CTA}'
    errs4 = validate_release_copy(bad_style, version='3.8.0')
    assert any('—' in e for e in errs4)
    assert any('–' in e for e in errs4)
    assert any('точкой' in e for e in errs4)

