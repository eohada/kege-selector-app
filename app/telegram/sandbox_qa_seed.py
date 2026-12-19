"""Provision isolated synthetic Telegram journeys in the Sandbox only."""
import argparse
import json
import logging
import os
import re
import stat
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import or_, text


ROLES = ('teacher', 'student', 'parent', 'admin', 'creator')
PROFILES = (*ROLES, 'child2')
MATERIAL_CONTENT = 'QA: сортировка\nПример учебного материала для проверки доступа.\n'.encode()


def _material_file(session, run_id, *, create=False):
    from flask import current_app

    name = f'oristera-telegram-qa-{run_id}-material.txt'
    directory = Path(current_app.root_path) / 'static' / 'uploads' / 'library'
    path = directory / name
    if create:
        directory.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o640)
        except FileExistsError:
            pass
        else:
            try:
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(MATERIAL_CONTENT)
                    stream.flush()
                    os.fsync(stream.fileno())
            except BaseException:
                path.unlink()
                raise
            session.info.setdefault('telegram_qa_created_files', []).append(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode) or stream.read(len(MATERIAL_CONTENT) + 1) != MATERIAL_CONTENT:
            raise ValueError('Existing QA material file differs')
    return name


def _environment_guard(env):
    db = urlsplit(env.get('DATABASE_URL', ''))
    if (env.get('ENVIRONMENT') != 'sandbox' or env.get('TELEGRAM_DELIVERY_DISABLED') != '1'
            or env.get('TELEGRAM_ECOSYSTEM_V1_ENABLED') != '1'
            or db.scheme not in {'postgresql', 'postgresql+psycopg2'} or db.hostname != 'sandbox-db'
            or db.port not in {None, 5432} or db.path != '/boostudy_sandbox'
            or db.username != 'boostudy_sandbox_runtime' or db.query or db.fragment):
        raise ValueError('Sandbox isolation required')


def _database_identity(session):
    return tuple(session.execute(text('SELECT current_database(), current_user')).one())


def _qa_template(session, teacher_id, run_id, *, create=False):
    from app.models import Tasks, TaskTemplate, TemplateTask

    task = session.query(Tasks).filter_by(source_key='oristera-telegram-qa:' + run_id).one_or_none()
    if not task or task.created_by_id != teacher_id or not task.is_active:
        raise ValueError('Existing QA task differs')
    name = 'QA: подборка ' + run_id
    template = session.query(TaskTemplate).filter_by(name=name, created_by=teacher_id).one_or_none()
    if template:
        if (not template.is_active or template.is_draft or template.template_type != 'homework'
                or [row.task_id for row in template.template_tasks] != [task.task_id]):
            raise ValueError('Existing QA template differs')
        return 'existing'
    if not create:
        return 'missing'
    template = TaskTemplate(name=name, created_by=teacher_id, template_type='homework', is_active=True)
    session.add(template)
    session.flush()
    session.add(TemplateTask(template_id=template.template_id, task_id=task.task_id, order=0))
    session.flush()
    return 'created'


def _learning_fixture(session, student, teacher_id, run_id, *, create=False):
    """Add missing synthetic learning evidence without resetting existing QA work."""
    from app.models import ExamSkill, Lesson, LessonOutcome, StudentSkill

    missing = False
    for suffix, title, percent, state in (('sorting', 'QA: сортировка', 90, 'mastered'),
                                           ('search', 'QA: поиск', 40, 'learning')):
        code = f'oristera-telegram-qa:{run_id}:{suffix}'
        skill = session.query(ExamSkill).filter_by(topic_code=code).one_or_none()
        if skill and (skill.title != title or skill.topic != 'QA: алгоритмы'):
            raise ValueError('Existing QA skill differs')
        if not skill:
            missing = True
            if not create:
                continue
            skill = ExamSkill(title=title, topic='QA: алгоритмы', topic_code=code, is_active=False)
            session.add(skill)
            session.flush()
        row = session.query(StudentSkill).filter_by(student_id=student.student_id, skill_id=skill.skill_id).one_or_none()
        if not row:
            missing = True
            if create:
                session.add(StudentSkill(student_id=student.student_id, skill_id=skill.skill_id,
                    mastery_percent=percent, state=state, last_checked_at=datetime.now(timezone.utc)))
    lesson = session.query(Lesson).filter_by(student_id=student.student_id, teacher_id=teacher_id,
        topic='QA: итоги ' + run_id).one_or_none()
    if not lesson:
        missing = True
        if create:
            lesson = Lesson(student_id=student.student_id, teacher_id=teacher_id, topic='QA: итоги ' + run_id,
                subject='QA', lesson_date=datetime.now(timezone.utc) - timedelta(days=1), duration=60, status='completed')
            session.add(lesson)
            session.flush()
    if lesson:
        outcome = session.query(LessonOutcome).filter_by(lesson_id=lesson.lesson_id).one_or_none()
        if not outcome:
            missing = True
            if create:
                session.add(LessonOutcome(lesson_id=lesson.lesson_id, covered=['QA: сортировка']))
    return missing


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate identity key')
        result[key] = value
    return result


def validate_request(run_id, chat_ids):
    if not re.fullmatch(r'[0-9a-f]{12,32}', run_id) or not isinstance(chat_ids, dict) or set(chat_ids) != set(ROLES):
        raise ValueError('Invalid QA request')
    ids = list(chat_ids.values())
    if any(type(value) is not int or not 0 < value < 2**63 for value in ids) or len(set(ids)) != len(ids):
        raise ValueError('Distinct test Telegram IDs required')


def validate_credentials(run_id, request):
    if not isinstance(request, dict) or set(request) != {'chat_ids', 'passwords'}:
        raise ValueError('Invalid QA credentials')
    validate_request(run_id, request['chat_ids'])
    passwords = request['passwords']
    if (not isinstance(passwords, dict) or set(passwords) != set(PROFILES)
            or any(not isinstance(p, str) or not 20 <= len(p) <= 128
                   or any(ord(c) < 33 or ord(c) > 126 for c in p) for p in passwords.values())
            or len(set(passwords.values())) != len(PROFILES)):
        raise ValueError('Distinct strong QA passwords required')


def _validate_allowlist(chat_ids, env):
    raw = env.get('TELEGRAM_MINI_APP_ALLOWLIST_CHAT_IDS', '').split(',')
    if (env.get('TELEGRAM_MINI_APP_PILOT_ONLY') != '1' or not raw
            or len(raw) != len(set(raw)) or any(not re.fullmatch(r'[1-9][0-9]{0,18}', item)
            or int(item) >= 2**63 for item in raw) or not set(chat_ids.values()) <= set(map(int, raw))):
        raise ValueError('Explicit test Telegram allowlist required')


def seed(session, run_id, request, *, apply=False):
    """The caller commits or rolls back the whole transaction."""
    from app.models import (Assignment, AssignmentTask, FamilyTie, Lesson, LibraryMaterial, PlatformBugReport, Student,
                            Submission, Tasks, TeacherStudent, TeacherWeeklyAvailability, User, UserProfile)
    from app.telegram.linking import link_telegram_identity

    _environment_guard(os.environ)
    validate_credentials(run_id, request)
    chat_ids, passwords = request['chat_ids'], request['passwords']
    _validate_allowlist(chat_ids, os.environ)
    if _database_identity(session) != ('boostudy_sandbox', 'boostudy_sandbox_runtime'):
        raise ValueError('Unexpected Sandbox database')
    if not session.execute(text('SELECT pg_try_advisory_xact_lock(72901518201003)')).scalar_one():
        raise ValueError('Another QA provisioning operation is active')
    names = {role: f'oristera-telegram-qa-{run_id}-{role}' for role in PROFILES}
    existing = {user.username: user for user in session.query(User).filter(User.username.in_(names.values())).all()}
    if existing:
        if len(existing) != len(names):
            raise ValueError('Partial QA run requires inspection')
        for role, name in names.items():
            user = existing[name]
            profile = session.query(UserProfile).filter_by(user_id=user.id).one_or_none()
            expected_role = 'student' if role == 'child2' else role
            expected_chat = chat_ids.get(role)
            if (not user.is_qa_pool or not user.is_active or user.role != expected_role or not profile
                    or not user.check_password(passwords[role])
                    or profile.telegram_chat_id != expected_chat or user.telegram_id != expected_chat
                    or user.telegram_chat_id != expected_chat or user.tg_id != expected_chat):
                raise ValueError('Existing QA identity differs')
        filename = _material_file(session, run_id)
        material = session.query(LibraryMaterial).filter_by(filename=filename).one_or_none()
        if not material or material.teacher_id != existing[names['teacher']].id or not material.is_visible_to_students:
            raise ValueError('Existing QA material differs')
        template = _qa_template(session, existing[names['teacher']].id, run_id, create=apply)
        from app.models import Student
        student = session.query(Student).filter_by(user_id=existing[names['student']].id).one_or_none()
        if not student or student.mentor_id != existing[names['teacher']].id:
            raise ValueError('Existing QA student differs')
        learning_missing = _learning_fixture(session, student, existing[names['teacher']].id, run_id, create=apply)
        if template == 'missing' or learning_missing:
            return 'updated' if apply else 'planned'
        return 'updated' if template == 'created' else 'existing'

    ids = list(chat_ids.values())
    if (session.query(User.id).filter(or_(User.telegram_id.in_(ids), User.telegram_chat_id.in_(ids),
                                          User.tg_id.in_(ids))).first()
            or session.query(UserProfile.user_id).filter(UserProfile.telegram_chat_id.in_(ids)).first()):
        raise ValueError('A test Telegram identity is already linked')
    if not apply:
        return 'planned'

    now = datetime.now(timezone.utc)
    users = {}
    for role, name in names.items():
        user = User(username=name, role='student' if role == 'child2' else role, is_active=True,
                    is_qa_pool=True, timezone_mode='manual', timezone_iana='Europe/Moscow')
        user.set_password(passwords[role])
        session.add(user)
        session.flush()
        profile = UserProfile(user_id=user.id, first_name='QA ' + role)
        session.add(profile)
        session.flush()
        if role in chat_ids:
            link_telegram_identity(session, user=user, profile=profile, chat_id=chat_ids[role])
        users[role] = user
    teacher = users['teacher']
    filename = _material_file(session, run_id, create=True)
    session.add(LibraryMaterial(title='QA: сортировка', description='Синтетический учебный материал',
        filename=filename, original_filename='qa-sorting.txt', file_path='uploads/library/' + filename,
        file_size=len(MATERIAL_CONTENT), file_extension='txt', category='materials',
        teacher_id=teacher.id, is_visible_to_students=True))
    students = []
    for role in ('student', 'child2'):
        student = Student(user_id=users[role].id, mentor_id=teacher.id, name='QA ' + role, is_active=True)
        session.add(student)
        session.add(TeacherStudent(teacher_id=teacher.id, student_id=users[role].id, status='active'))
        students.append(student)
    session.flush()
    _learning_fixture(session, students[0], teacher.id, run_id, create=True)
    session.add_all([FamilyTie(parent_id=users['parent'].id, student_id=users['student'].id,
                               is_confirmed=True, access_level='full'),
                     FamilyTie(parent_id=users['parent'].id, student_id=users['child2'].id,
                               is_confirmed=True, access_level='schedule_only')])
    for weekday in range(7):
        session.add(TeacherWeeklyAvailability(teacher_id=teacher.id, weekday=weekday,
                                              start_time='08:00', end_time='22:00'))
    for index, student in enumerate(students, 1):
        session.add(Lesson(student_id=student.student_id, teacher_id=teacher.id, topic='QA: занятие ' + str(index),
                           subject='QA', lesson_date=now + timedelta(hours=index), duration=60, status='planned'))
    task = Tasks(task_number=1, content_html='Объясните алгоритм сортировки.', answer_spec={'type': 'long_answer'},
                 created_by_id=teacher.id, source_key='oristera-telegram-qa:' + run_id, is_active=True)
    session.add(task)
    session.flush()
    _qa_template(session, teacher.id, run_id, create=True)
    assignment = Assignment(title='QA: сортировка', assignment_type='homework', created_by_id=teacher.id,
                            deadline=now + timedelta(days=2), hide_before_start=True)
    session.add(assignment)
    session.flush()
    session.add(AssignmentTask(assignment_id=assignment.assignment_id, task_id=task.task_id,
                               max_score=5, requires_manual_grading=True))
    session.add(Submission(assignment_id=assignment.assignment_id, student_id=students[0].student_id, status='ASSIGNED'))
    session.add(PlatformBugReport(user_id=users['student'].id, description='QA: проверка обращения', status='new'))
    session.flush()
    return 'created'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    try:
        _environment_guard(os.environ)
        raw = sys.stdin.buffer.read(4097)
        if len(raw) > 4096:
            raise ValueError('Request too large')
        request = json.loads(raw, object_pairs_hook=_unique_pairs)
        validate_credentials(args.run_id, request)
        os.environ['PYTHON_DOTENV_DISABLED'] = '1'
        os.environ['BOOSTUDY_SKIP_DATABASE_BOOTSTRAP'] = '1'
        os.environ['DISABLE_BACKGROUND_WORKERS'] = '1'
        os.environ['BOOSTUDY_BACKGROUND_WORKERS_ENABLED'] = '0'
        logging.disable(logging.CRITICAL)
        from app import create_app, db
        app = create_app()
        with app.app_context():
            try:
                result = seed(db.session, args.run_id, request, apply=args.apply)
                db.session.commit() if args.apply else db.session.rollback()
            except BaseException:
                db.session.rollback()
                for path in db.session.info.pop('telegram_qa_created_files', []):
                    path.unlink(missing_ok=True)
                raise
            db.session.info.pop('telegram_qa_created_files', None)
        print(json.dumps({'status': 'PASS', 'result': result, 'profiles': len(PROFILES)}))
        return 0
    except Exception:
        print('Sandbox QA provisioning: FAIL', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
