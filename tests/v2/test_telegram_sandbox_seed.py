import pytest

from app.telegram import sandbox_qa_seed as seed


@pytest.fixture
def sandbox_env(app, monkeypatch, tmp_path):
    monkeypatch.setattr(app, 'root_path', str(tmp_path))
    monkeypatch.setenv('ENVIRONMENT', 'sandbox')
    monkeypatch.setenv('TELEGRAM_DELIVERY_DISABLED', '1')
    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    monkeypatch.setenv('DATABASE_URL', 'postgresql://boostudy_sandbox_runtime:synthetic@sandbox-db:5432/boostudy_sandbox')
    monkeypatch.setenv('TELEGRAM_MINI_APP_PILOT_ONLY', '1')
    monkeypatch.setenv('TELEGRAM_MINI_APP_ALLOWLIST_CHAT_IDS', '10001,10002,10003,10004,10005,10006')
    return {'chat_ids': {'teacher': 10001, 'student': 10002, 'parent': 10003, 'admin': 10004, 'creator': 10005},
            'passwords': {role: 'synthetic-password-for-' + role for role in seed.PROFILES}}


def test_seed_refuses_wrong_environment_database_and_duplicate_identities(app, sandbox_env, monkeypatch):
    from app.models import db

    with app.app_context():
        if db.engine.dialect.name != 'postgresql':
            pytest.skip('Requires disposable PostgreSQL')
        with pytest.raises(ValueError, match='Unexpected Sandbox database'):
            seed.seed(db.session, 'abcdef123456', sandbox_env, apply=True)
        db.session.rollback()
        monkeypatch.setattr(seed, '_database_identity', lambda session: ('boostudy_sandbox', 'boostudy_sandbox_runtime'))
        with pytest.raises(ValueError, match='Distinct'):
            seed.seed(db.session, 'abcdef123456', {**sandbox_env, 'chat_ids': {**sandbox_env['chat_ids'],
                      'admin': sandbox_env['chat_ids']['teacher']}}, apply=True)
        with pytest.raises(ValueError, match='allowlist'):
            seed.seed(db.session, 'abcdef123456', {**sandbox_env, 'chat_ids': {**sandbox_env['chat_ids'],
                      'admin': 99999}}, apply=True)
        with pytest.raises(ValueError, match='passwords'):
            seed.seed(db.session, 'abcdef123456', {**sandbox_env, 'passwords': {}}, apply=True)
        monkeypatch.setenv('ENVIRONMENT', 'production')
        with pytest.raises(ValueError, match='isolation'):
            seed.seed(db.session, 'abcdef123456', sandbox_env, apply=True)


def test_qa_material_never_overwrites_or_follows_existing_files(app, sandbox_env, tmp_path):
    from app.models import db

    with app.app_context():
        name = seed._material_file(db.session, 'abcdef123456', create=True)
        path = tmp_path / 'static' / 'uploads' / 'library' / name
        assert path.read_bytes() == seed.MATERIAL_CONTENT
        path.write_text('different')
        with pytest.raises(ValueError, match='file differs'):
            seed._material_file(db.session, 'abcdef123456', create=True)
        assert path.read_text() == 'different'
        path.unlink()
        outside = tmp_path / 'outside.txt'
        outside.write_text('private')
        path.symlink_to(outside)
        with pytest.raises(OSError):
            seed._material_file(db.session, 'abcdef123456', create=True)
        assert outside.read_text() == 'private'


def test_seed_is_atomic_idempotent_and_never_relinks_existing_users(app, sandbox_env, monkeypatch, tmp_path):
    from app.models import (ExamSkill, FamilyTie, LessonOutcome, LibraryMaterial, Student, StudentSkill,
                            TaskTemplate, TemplateTask, User, UserProfile, db)

    with app.app_context():
        if db.engine.dialect.name != 'postgresql':
            pytest.skip('Requires disposable PostgreSQL')
        monkeypatch.setattr(seed, '_database_identity', lambda session: ('boostudy_sandbox', 'boostudy_sandbox_runtime'))
        assert seed.seed(db.session, 'abcdef123456', sandbox_env) == 'planned'
        db.session.rollback()
        assert User.query.count() == 0
        assert seed.seed(db.session, 'abcdef123456', sandbox_env, apply=True) == 'created'
        db.session.commit()
        assert User.query.filter_by(is_qa_pool=True).count() == 6
        assert Student.query.count() == 2 and FamilyTie.query.filter_by(is_confirmed=True).count() == 2
        assert UserProfile.query.filter(UserProfile.telegram_chat_id.isnot(None)).count() == 5
        material = LibraryMaterial.query.one()
        assert material.teacher_id == User.query.filter_by(role='teacher').one().id
        template = TaskTemplate.query.one()
        assert template.created_by == material.teacher_id
        assert TemplateTask.query.filter_by(template_id=template.template_id).count() == 1
        student = Student.query.filter_by(user_id=User.query.filter_by(role='student', username=
            'oristera-telegram-qa-abcdef123456-student').one().id).one()
        skills = StudentSkill.query.filter_by(student_id=student.student_id).all()
        assert {s.mastery_percent for s in skills} == {40, 90}
        assert ExamSkill.query.filter(ExamSkill.topic_code.like('oristera-telegram-qa:abcdef123456:%')).count() == 2
        assert not any(s.is_active for s in ExamSkill.query.filter(
            ExamSkill.topic_code.like('oristera-telegram-qa:abcdef123456:%')).all())
        assert any(outcome.covered == ['QA: сортировка'] for outcome in LessonOutcome.query.all())
        skills[0].mastery_percent = 77
        db.session.commit()
        assert (tmp_path / 'static' / 'uploads' / 'library' / material.filename).read_bytes() == seed.MATERIAL_CONTENT
        assert User.query.filter_by(role='teacher').one().check_password(sandbox_env['passwords']['teacher'])
        assert seed.seed(db.session, 'abcdef123456', sandbox_env, apply=True) == 'existing'
        assert db.session.get(StudentSkill, skills[0].student_skill_id).mastery_percent == 77
        TemplateTask.query.filter_by(template_id=template.template_id).delete()
        db.session.delete(template)
        db.session.commit()
        assert seed.seed(db.session, 'abcdef123456', sandbox_env, apply=False) == 'planned'
        assert TaskTemplate.query.count() == 0
        assert seed.seed(db.session, 'abcdef123456', sandbox_env, apply=True) == 'updated'
        db.session.commit()
        assert TaskTemplate.query.count() == 1
        assert TemplateTask.query.count() == 1
        assert seed.seed(db.session, 'abcdef123456', sandbox_env, apply=True) == 'existing'
        db.session.commit()
        with pytest.raises(ValueError, match='already linked'):
            seed.seed(db.session, 'abcdef123457', sandbox_env, apply=True)
        db.session.rollback()
        assert User.query.count() == 6
        with pytest.raises(ValueError, match='identity differs'):
            seed.seed(db.session, 'abcdef123456', {**sandbox_env, 'chat_ids': {**sandbox_env['chat_ids'],
                      'admin': 10006}}, apply=True)
        db.session.rollback()
        assert User.query.count() == 6
        with pytest.raises(ValueError, match='identity differs'):
            seed.seed(db.session, 'abcdef123456', {**sandbox_env, 'passwords': {**sandbox_env['passwords'],
                      'admin': 'different-synthetic-password'}}, apply=True)
        db.session.rollback()


def test_sandbox_excludes_real_and_other_qa_records_even_when_cross_linked(app, sandbox_env, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from app.models import (Assignment, AuditLog, FamilyTie, Lesson, PlatformBugReport, Student, Tasks,
                            TaskTemplate, TemplateTask, User, UserProfile, db)
    from app.assignments import telegram_builder
    from app.telegram import application, entity_details, operations, sandbox_scope, workspace
    from app.telegram import mini_app
    from app.telegram.assignment_access import authorized_assignment
    from app.telegram.family_access import parent_students
    from scripts.ops.sandbox_telegram_poller import synthetic_identity

    with app.app_context():
        if db.engine.dialect.name != 'postgresql':
            pytest.skip('Requires disposable PostgreSQL')
        monkeypatch.setattr(seed, '_database_identity', lambda session: ('boostudy_sandbox', 'boostudy_sandbox_runtime'))
        seed.seed(db.session, 'abcdef123456', sandbox_env, apply=True)
        db.session.commit()
        qa = {role: User.query.filter_by(username=f'oristera-telegram-qa-abcdef123456-{role}').one()
              for role in seed.ROLES}
        other_teacher = User(username='unrelated-qa-teacher', role='teacher', is_active=True, is_qa_pool=True)
        other_student = User(username='unrelated-qa-student', role='student', is_active=True, is_qa_pool=True)
        db.session.add_all([other_teacher, other_student])
        db.session.flush()
        db.session.add(UserProfile(user_id=other_student.id, telegram_chat_id=10006))
        student = Student(user_id=other_student.id, mentor_id=qa['teacher'].id, name='Outside QA', is_active=True)
        db.session.add(student)
        db.session.flush()
        db.session.add(FamilyTie(parent_id=qa['parent'].id, student_id=other_student.id,
                                 is_confirmed=True, access_level='full'))
        now = datetime.now(timezone.utc)
        outside_lesson = Lesson(student_id=student.student_id, teacher_id=qa['teacher'].id,
                                topic='Outside', lesson_date=now + timedelta(hours=1), duration=60, status='planned')
        outside_assignment = Assignment(title='Outside', assignment_type='homework', created_by_id=other_teacher.id,
                                        deadline=now + timedelta(days=1))
        outside_task = Tasks(task_number=1, content_html='Outside', created_by_id=other_teacher.id)
        outside_report = PlatformBugReport(user_id=other_student.id, description='Outside', status='new')
        outside_audit = AuditLog(user_id=other_teacher.id, action='support_ticket_updated', status='success')
        db.session.add_all([outside_lesson, outside_assignment, outside_task, outside_report, outside_audit])
        db.session.commit()

        shared_task = Tasks(task_number=1, content_html='Global private bank content', is_active=True)
        shared_template = TaskTemplate(name='Global template', template_type='homework', is_active=True)
        mixed_template = TaskTemplate(name='Mixed QA template', template_type='homework',
                                      created_by=qa['teacher'].id, is_active=True)
        db.session.add_all([shared_task, shared_template, mixed_template])
        db.session.flush()
        db.session.add(TemplateTask(template_id=mixed_template.template_id, task_id=outside_task.task_id))
        db.session.commit()
        teacher = qa['teacher']
        bank = telegram_builder.selection(teacher, 'teacher', {'mode': 'bank'})['items']
        assert {item['id'] for item in bank} == {
            task.task_id for task in Tasks.query.filter_by(created_by_id=teacher.id).all()}
        templates = telegram_builder.selection(teacher, 'teacher', {'mode': 'templates'})['items']
        assert shared_template.template_id not in {item['id'] for item in templates}
        with pytest.raises(workspace.WorkspaceError) as error:
            telegram_builder.selection(teacher, 'teacher', {'mode': 'template', 'template_id': shared_template.template_id})
        assert error.value.status == 404
        with pytest.raises(workspace.WorkspaceError) as error:
            telegram_builder.selection(teacher, 'teacher', {'mode': 'template', 'template_id': mixed_template.template_id})
        assert error.value.status == 409
        for task in (outside_task, shared_task):
            with pytest.raises(workspace.WorkspaceError) as error:
                telegram_builder.create(teacher, 'teacher', {
                    'title': 'QA', 'date': (now + timedelta(days=1)).date().isoformat(), 'time': '12:00',
                    'student_ids': [Student.query.filter_by(user_id=qa['student'].id).one().student_id],
                    'tasks': [{'id': task.task_id, 'max_score': 1}]})
            assert error.value.status == 404

        admin = qa['admin']
        assert {item['title'] for item in workspace.workspace_read(admin, 'admin', 'users', {})['items']} == {
            u.username for u in User.query.filter(User.id.in_(sandbox_scope.users())).all()}
        assert len(workspace.workspace_read(admin, 'admin', 'users', {})['items']) == 6
        assert outside_lesson not in sandbox_scope.scoped(Lesson.query, Lesson).all()
        assert student.student_id not in parent_students(qa['parent'])
        assert student.student_id not in application._student_ids_for_context(qa['teacher'], 'teacher')
        assert authorized_assignment(admin, outside_assignment.assignment_id, context='admin') is None
        for operation, identity in ((operations.support_detail, outside_report.id),
                                    (operations.moderation_detail, outside_task.task_id)):
            with pytest.raises(workspace.WorkspaceError) as error:
                operation(admin, 'admin', identity)
            assert error.value.status == 404
        for operation, data in ((operations.update_support, {'id': outside_report.id, 'status': 'in_progress',
                                  'expected_status': 'new', 'reason': 'Synthetic check'}),
                                (operations.update_moderation, {'id': outside_task.task_id, 'status': 'ok',
                                  'expected_status': 'new'})):
            with pytest.raises(workspace.WorkspaceError) as error:
                operation(admin, 'admin', data)
            assert error.value.status == 404
        with pytest.raises(workspace.WorkspaceError) as error:
            entity_details.activity_detail(admin, outside_audit.id)
        assert error.value.status == 404
        assert outside_report.status == 'new'
        assert workspace.product_metrics(admin)['active_students'] == 2
        monkeypatch.setenv('TELEGRAM_MINI_APP_ENABLED', '1')
        monkeypatch.setattr(mini_app, 'validate_init_data', lambda data, token: {'user': {'id': int(data)}})
        monkeypatch.setattr(mini_app, '_get_bot_token', lambda: 'synthetic')
        with app.test_request_context():
            assert mini_app.resolve_user_from_init_data({'init_data': '10001'}, exchange=True)[1] is not None
            assert mini_app.resolve_user_from_init_data({'init_data': '10006'}, exchange=True)[2] == 'not_linked'
        assert synthetic_identity(10001)
        assert not synthetic_identity(10006)
        monkeypatch.setenv('ENVIRONMENT', 'production')
        assert sandbox_scope.scoped(User.query, User).count() == 8
