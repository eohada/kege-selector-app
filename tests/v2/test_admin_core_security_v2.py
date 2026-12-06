import pytest

from app import db
from app.auth.rbac_utils import get_user_scope, has_permission
from app.models import Enrollment, LearningTrajectoryTemplate, User, UserProfile
from core.db_models import (
    AuditLog, BotErrorReport, BugReport, Lesson, PlatformBugReport, PlatformSupportComment, Student,
    TestCase as QATestCaseModel, TestStep as QATestStepModel,
)
from scripts.pocket_os_fixture_guard import FixtureOwnershipError, verify_fixture_ownership


def _login(client, user_id: int, sandbox_role: str | None = None):
    client.delete_cookie('session')
    with client.session_transaction() as session:
        session.clear()
        session['_user_id'] = str(user_id)
        session['_fresh'] = True
        if sandbox_role:
            session['sandbox_role'] = sandbox_role


def _create_user(username: str, role: str) -> User:
    user = User(
        username=username,
        email=f'{username}@example.test',
        role=role,
        is_active=True,
        password_hash='test-hash',
    )
    db.session.add(user)
    db.session.flush()
    return user


def test_sandbox_role_cannot_grant_privileges(app):
    with app.app_context():
        student = _create_user('r_a04_sandbox_student', 'student')
        chief_tester = _create_user('r_a04_chief_tester', 'chief_tester')
        student_id = student.id
        db.session.commit()

        assert has_permission(chief_tester, 'user.delete') is False
        assert get_user_scope(chief_tester)['can_see_all'] is False

    client = app.test_client()
    _login(client, student_id, sandbox_role='creator')
    response = client.post('/api/dev/switch_role', json={'role': 'creator'})
    assert response.status_code == 403
    assert client.get('/api/users').status_code == 403


def test_qa_case_and_report_access_is_assignment_scoped(app):
    with app.app_context():
        tester_one = _create_user('r_a04_tester_one', 'tester')
        tester_two = _create_user('r_a04_tester_two', 'tester')
        case_one = QATestCaseModel(title='Assigned one', area='QA', assigned_to_id=tester_one.id, status='ACTIVE')
        case_two = QATestCaseModel(title='Assigned two', area='QA', assigned_to_id=tester_two.id, status='ACTIVE')
        db.session.add_all([case_one, case_two])
        db.session.flush()
        step_two = QATestStepModel(test_case_id=case_two.id, step_number=1, action_text='step', expected_result='result')
        bug_two = BugReport(test_case_id=case_two.id, reporter_id=tester_two.id, title='private report')
        db.session.add_all([step_two, bug_two])
        db.session.commit()
        ids = {
            'tester_one': tester_one.id,
            'tester_two': tester_two.id,
            'case_one': case_one.id,
            'case_two': case_two.id,
            'step_two': step_two.id,
            'bug_two': bug_two.id,
        }

    client = app.test_client()
    _login(client, ids['tester_one'])
    assert client.get(f"/api/qa/test-cases/{ids['case_one']}").status_code == 200
    assert client.get(f"/api/qa/test-cases/{ids['case_two']}").status_code == 403
    assert client.get(f"/api/qa/test-cases/{ids['case_two']}/steps").status_code == 403
    assert client.get(f"/api/qa/bug-reports/{ids['bug_two']}/comments").status_code == 403
    assert client.post(f"/api/qa/test-steps/{ids['step_two']}/toggle").status_code == 403

    with app.app_context():
        step = db.session.get(QATestStepModel, ids['step_two'])
        assert step.is_completed is False

    _login(client, ids['tester_two'])
    assert client.get(f"/api/qa/test-cases/{ids['case_two']}").status_code == 200
    assert client.post(f"/api/qa/test-steps/{ids['step_two']}/toggle").status_code == 200


def test_tester_cannot_manage_global_qa_or_course_templates(app):
    with app.app_context():
        tester = _create_user('r_a04_scope_tester', 'tester')
        teacher_one = _create_user('r_a04_teacher_one', 'teacher')
        teacher_two = _create_user('r_a04_teacher_two', 'teacher')
        template = LearningTrajectoryTemplate(owner_user_id=teacher_one.id, title='Private template')
        db.session.add(template)
        db.session.commit()
        ids = {'tester': tester.id, 'teacher_one': teacher_one.id, 'teacher_two': teacher_two.id}

    client = app.test_client()
    _login(client, ids['tester'])
    assert client.get('/chief-tester/users/search?q=teacher').status_code == 403
    assert client.post(f"/admin/impersonate/{ids['teacher_one']}", data={'reason': 'QA'}).status_code == 403
    assert client.get('/course-templates').status_code == 403

    _login(client, ids['teacher_two'])
    response = client.get('/course-templates')
    assert response.status_code == 200
    assert response.get_json()['templates'] == []

    _login(client, ids['teacher_one'])
    response = client.get('/course-templates')
    assert response.status_code == 200
    assert [item['title'] for item in response.get_json()['templates']] == ['Private template']


def test_impersonation_requires_admin_reason_and_qa_target(app):
    with app.app_context():
        admin = _create_user('r_a04_impersonation_admin', 'admin')
        tester = _create_user('r_a04_impersonation_tester', 'tester')
        student = _create_user('r_a04_impersonation_student', 'student')
        creator = _create_user('r_a04_impersonation_creator', 'creator')
        db.session.commit()
        ids = {'admin': admin.id, 'tester': tester.id, 'student': student.id, 'creator': creator.id}

    client = app.test_client()
    _login(client, ids['tester'])
    assert client.post(
        f"/admin/impersonate/{ids['student']}", data={'reason': 'QA case review'}
    ).status_code == 403

    _login(client, ids['admin'])
    assert client.get(f"/admin/impersonate/{ids['student']}").status_code == 405
    assert client.post(f"/admin/impersonate/{ids['student']}").status_code == 400
    response = client.post(
        f"/admin/impersonate/{ids['student']}", data={'reason': 'QA case review'}
    )
    assert response.status_code == 302
    with client.session_transaction() as session:
        assert session['impersonator_id'] == ids['admin']
        assert session['admin_impersonation_target_id'] == ids['student']

    assert client.post(
        f"/admin/impersonate/{ids['creator']}", data={'reason': 'QA case review'}
    ).status_code == 403
    assert client.post('/admin/impersonate/stop').status_code == 302
    with client.session_transaction() as session:
        assert 'impersonator_id' not in session
        assert session['_user_id'].split(':', 1)[0] == str(ids['admin'])


def test_support_user_directory_is_paged_and_hides_personal_details(app):
    with app.app_context():
        support = _create_user('r_a04_support', 'support')
        target = _create_user('r_a04_support_target', 'student')
        db.session.add(UserProfile(
            user_id=target.id,
            first_name='Private',
            last_name='Name',
            phone='+70000000000',
            telegram_id='private-telegram-id',
        ))
        db.session.commit()
        support_id = support.id
        target_id = target.id

    client = app.test_client()
    _login(client, support_id)
    response = client.get('/api/users?per_page=1&page=1')
    assert response.status_code == 200
    payload = response.get_json()
    assert payload['per_page'] == 1
    assert len(payload['users']) == 1
    assert all('profile' not in user for user in payload['users'])
    assert client.get(f'/api/users/{target_id}').status_code == 403
    search = client.get('/api/users?search=SUPPORT_TARGET')
    assert search.status_code == 200
    assert [user['id'] for user in search.get_json()['users']] == [target_id]
    assert client.get(f'/api/users?search={target_id}').get_json()['total'] == 1
    assert client.get('/api/users?search=target%40example.test').get_json()['total'] == 0
    assert client.get(f"/api/users?search={'x' * 101}").status_code == 400


def test_admin_password_reset_sends_recovery_link_and_revokes_sessions(app, monkeypatch):
    with app.app_context():
        admin = _create_user('r_a04_reset_admin', 'admin')
        target = _create_user('r_a04_reset_target', 'student')
        old_version = target.session_version
        ids = {'admin': admin.id, 'target': target.id}
        db.session.commit()

    sent_user_ids = []

    def fake_send_recovery(user):
        sent_user_ids.append(user.id)
        return True

    monkeypatch.setattr('app.auth.routes.send_password_reset_link', fake_send_recovery)
    client = app.test_client()
    _login(client, ids['admin'])
    response = client.post(
        f"/api/users/{ids['target']}/reset-password",
        json={'reason': 'User requested account recovery'},
    )
    assert response.status_code == 200
    assert response.get_json()['recovery_email_sent'] is True
    assert 'password' not in response.get_json()
    assert sent_user_ids == [ids['target']]
    with app.app_context():
        refreshed = db.session.get(User, ids['target'])
        assert refreshed.must_change_password is True
        assert refreshed.session_version == old_version + 1


def test_admin_cannot_deactivate_last_active_creator(app):
    with app.app_context():
        admin = _create_user('r_a04_last_creator_admin', 'admin')
        creator = _create_user('r_a04_last_creator_target', 'creator')
        ids = {'admin': admin.id, 'creator': creator.id}
        db.session.commit()

    client = app.test_client()
    _login(client, ids['admin'])
    response = client.post(
        f"/api/users/{ids['creator']}/activate",
        json={'is_active': False, 'reason': 'Security review'},
    )
    assert response.status_code == 409
    with app.app_context():
        creator = db.session.get(User, ids['creator'])
        assert creator.is_active is True


def test_remote_admin_token_scopes_are_endpoint_specific(app, monkeypatch):
    monkeypatch.setenv('ENVIRONMENT', 'local')
    monkeypatch.setenv('ENV_LOCAL_TOKEN', 'test-remote-admin-token')
    monkeypatch.delenv('ENV_LOCAL_SCOPES', raising=False)
    monkeypatch.delenv('REMOTE_ADMIN_SCOPES', raising=False)
    with app.app_context():
        ticket = PlatformBugReport(description='Service-scope fixture')
        db.session.add(ticket)
        db.session.commit()
        ticket_id = ticket.id
    client = app.test_client()
    headers = {'X-Admin-Token': 'test-remote-admin-token'}

    assert client.get('/internal/remote-admin/status', headers=headers).status_code == 403
    assert client.get('/internal/remote-admin/api/platform/operations', headers=headers).status_code == 403
    assert client.get('/internal/remote-admin/api/support/tickets', headers=headers).status_code == 403
    monkeypatch.setenv('ENV_LOCAL_SCOPES', 'platform.view,maintenance.preview')
    assert client.get('/internal/remote-admin/status', headers=headers).status_code == 200
    assert client.get('/internal/remote-admin/api/platform/operations', headers=headers).status_code == 200
    assert client.get('/internal/remote-admin/api/maintenance', headers=headers).status_code == 200
    assert client.get('/internal/remote-admin/api/support/tickets', headers=headers).status_code == 403
    monkeypatch.setenv('ENV_LOCAL_SCOPES', 'platform.view,maintenance.preview,support.view')
    assert client.get('/internal/remote-admin/api/support/tickets', headers=headers).status_code == 200
    assert client.post(
        f'/internal/remote-admin/api/support/tickets/{ticket_id}',
        headers=headers,
        json={'priority': 'high', 'reason': 'Service scope must not manage tickets'},
    ).status_code == 403
    assert client.post(
        '/internal/remote-admin/api/maintenance',
        headers=headers,
        json={'enabled': True, 'message': 'Maintenance', 'reason': 'Planned operation'},
    ).status_code == 403
    monkeypatch.setenv('ENV_LOCAL_SCOPES', 'platform.view,maintenance.preview,support.view,support.manage')
    assert client.post(
        f'/internal/remote-admin/api/support/tickets/{ticket_id}',
        headers=headers,
        json={'priority': 'high', 'reason': 'Service support triage'},
    ).status_code == 200


def test_remote_admin_user_creation_uses_recovery_not_submitted_password(app, monkeypatch):
    monkeypatch.setenv('ENVIRONMENT', 'local')
    monkeypatch.setenv('ENV_LOCAL_TOKEN', 'test-remote-admin-token')
    monkeypatch.setenv('ENV_LOCAL_SCOPES', 'user.create')
    sent_user_ids = []

    def fake_send_recovery(user):
        sent_user_ids.append(user.id)
        return True

    monkeypatch.setattr('app.auth.routes.send_password_reset_link', fake_send_recovery)
    client = app.test_client()
    response = client.post(
        '/internal/remote-admin/api/users',
        headers={'X-Admin-Token': 'test-remote-admin-token'},
        json={
            'username': 'r_a04_remote_created',
            'email': 'remote-created@example.test',
            'role': 'student',
            'password': 'must-not-be-used',
        },
    )
    assert response.status_code == 201
    assert response.get_json()['user']['recovery_email_sent'] is True
    assert sent_user_ids == [response.get_json()['user']['id']]
    with app.app_context():
        user = db.session.get(User, sent_user_ids[0])
        assert user.must_change_password is True
        assert user.check_password('must-not-be-used') is False


def test_teacher_registry_and_access_require_teacher_permissions(app):
    with app.app_context():
        matrix_roles = (
            'creator', 'chief_admin', 'admin', 'chief_tester', 'content_maker', 'designer',
            'tutor', 'teacher', 'student', 'parent', 'tester', 'support',
        )
        actors = {
            role: _create_user(f'r_a04_teacher_matrix_{role}', role)
            for role in matrix_roles
        }
        admin = actors['admin']
        student = actors['student']
        teacher = _create_user('r_a04_teacher_record', 'teacher')
        teacher_two = _create_user('r_a04_teacher_record_2', 'teacher')
        inactive_teacher = _create_user('r_a04_teacher_inactive', 'teacher')
        inactive_teacher.is_active = False
        db.session.add_all([
            Enrollment(student_id=student.id, tutor_id=teacher.id, subject='informatics', status='active'),
            Enrollment(student_id=student.id, tutor_id=teacher.id, subject='mathematics', status='active'),
            Enrollment(student_id=student.id, tutor_id=teacher_two.id, subject='informatics', status='active'),
            Lesson(teacher_id=teacher.id, status='completed'),
            Lesson(teacher_id=teacher.id, status='planned'),
            Lesson(teacher_id=teacher.id, status='scheduled'),
            Lesson(teacher_id=teacher.id, status='in_progress'),
            Lesson(teacher_id=teacher.id, status='cancelled'),
            Lesson(teacher_id=teacher_two.id, status='completed'),
        ])
        teacher_version = teacher.session_version
        ids = {
            'admin': admin.id,
            'student': student.id,
            'teacher': teacher.id,
            'teacher_two': teacher_two.id,
            'inactive_teacher': inactive_teacher.id,
            'actors': {role: actor.id for role, actor in actors.items()},
        }
        db.session.commit()

    client = app.test_client()
    assert client.get('/api/teachers').status_code == 302
    _login(client, ids['student'])
    assert client.get('/api/teachers').status_code == 403
    _login(client, ids['admin'])
    listing = client.get('/api/teachers?per_page=50&search=r_a04_teacher_')
    assert listing.status_code == 200
    listed_ids = {item['id'] for item in listing.get_json()['teachers']}
    assert {ids['teacher'], ids['teacher_two'], ids['inactive_teacher']} <= listed_ids
    filtered = client.get(
        '/api/teachers?search=teacher_record&is_active=true&subject=Informatics'
        '&sort_by=username&sort_order=asc'
    )
    assert filtered.status_code == 200
    filtered_teachers = filtered.get_json()['teachers']
    assert [item['id'] for item in filtered_teachers] == [ids['teacher'], ids['teacher_two']]
    assert filtered_teachers[0]['subjects'] == ['informatics', 'mathematics']
    assert filtered_teachers[0]['active_student_count'] == 1
    assert filtered_teachers[0]['completed_lesson_count'] == 1
    assert filtered_teachers[0]['planned_lesson_count'] == 2
    assert filtered_teachers[0]['in_progress_lesson_count'] == 1
    assert filtered_teachers[1]['completed_lesson_count'] == 1
    assert filtered_teachers[1]['planned_lesson_count'] == 0
    descending = client.get(
        '/api/teachers?search=teacher_record&is_active=true&subject=informatics'
        '&sort_by=username&sort_order=desc'
    )
    assert [item['id'] for item in descending.get_json()['teachers']] == [
        ids['teacher_two'], ids['teacher']
    ]
    inactive = client.get('/api/teachers?is_active=false')
    assert [item['id'] for item in inactive.get_json()['teachers']] == [ids['inactive_teacher']]
    assert client.get('/api/teachers?is_active=perhaps').status_code == 400
    assert client.get('/api/teachers?sort_by=password_hash').status_code == 400
    assert client.get('/api/teachers?search=%25').get_json()['total'] == 0
    by_id = client.get(f"/api/teachers?search={ids['teacher']}").get_json()['teachers']
    assert [item['id'] for item in by_id] == [ids['teacher']]
    assert client.get(f"/api/teachers?search={'x' * 101}").status_code == 400
    assert client.post(
        f"/api/teachers/{ids['teacher']}/access",
        json={'is_active': False},
    ).status_code == 400
    changed = client.post(
        f"/api/teachers/{ids['teacher']}/access",
        json={'is_active': False, 'reason': 'Access review'},
    )
    assert changed.status_code == 200
    with app.app_context():
        teacher = db.session.get(User, ids['teacher'])
        assert teacher.is_active is False
        assert teacher.session_version == teacher_version + 1

    permitted_roles = {'creator', 'chief_admin', 'admin'}
    for role, actor_id in ids['actors'].items():
        _login(client, actor_id)
        expected_status = 200 if role in permitted_roles else 403
        assert client.get('/api/teachers').status_code == expected_status, role
        access = client.post(
            f"/api/teachers/{ids['inactive_teacher']}/access",
            json={'is_active': role in permitted_roles, 'reason': 'Role matrix check'},
        )
        assert access.status_code == expected_status, role


def test_audit_log_api_is_limited_to_audit_roles_and_exact_service_scope(app, monkeypatch):
    roles = (
        'creator', 'chief_admin', 'admin', 'chief_tester', 'content_maker', 'designer',
        'tutor', 'teacher', 'student', 'parent', 'tester', 'support',
    )
    with app.app_context():
        actors = {
            role: _create_user(f'r_a04_audit_matrix_{role}', role)
            for role in roles
        }
        actor_ids = {role: actor.id for role, actor in actors.items()}
        db.session.commit()

    client = app.test_client()
    endpoint = '/internal/remote-admin/api/audit-logs'
    assert client.get(endpoint).status_code == 401
    permitted_roles = {'creator', 'chief_admin', 'admin'}
    for role, actor_id in actor_ids.items():
        _login(client, actor_id)
        expected_status = 200 if role in permitted_roles else 403
        assert client.get(endpoint).status_code == expected_status, role

    with client.session_transaction() as session:
        session.clear()
    monkeypatch.setenv('ENVIRONMENT', 'testing')
    monkeypatch.setenv('ENV_TESTING_TOKEN', 'synthetic-audit-scope-token')
    monkeypatch.setenv('ENV_TESTING_SCOPES', 'audit.view')
    scoped = client.get(endpoint, headers={'X-Admin-Token': 'synthetic-audit-scope-token'})
    assert scoped.status_code == 200
    monkeypatch.setenv('ENV_TESTING_SCOPES', 'platform.view')
    out_of_scope = client.get(endpoint, headers={'X-Admin-Token': 'synthetic-audit-scope-token'})
    assert out_of_scope.status_code == 403


def test_audit_log_database_errors_do_not_leak_exception_details(app, monkeypatch):
    class SortField:
        @staticmethod
        def desc():
            return None

    class BrokenQuery:
        @staticmethod
        def order_by(*_args, **_kwargs):
            raise RuntimeError('sensitive database connection detail')

    class BrokenAuditLog:
        timestamp = SortField()
        query = BrokenQuery()

    with app.app_context():
        owner = _create_user('r_a04_audit_error_owner', 'creator')
        owner_id = owner.id
        db.session.commit()

    monkeypatch.setattr('app.admin.remote_admin_api.AuditLog', BrokenAuditLog)
    client = app.test_client()
    _login(client, owner_id)
    response = client.get('/internal/remote-admin/api/audit-logs')
    assert response.status_code == 500
    assert response.get_json() == {'error': 'Unable to retrieve audit logs'}
    assert b'sensitive database connection detail' not in response.data


def test_support_ticket_access_and_replies_are_scoped_and_audited(app):
    with app.app_context():
        support = _create_user('r_a04_support_agent', 'support')
        reporter = _create_user('r_a04_support_reporter', 'student')
        ticket = BotErrorReport(user_id=reporter.id, message='Synthetic issue', status='new')
        platform_ticket = PlatformBugReport(user_id=reporter.id, description='Platform issue', status='new')
        db.session.add_all([ticket, platform_ticket])
        db.session.commit()
        support_id, ticket_id, platform_ticket_id, reporter_id = support.id, ticket.report_id, platform_ticket.id, reporter.id

    client = app.test_client()
    _login(client, support_id)
    response = client.get('/internal/remote-admin/api/support/tickets?page=1&per_page=10')
    assert response.status_code == 200
    assert response.json['tickets'][0]['id'] == platform_ticket_id
    assert response.json['tickets'][0]['priority'] == 'normal'
    assert 'email' not in response.json['tickets'][0]
    assert client.post(
        f'/internal/remote-admin/api/bot/errors/{ticket_id}/reply',
        json={'reply': 'Synthetic answer', 'reason': 'Responding to the submitted support request'},
    ).status_code == 200
    assert client.post(
        f'/internal/remote-admin/api/bot/errors/{ticket_id}/status',
        json={'status': 'closed', 'reason': 'Issue resolved after response'},
    ).status_code == 200
    assert client.post(
        f'/internal/remote-admin/api/bot/errors/{ticket_id}/status',
        json={'status': 'new', 'reason': 'invalid backward transition'},
    ).status_code == 409

    with app.app_context():
        report = db.session.get(BotErrorReport, ticket_id)
        assert report.status == 'closed'
        assert report.admin_reply == 'Synthetic answer'
        events = AuditLog.query.filter(AuditLog.action.in_(['support_reply', 'support_status_changed'])).all()
        assert len(events) == 2
        assert all(event.user_id == support_id for event in events)
        assert all('timestamp_utc' in event.get_metadata() for event in events)
        assert all('Synthetic answer' not in str(event.get_metadata()) for event in events)

    _login(client, reporter_id)
    assert client.get('/internal/remote-admin/api/support/tickets').status_code == 403


def test_platform_support_core_scopes_roles_and_audits_changes(app):
    with app.app_context():
        support = _create_user('r_a04_support_core', 'support')
        support_assignee = _create_user('r_a04_support_assignee', 'support')
        reporter = _create_user('r_a04_support_core_reporter', 'student')
        denied_users = {
            role: _create_user(f'r_a04_support_denied_{role}', role)
            for role in ('student', 'parent', 'teacher', 'tutor', 'tester', 'chief_tester')
        }
        admin = _create_user('r_a04_support_core_admin', 'admin')
        chief_admin = _create_user('r_a04_support_core_chief_admin', 'chief_admin')
        creator = _create_user('r_a04_support_core_creator', 'creator')
        first = PlatformBugReport(user_id=reporter.id, description='Synthetic access issue')
        second = PlatformBugReport(user_id=reporter.id, description='Synthetic billing issue', category='billing')
        db.session.add_all([first, second])
        db.session.commit()
        ids = {
            'support': support.id,
            'assignee': support_assignee.id,
            'reporter': reporter.id,
            'teacher': denied_users['teacher'].id,
            'denied': {role: user.id for role, user in denied_users.items()},
            'admin': admin.id,
            'chief_admin': chief_admin.id,
            'creator': creator.id,
            'ticket': first.id,
        }

    client = app.test_client()
    assert client.get('/api/bug_reports').status_code == 302
    assert client.get('/internal/remote-admin/api/support/tickets').status_code == 401

    for role, user_id in ids['denied'].items():
        _login(client, user_id)
        assert client.get('/api/bug_reports').status_code == 403, role
        assert client.get('/internal/remote-admin/api/support/tickets').status_code == 403, role
        assert client.post(
            f"/internal/remote-admin/api/support/tickets/{ids['ticket']}",
            json={'priority': 'high', 'reason': 'Role denial check'},
        ).status_code == 403, role

    for user_id in (ids['admin'], ids['chief_admin'], ids['creator']):
        _login(client, user_id)
        assert client.get('/api/bug_reports').status_code == 200

    _login(client, ids['support'])
    listing = client.get('/api/bug_reports?page=1&per_page=1')
    assert listing.status_code == 200
    assert listing.json['pagination']['total'] == 2
    assert listing.json['pagination']['pages'] == 2
    assert client.post(
        f"/api/bug_reports/{ids['ticket']}/status",
        json={'status': 'in_progress'},
    ).status_code == 400
    assert client.post(
        f"/api/bug_reports/{ids['ticket']}/status",
        json={'status': 'in_progress', 'reason': 'Support accepted the case'},
    ).status_code == 200
    assert client.post(
        f"/api/bug_reports/{ids['ticket']}/status",
        json={'status': 'resolved', 'reason': 'Requester issue reproduced and resolved'},
    ).status_code == 200
    assert client.post(
        f"/api/bug_reports/{ids['ticket']}/status",
        json={'status': 'new', 'reason': 'Invalid resolved transition'},
    ).status_code == 409

    updated = client.post(
        f"/internal/remote-admin/api/support/tickets/{ids['ticket']}",
        json={
            'category': 'technical',
            'priority': 'high',
            'assignee_id': ids['assignee'],
            'reason': 'Assigning and prioritizing an active support request',
        },
    )
    assert updated.status_code == 200
    assert updated.json['ticket']['category'] == 'technical'
    assert updated.json['ticket']['priority'] == 'high'
    assert updated.json['ticket']['assignee']['id'] == ids['assignee']
    assert client.post(
        f"/internal/remote-admin/api/support/tickets/{ids['ticket']}",
        json={'assignee_id': ids['teacher'], 'reason': 'Reject unsupported assignee'},
    ).status_code == 400

    note = client.post(
        f"/internal/remote-admin/api/support/tickets/{ids['ticket']}/comments",
        json={'comment': 'Private synthetic diagnosis note', 'reason': 'Recording technical triage'},
    )
    assert note.status_code == 201
    detail = client.get(f"/internal/remote-admin/api/support/tickets/{ids['ticket']}")
    assert detail.status_code == 200
    assert detail.json['private_comments'][0]['body'] == 'Private synthetic diagnosis note'
    assert any(event['action'] == 'support_ticket_updated' for event in detail.json['activity'])
    assert any(event['action'] == 'support_ticket_comment_added' for event in detail.json['activity'])

    with app.app_context():
        ticket = db.session.get(PlatformBugReport, ids['ticket'])
        assert ticket.status == 'resolved'
        assert ticket.assignee_id == ids['assignee']
        assert db.session.query(PlatformSupportComment).filter_by(report_id=ids['ticket']).count() == 1
        events = AuditLog.query.filter_by(entity='PlatformBugReport', entity_id=ids['ticket']).all()
        assert len(events) == 4
        assert all('timestamp_utc' in event.get_metadata() for event in events)
        assert all('Private synthetic diagnosis note' not in str(event.get_metadata()) for event in events)


def test_platform_support_intake_returns_ticket_id_and_discards_url_secrets(app, monkeypatch):
    with app.app_context():
        reporter = _create_user('r_a04_support_intake_reporter', 'student')
        creator = _create_user('r_a04_support_intake_creator', 'creator')
        reporter_id, creator_id = reporter.id, creator.id
        db.session.commit()
    notifications = []
    monkeypatch.setattr(
        'app.telegram.user_notify.notify_user_by_id',
        lambda user_id, message, kind=None: notifications.append((user_id, kind)),
    )

    client = app.test_client()
    _login(client, reporter_id)
    response = client.post(
        '/api/bug_report',
        json={
            'description': 'Synthetic report intake',
            'category': 'technical',
            'url_context': 'https://example.test/lesson/42?token=sample-secret#step',
        },
    )
    assert response.status_code == 200
    assert response.json['ticket_id']
    assert notifications == [(creator_id, 'system_errors')]
    with app.app_context():
        report = db.session.get(PlatformBugReport, response.json['ticket_id'])
        assert report.category == 'technical'
        assert report.url_context == '/lesson/42'


def test_administrative_audit_history_is_not_bulk_deletable(app):
    with app.app_context():
        admin = _create_user('r_a04_audit_admin', 'admin')
        audit = AuditLog(user_id=admin.id, action='fixture_action', entity='Fixture', status='success')
        db.session.add(audit)
        db.session.commit()
        admin_id, audit_id = admin.id, audit.id

    client = app.test_client()
    _login(client, admin_id)
    assert client.post('/admin-testers/clear-all').status_code == 410
    with app.app_context():
        assert db.session.get(AuditLog, audit_id) is not None


def test_pocket_os_fixture_guard_requires_the_exact_synthetic_pair(app):
    with app.app_context():
        teacher = _create_user('qa_fixture_teacher', 'teacher')
        student_user = _create_user('qa_fixture_student', 'student')
        other_teacher = _create_user('qa_fixture_other_teacher', 'teacher')
        other_student = _create_user('qa_fixture_other_student', 'student')
        profile = Student(user_id=student_user.id, mentor_id=teacher.id, name='Synthetic QA student', is_active=True)
        db.session.add(profile)
        db.session.flush()
        lesson = Lesson(teacher_id=teacher.id, student_id=profile.student_id)
        db.session.add(lesson)
        db.session.flush()

        verify_fixture_ownership(
            lesson=lesson,
            teacher_user=teacher,
            student_user=student_user,
            student_profile=profile,
            expected_teacher_username=teacher.username,
            expected_student_username=student_user.username,
        )
        wrong_teacher_lesson = Lesson(teacher_id=other_teacher.id, student_id=profile.student_id)
        with pytest.raises(FixtureOwnershipError):
            verify_fixture_ownership(
                lesson=wrong_teacher_lesson,
                teacher_user=teacher,
                student_user=student_user,
                student_profile=profile,
                expected_teacher_username=teacher.username,
                expected_student_username=student_user.username,
            )
        with pytest.raises(FixtureOwnershipError):
            verify_fixture_ownership(
                lesson=lesson,
                teacher_user=teacher,
                student_user=other_student,
                student_profile=profile,
                expected_teacher_username=teacher.username,
                expected_student_username=other_student.username,
            )
        db.session.rollback()


def test_admin_api_role_matrix_covers_sensitive_operations(app):
    roles = (
        'creator', 'chief_admin', 'admin', 'chief_tester', 'content_maker', 'designer',
        'tutor', 'teacher', 'student', 'parent', 'tester', 'support',
    )
    with app.app_context():
        actors = {
            role: _create_user(f'r_a04_api_matrix_{role}', role)
            for role in roles
        }
        target = _create_user('r_a04_api_matrix_target', 'student')
        teacher = _create_user('r_a04_api_matrix_target_teacher', 'teacher')
        ticket = PlatformBugReport(description='Synthetic role-matrix ticket')
        db.session.add(ticket)
        db.session.commit()
        actor_ids = {role: actor.id for role, actor in actors.items()}
        target_id, teacher_id, ticket_id = target.id, teacher.id, ticket.id

    privileged = {'creator', 'chief_admin', 'admin'}
    directory_roles = privileged | {'support'}
    support_roles = privileged | {'support'}
    client = app.test_client()
    cases = (
        ('user directory', 'GET', '/api/users', None, directory_roles, 200),
        ('user details', 'GET', f'/api/users/{target_id}', None, privileged, 200),
        ('user creation', 'POST', '/api/users', {}, privileged, 400),
        ('user profile edit', 'PUT', f'/api/users/{target_id}', {'username': ''}, privileged, 400),
        (
            'user role edit', 'PUT', f'/api/users/{target_id}',
            {'role': 'designer', 'profile': 'invalid', 'reason': 'Role matrix check'},
            privileged, 400,
        ),
        ('password reset', 'POST', f'/api/users/{target_id}/reset-password', {}, privileged, 400),
        (
            'user status change', 'POST', f'/api/users/{target_id}/activate',
            {'is_active': 'invalid', 'reason': 'Role matrix check'}, privileged, 400,
        ),
        ('teacher directory', 'GET', '/api/teachers', None, privileged, 200),
        (
            'teacher access change', 'POST', f'/api/teachers/{teacher_id}/access',
            {'is_active': 'invalid', 'reason': 'Role matrix check'}, privileged, 400,
        ),
        ('platform metrics', 'GET', '/internal/remote-admin/api/stats', None, privileged, 200),
        ('platform operations snapshot', 'GET', '/internal/remote-admin/api/platform/operations', None, privileged, 200),
        ('support directory', 'GET', '/internal/remote-admin/api/support/tickets', None, support_roles, 200),
        (
            'support ticket update', 'POST', f'/internal/remote-admin/api/support/tickets/{ticket_id}',
            {'reason': 'Role matrix check', 'unsupported': True}, support_roles, 400,
        ),
        (
            'support private comment', 'POST',
            f'/internal/remote-admin/api/support/tickets/{ticket_id}/comments',
            {}, support_roles, 400,
        ),
        ('maintenance preview', 'GET', '/internal/remote-admin/api/maintenance', None, privileged, 200),
        (
            'maintenance apply', 'POST', '/internal/remote-admin/api/maintenance',
            {'enabled': 'invalid', 'message': '', 'reason': 'Role matrix check'},
            {'creator', 'chief_admin'}, 400,
        ),
        ('tariff directory', 'GET', '/internal/remote-admin/api/tariffs', None, privileged, 200),
    )

    for role, actor_id in actor_ids.items():
        _login(client, actor_id)
        for label, method, path, payload, allowed_roles, allowed_status in cases:
            response = client.open(path, method=method, json=payload)
            expected = allowed_status if role in allowed_roles else 403
            assert response.status_code == expected, (
                f'{role} {method} {path} ({label}): expected {expected}, got '
                f'{response.status_code}: {response.get_data(as_text=True)[:300]}'
            )

    impersonation_roles = {'creator', 'chief_admin', 'admin'}
    for role, actor_id in actor_ids.items():
        _login(client, actor_id)
        response = client.post(
            f'/admin/impersonate/{target_id}',
            data={'reason': 'Role matrix check'},
        )
        expected = 302 if role in impersonation_roles else 403
        assert response.status_code == expected, f'{role} impersonation: {response.status_code}'
        if role in impersonation_roles:
            assert client.post('/admin/impersonate/stop').status_code == 302

    with app.app_context():
        target = db.session.get(User, target_id)
        assert target.role == 'student'
        assert target.is_active is True
        assert target.must_change_password is False
        assert db.session.query(PlatformSupportComment).filter_by(report_id=ticket_id).count() == 0
