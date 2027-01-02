"""Comprehensive tests for v3.51.0: Universal Search (Ctrl+K) & BooLinks / Backlinks."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

import pytest


@pytest.fixture
def client_and_app(monkeypatch):
    monkeypatch.setenv('DATABASE_URL', 'sqlite:///:memory:')
    monkeypatch.setenv('BOOSTUDY_SKIP_DATABASE_BOOTSTRAP', '1')
    monkeypatch.setenv('BOOSTUDY_BACKGROUND_WORKERS_ENABLED', '0')
    monkeypatch.setenv('WTF_CSRF_ENABLED', 'False')

    flags_path = os.path.join(os.path.dirname(__file__), '..', 'config', 'prod_feature_flags.json')
    if os.path.isfile(flags_path):
        with open(flags_path, 'r', encoding='utf-8') as f:
            raw = json.load(f)
        flags = raw.get('flags', raw) if isinstance(raw, dict) else {}
        for k, v in flags.items():
            if k not in ('DATABASE_URL', 'BOOSTUDY_SKIP_DATABASE_BOOTSTRAP'):
                monkeypatch.setenv(k, str(v))

    from app import create_app
    from app.models import db

    app = create_app()
    app.config['TESTING'] = True
    app.config['WTF_CSRF_ENABLED'] = False

    with app.app_context():
        db.create_all()
        yield app.test_client(), app
        db.session.remove()
        db.drop_all()


def _mk_user(username: str, role: str, *, is_active: bool = True, full_name: str | None = None):
    from app.models import User, UserProfile, UserRole, db
    u = User(username=username, email=f'{username}@test.local', role=role, is_active=is_active)
    u.set_password('Secret123!')
    db.session.add(u)
    db.session.flush()
    db.session.add(UserRole(user_id=u.id, role=role))
    parts = (full_name or username).split(' ', 1)
    db.session.add(UserProfile(
        user_id=u.id,
        first_name=parts[0],
        last_name=parts[1] if len(parts) > 1 else '',
        timezone='Europe/Moscow',
    ))
    db.session.flush()
    return u


def _mk_student(user, tutor, *, name: str, category: str = 'ЕГЭ Информатика', is_active: bool = True):
    from app.models import Enrollment, Student, TeacherStudent, db
    st = Student(user_id=user.id, mentor_id=tutor.id, name=name, category=category, is_active=is_active)
    db.session.add(st)
    db.session.flush()
    db.session.add(TeacherStudent(teacher_id=tutor.id, student_id=user.id, status='active'))
    db.session.add(Enrollment(student_id=user.id, tutor_id=tutor.id, subject='Информатика', status='active'))
    db.session.flush()
    return st


def _login(client, user):
    with client.session_transaction() as sess:
        sess['_user_id'] = user.get_id()
        sess['_fresh'] = True


def _seed_domain():
    from app.family_comments import FamilyLearningComment
    from app.models import (
        Assignment,
        AssignmentTask,
        CallRequest,
        Course,
        FamilyTie,
        Lesson,
        LibraryMaterial,
        SchoolGroup,
        StudentDiagnosticCheckpoint,
        Submission,
        Tasks,
        TeacherStudentNoteItem,
        TheoryBlock,
        db,
    )

    admin = _mk_user('adm', 'admin', full_name='Главный Админ')
    tutor_a = _mk_user('tutor_a', 'tutor', full_name='Анна Репетитор')
    tutor_b = _mk_user('tutor_b', 'tutor', full_name='Борис Репетитор')
    parent_a = _mk_user('parent_a', 'parent', full_name='Мама Вики')

    u_vika = _mk_user('vika', 'student', full_name='Вика Кухальская')
    u_banned = _mk_user('banned_st', 'student', is_active=False, full_name='Заблокированный Ученик')
    u_bob_st = _mk_user('bob_st', 'student', full_name='Пётр Чужой')

    st_vika = _mk_student(u_vika, tutor_a, name='Вика Кухальская', category='ЕГЭ Информатика')
    st_banned = _mk_student(u_banned, tutor_a, name='Заблокированный Ученик', category='ЕГЭ Информатика', is_active=True)
    st_bob = _mk_student(u_bob_st, tutor_b, name='Пётр Чужой', category='ЕГЭ Информатика')

    db.session.add(FamilyTie(parent_id=parent_a.id, student_id=u_vika.id, is_confirmed=True))

    course = Course(title='ЕГЭ Информатика 2027', slug='ege-inf-2027', is_active=True)
    db.session.add(course)
    db.session.flush()

    theory_pub = TheoryBlock(
        course_id=course.id,
        task_number=13,
        title='Теория · Графы и пути',
        description='Поиск количества маршрутов',
        content='<!--status:published-->Графы и динамическое программирование по вершинам.',
        position=1,
        author_id=tutor_a.id,
    )
    theory_draft = TheoryBlock(
        course_id=course.id,
        task_number=27,
        title='Черновик · Секретные кластеры',
        content='<!--status:draft-->Только для преподавателей.',
        position=2,
        author_id=tutor_a.id,
    )
    db.session.add_all([theory_pub, theory_draft])

    t_public = Tasks(
        course_id=course.id,
        task_number=7,
        content_html='<p>Найдите объём звукового файла в Мбайт. Векторы и кодирование.</p>',
        answer='42',
        bank_origin='scraped',
        is_active=True,
    )
    t_manual_a = Tasks(
        course_id=course.id,
        task_number=11,
        site_task_id='manual:tutor-a-secret',
        content_html='<p>Авторская задача Анны секретная</p>',
        answer='99',
        bank_origin='manual',
        created_by_id=tutor_a.id,
        is_active=True,
    )
    t_manual_b = Tasks(
        course_id=course.id,
        task_number=12,
        site_task_id='manual:tutor-b-secret',
        content_html='<p>Авторская задача Бориса чужая</p>',
        answer='77',
        bank_origin='manual',
        created_by_id=tutor_b.id,
        is_active=True,
    )
    db.session.add_all([t_public, t_manual_a, t_manual_b])
    db.session.flush()

    lesson_a = Lesson(
        student_id=st_vika.student_id,
        teacher_id=tutor_a.id,
        topic='Векторы и комбинаторика',
        lesson_date=datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc),
        status='completed',
        notes='Разобрали базовые задачи.',
        homework='Решить №7',
    )
    lesson_b = Lesson(
        student_id=st_bob.student_id,
        teacher_id=tutor_b.id,
        topic='Секретный урок Бориса',
        lesson_date=datetime(2026, 12, 28, 16, 0, tzinfo=timezone.utc),
        status='planned',
    )
    db.session.add_all([lesson_a, lesson_b])
    db.session.flush()

    assign_a = Assignment(
        title='ДЗ Геометрия и кодирование',
        description='Обязательная домашка',
        assignment_type='homework',
        created_by_id=tutor_a.id,
        lesson_id=lesson_a.lesson_id,
    )
    assign_b = Assignment(
        title='Чужое ДЗ Бориса',
        description='Закрыто для Анны',
        assignment_type='homework',
        created_by_id=tutor_b.id,
        lesson_id=lesson_b.lesson_id,
    )
    db.session.add_all([assign_a, assign_b])
    db.session.flush()

    at_1 = AssignmentTask(assignment_id=assign_a.assignment_id, task_id=t_public.task_id, order_index=0)
    at_2 = AssignmentTask(assignment_id=assign_a.assignment_id, task_id=t_manual_a.task_id, order_index=1)
    db.session.add_all([at_1, at_2])
    db.session.flush()

    sub_a = Submission(
        assignment_id=assign_a.assignment_id,
        student_id=st_vika.student_id,
        status='ASSIGNED',
    )
    db.session.add(sub_a)

    cp_a = StudentDiagnosticCheckpoint(
        student_id=st_vika.student_id,
        created_by_user_id=tutor_a.id,
        course_id=course.id,
        title='Срез декабрьский',
        grade_text='78/100',
        teacher_comment='Хороший прогресс по №7',
    )
    db.session.add(cp_a)

    mat_public = LibraryMaterial(
        title='Памятка по Python открытая',
        filename='pub_python.pdf',
        original_filename='python.pdf',
        file_path='uploads/library/pub_python.pdf',
        file_extension='pdf',
        category='materials',
        is_visible_to_students=True,
        teacher_id=tutor_a.id,
    )
    mat_hidden = LibraryMaterial(
        title='Закрытые ответы учителя',
        filename='secret_ans.pdf',
        original_filename='secret_ans.pdf',
        file_path='uploads/library/secret_ans.pdf',
        file_extension='pdf',
        category='materials',
        is_visible_to_students=False,
        teacher_id=tutor_a.id,
    )
    mat_b = LibraryMaterial(
        title='Материал Бориса',
        filename='boris.pdf',
        original_filename='boris.pdf',
        file_path='uploads/library/boris.pdf',
        file_extension='pdf',
        category='materials',
        is_visible_to_students=False,
        teacher_id=tutor_b.id,
    )
    db.session.add_all([mat_public, mat_hidden, mat_b])

    grp_a = SchoolGroup(title='Группа ЕГЭ Альфа', owner_user_id=tutor_a.id, subject='Информатика')
    db.session.add(grp_a)

    note_a = TeacherStudentNoteItem(
        teacher_id=tutor_a.id,
        student_id=st_vika.student_id,
        body='Личный инсайт Анны про тайминг экзамена',
    )
    note_b = TeacherStudentNoteItem(
        teacher_id=tutor_b.id,
        student_id=st_bob.student_id,
        body='Личный инсайт Бориса чужой',
    )
    db.session.add_all([note_a, note_b])

    fc_a = FamilyLearningComment(
        student_id=st_vika.student_id,
        author_id=tutor_a.id,
        request_key='test-fc-1',
        body='Отличный рывок на этой неделе!',
    )
    db.session.add(fc_a)

    req_a = CallRequest(
        student_id=st_vika.student_id,
        created_by_user_id=parent_a.id,
        message='Созвон по пробнику в пятницу',
        status='new',
    )
    req_b = CallRequest(
        student_id=st_bob.student_id,
        created_by_user_id=u_bob_st.id,
        message='Чужая заявка Бориса',
        status='new',
    )
    db.session.add_all([req_a, req_b])
    db.session.commit()

    return {
        'admin': admin,
        'tutor_a': tutor_a,
        'tutor_b': tutor_b,
        'parent_a': parent_a,
        'u_vika': u_vika,
        'st_vika': st_vika,
        'st_banned': st_banned,
        'st_bob': st_bob,
        'course': course,
        'theory_pub': theory_pub,
        'theory_draft': theory_draft,
        't_public': t_public,
        't_manual_a': t_manual_a,
        't_manual_b': t_manual_b,
        'lesson_a': lesson_a,
        'lesson_b': lesson_b,
        'assign_a': assign_a,
        'assign_b': assign_b,
        'at_1': at_1,
        'at_2': at_2,
        'sub_a': sub_a,
        'cp_a': cp_a,
        'mat_public': mat_public,
        'mat_hidden': mat_hidden,
        'mat_b': mat_b,
        'note_a': note_a,
        'note_b': note_b,
        'fc_a': fc_a,
        'req_a': req_a,
        'req_b': req_b,
        'grp_a': grp_a,
    }


def test_universal_search_multitoken_and_drilldown(client_and_app):
    client, _app = client_and_app
    d = _seed_domain()
    _login(client, d['tutor_a'])

    # Multi-token: student + date -> finds lesson
    r = client.get('/api/search/universal?q=вика 28.12')
    assert r.status_code == 200
    data = r.get_json()
    assert data['success'] is True
    lesson_ids = [x['id'] for x in data['items'] if x['type'] == 'lesson']
    assert str(d['lesson_a'].lesson_id) in lesson_ids

    # Student + exam number -> smart analytics_matrix deep-link
    r = client.get('/api/search/universal?q=кухальская №7')
    data = r.get_json()
    matrix_hits = [x for x in data['items'] if x['type'] == 'analytics_matrix']
    assert matrix_hits, 'Expected dynamic analytics_matrix hit for кухальская №7'
    assert 'open_matrix=' in matrix_hits[0]['url']
    assert ':7' in matrix_hits[0]['url']

    # Hash ID search for bank task
    r = client.get(f'/api/search/universal?q=%23{d["t_public"].task_id}')
    data = r.get_json()
    task_hits = [x for x in data['items'] if x['type'] == 'task']
    assert any(x['id'] == str(d['t_public'].task_id) for x in task_hits)
    assert f'/task-generator/bank/{d["t_public"].task_id}' == task_hits[0]['url']

    # Theory, checkpoint, library material, note, call_request, page
    assert any(x['type'] == 'theory' for x in client.get('/api/search/universal?q=теория графы').get_json()['items'])
    assert any(x['type'] == 'checkpoint' for x in client.get('/api/search/universal?q=декабрьский').get_json()['items'])
    assert any(x['type'] == 'library_material' for x in client.get('/api/search/universal?q=памятка python').get_json()['items'])
    assert any(x['type'] == 'note_item' for x in client.get('/api/search/universal?q=инсайт анны').get_json()['items'])
    assert any(x['type'] == 'call_request' for x in client.get('/api/search/universal?q=созвон пробнику').get_json()['items'])
    assert any(x['type'] == 'page' and x['url'] == '/teacher/analytics' for x in client.get('/api/search/universal?q=аналитика').get_json()['items'])

    # Drill-down into assignment -> lists concrete assignment_task deep-links
    r = client.get(f'/api/search/universal?drill_type=assignment&drill_id={d["assign_a"].assignment_id}')
    dr = r.get_json()
    assert dr['success'] is True
    assert dr['breadcrumb']['type'] == 'assignment'
    at_hits = [x for x in dr['items'] if x['type'] == 'assignment_task']
    assert len(at_hits) == 2
    assert f'assignment_task_id={d["at_1"].assignment_task_id}' in at_hits[0]['url']
    assert '/task-workspace/?' in at_hits[0]['url']

    # Drill-down into student -> quick tabs + matrix numbers
    r = client.get(f'/api/search/universal?drill_type=student&drill_id={d["st_vika"].student_id}&q=7')
    ds = r.get_json()
    assert ds['success'] is True
    assert any(x['type'] == 'analytics_matrix' and x['badge'] == '№7' for x in ds['items'])

    # Backwards-compatible /api/global-search
    rg = client.get('/api/global-search?q=Вика')
    assert rg.status_code == 200
    gd = rg.get_json()
    assert gd['success'] is True
    assert any(x['id'] == d['st_vika'].student_id for x in gd['results']['students'])


def test_rbac_isolation_and_zero_banned_users(client_and_app):
    client, _app = client_and_app
    d = _seed_domain()

    # Tutor A: NEVER sees banned student or Tutor B's entities
    _login(client, d['tutor_a'])
    res_ban = client.get('/api/search/universal?q=Заблокированный').get_json()
    assert not any(x['type'] == 'student' and x['id'] == str(d['st_banned'].student_id) for x in res_ban['items'])
    assert client.get(f'/api/links/preview?type=student&id={d["st_banned"].student_id}').status_code == 403

    res_bob = client.get('/api/search/universal?q=Борис').get_json()
    for forbidden_type in ('student', 'lesson', 'assignment', 'task', 'note_item', 'call_request', 'library_material'):
        assert not any(x['type'] == forbidden_type for x in res_bob['items']), f'Leak in {forbidden_type}: {res_bob["items"]}'

    # Tutor A gets 403 preview on Tutor B's entities
    assert client.get(f'/api/links/preview?type=student&id={d["st_bob"].student_id}').status_code == 403
    assert client.get(f'/api/links/preview?type=lesson&id={d["lesson_b"].lesson_id}').status_code == 403
    assert client.get(f'/api/links/preview?type=assignment&id={d["assign_b"].assignment_id}').status_code == 403
    assert client.get(f'/api/links/preview?type=task&id={d["t_manual_b"].task_id}').status_code == 403
    assert client.get(f'/api/links/preview?type=note_item&id=item-{d["note_b"].id}').status_code == 403
    assert client.get(f'/api/links/preview?type=library_material&id={d["mat_b"].id}').status_code == 403

    # Admin pages NOT visible to tutor A
    adm_pages = [x for x in client.get('/api/search/universal?q=админ').get_json()['items'] if x['type'] == 'page']
    assert not any(x['url'].startswith('/admin') for x in adm_pages)

    # Admin sees admin pages
    _login(client, d['admin'])
    adm_pages_ok = [x for x in client.get('/api/search/universal?q=админ пользователи').get_json()['items'] if x['type'] == 'page']
    assert any(x['url'] == '/admin/users' for x in adm_pages_ok)

    # Student: sees public material & published theory, NEVER admin pages, private notes, hidden materials, draft theory, foreign student
    _login(client, d['u_vika'])
    st_all = client.get('/api/search/universal?q=админ').get_json()['items']
    assert not any(x['url'].startswith('/admin') for x in st_all)
    st_hidden = client.get('/api/search/universal?q=Закрытые ответы').get_json()['items']
    assert not any(x['type'] == 'library_material' for x in st_hidden)
    assert client.get(f'/api/links/preview?type=library_material&id={d["mat_hidden"].id}').status_code == 403
    assert client.get(f'/api/links/preview?type=library_material&id={d["mat_public"].id}').status_code == 200
    assert client.get(f'/api/links/preview?type=note_item&id=item-{d["note_a"].id}').status_code == 403
    assert client.get(f'/api/links/preview?type=theory&id={d["theory_draft"].id}').status_code == 403
    assert client.get(f'/api/links/preview?type=theory&id={d["theory_pub"].id}').status_code == 200
    assert client.get(f'/api/links/preview?type=student&id={d["st_bob"].student_id}').status_code == 403

    # Parent: sees own child & family comments, NEVER admin or private notes
    _login(client, d['parent_a'])
    assert client.get(f'/api/links/preview?type=note_item&id=item-{d["note_a"].id}').status_code == 403
    assert client.get(f'/api/links/preview?type=student&id={d["st_vika"].student_id}').status_code == 200
    assert client.get(f'/api/links/preview?type=student&id={d["st_bob"].student_id}').status_code == 403


def test_boolinks_lifecycle_backlinks_and_privacy(client_and_app):
    client, _app = client_and_app
    d = _seed_domain()
    from app.models import EntityLink

    _login(client, d['tutor_a'])
    lesson_tok = f'[[lesson:{d["lesson_a"].lesson_id}|Урок 28.12 · Векторы]]'
    matrix_tok = f'[[analytics_matrix:{d["st_vika"].student_id}:ec:{d["course"].id}:7|Вика · Аналитика №7]]'
    forged_tok = f'[[lesson:{d["lesson_b"].lesson_id}|Чужой урок]]'

    # 1. Create private teacher note containing valid + forged links
    r = client.post('/api/teacher/analytics/notes/private', json={
        'student_id': d['st_vika'].student_id,
        'body': f'Повторить после {lesson_tok} и {matrix_tok} (попытка: {forged_tok})',
    })
    assert r.status_code == 201
    note_key = r.get_json()['id']

    links = EntityLink.query.filter_by(source_type='note_item', source_id=note_key).all()
    assert len(links) == 2  # Forged link to Tutor B's lesson MUST be dropped!
    target_pairs = {(l.target_type, l.target_id) for l in links}
    assert ('lesson', str(d['lesson_a'].lesson_id)) in target_pairs
    assert ('analytics_matrix', f'{d["st_vika"].student_id}:ec:{d["course"].id}:7') in target_pairs

    # 2. Author sees backlinks on lesson and matrix
    bl = client.get(f'/api/links/backlinks?type=lesson&id={d["lesson_a"].lesson_id}').get_json()
    assert bl['success'] is True
    assert any(x['source_id'] == note_key for x in bl['backlinks'])

    bl_m = client.get(f'/api/links/backlinks?type=analytics_matrix&id={d["st_vika"].student_id}:ec:{d["course"].id}:7').get_json()
    assert any(x['source_id'] == note_key for x in bl_m['backlinks'])

    # 3. Tutor B and Student MUST NOT see private_teacher backlinks
    _login(client, d['tutor_b'])
    assert client.get(f'/api/links/backlinks?type=lesson&id={d["lesson_a"].lesson_id}').get_json()['backlinks'] == []
    _login(client, d['u_vika'])
    assert client.get(f'/api/links/backlinks?type=lesson&id={d["lesson_a"].lesson_id}').get_json()['backlinks'] == []

    # 4. Batch resolve masks unauthorized links
    res = client.post('/api/links/resolve', json={'text': f'{lesson_tok} {forged_tok}'}).get_json()
    assert res['links'][f'lesson:{d["lesson_a"].lesson_id}']['accessible'] is True
    assert res['links'][f'lesson:{d["lesson_b"].lesson_id}']['accessible'] is False
    assert res['links'][f'lesson:{d["lesson_b"].lesson_id}']['url'] is None

    # 5. Edit note (remove matrix link) -> entity_links updates cleanly
    _login(client, d['tutor_a'])
    r = client.patch(f'/api/teacher/analytics/notes/private/{note_key}', json={
        'body': f'Оставляем только {lesson_tok}',
    })
    assert r.status_code == 200
    links_after_edit = EntityLink.query.filter_by(source_type='note_item', source_id=note_key).all()
    assert len(links_after_edit) == 1
    assert links_after_edit[0].target_type == 'lesson'

    # 6. Delete note -> entity_links completely cleared
    r = client.delete(f'/api/teacher/analytics/notes/private/{note_key}')
    assert r.status_code == 200
    assert EntityLink.query.filter_by(source_type='note_item', source_id=note_key).count() == 0


def test_lesson_outcome_and_family_comment_boolinks(client_and_app):
    client, _app = client_and_app
    d = _seed_domain()
    from app.models import EntityLink

    _login(client, d['tutor_a'])
    th_tok = f'[[theory:{d["theory_pub"].id}|Теория · Графы]]'
    mat_tok = f'[[library_material:{d["mat_hidden"].id}|Закрытые ответы]]'

    # Family comment with theory link -> family_shared backlink
    r = client.post('/api/teacher/analytics/notes/family', json={
        'student_id': d['st_vika'].student_id,
        'body': f'Повторите {th_tok}',
    })
    assert r.status_code == 201
    fc_id = r.get_json()['id']
    row = EntityLink.query.filter_by(source_type='family_comment', source_id=str(fc_id)).first()
    assert row is not None and row.visibility == 'family_shared'

    # Lesson outcome: public links -> family_shared, private note links -> private_teacher
    r = client.post(f'/api/teacher/analytics/lessons/{d["lesson_a"].lesson_id}/outcome', json={
        'completed': f'Изучили {th_tok}',
        'private_note': f'Свериться с {mat_tok}',
    })
    assert r.status_code == 200
    pub_links = EntityLink.query.filter_by(source_type='lesson', source_id=str(d['lesson_a'].lesson_id)).all()
    priv_links = EntityLink.query.filter_by(source_type='lesson_private', source_id=str(d['lesson_a'].lesson_id)).all()
    assert len(pub_links) == 1 and pub_links[0].visibility == 'family_shared'
    assert len(priv_links) == 1 and priv_links[0].visibility == 'private_teacher'

    # Student sees backlink for public lesson/family comment on theory, NOT private lesson note
    _login(client, d['u_vika'])
    bl = client.get(f'/api/links/backlinks?type=theory&id={d["theory_pub"].id}').get_json()
    assert bl['success'] is True
    assert all(x['visibility'] == 'family_shared' for x in bl['backlinks'])


def test_empty_query_category_browse_and_insert_link_context_v3_51_1(client_and_app):
    client, _app = client_and_app
    d = _seed_domain()
    _login(client, d['tutor_a'])

    # 1. Empty query + category=lessons returns REAL lessons (NO pages!)
    rl = client.get('/api/search/universal?q=&category=lessons').get_json()
    assert rl['success'] is True
    assert rl['items'], 'Expected real lessons for empty query'
    assert all(x['type'] == 'lesson' for x in rl['items'])
    assert not any(x['type'] == 'page' for x in rl['items'])
    assert any(x['id'] == str(d['lesson_a'].lesson_id) for x in rl['items'])
    assert not any(x['id'] == str(d['lesson_b'].lesson_id) for x in rl['items'])

    # 2. Empty query + category=analytics + context_student_id returns real checkpoints / matrix numbers (NO pages!)
    ra = client.get(f'/api/search/universal?q=&category=analytics&context_student_id={d["st_vika"].student_id}').get_json()
    assert ra['success'] is True
    assert ra['items']
    assert not any(x['type'] == 'page' for x in ra['items'])
    assert any(x['type'] in ('analytics_matrix', 'checkpoint', 'analytics_tab') for x in ra['items'])
    assert all(str(d['st_vika'].student_id) in x['id'] or x['type'] == 'checkpoint' for x in ra['items'])

    # 3. Empty query + category=assignments returns real drillable assignments
    rw = client.get('/api/search/universal?q=&category=assignments').get_json()
    assert rw['success'] is True
    assert any(x['type'] == 'assignment' and x['id'] == str(d['assign_a'].assignment_id) and x['drillable'] for x in rw['items'])
    assert not any(x['id'] == str(d['assign_b'].assignment_id) for x in rw['items'])
    assert not any(x['type'] == 'page' for x in rw['items'])

    # 4. Empty query + category=all + mode=insert_link + context_student_id returns real entities, ZERO generic pages!
    ri = client.get(f'/api/search/universal?q=&category=all&mode=insert_link&context_student_id={d["st_vika"].student_id}').get_json()
    assert ri['success'] is True
    assert ri['items']
    assert not any(x['type'] == 'page' for x in ri['items']), f'Unexpected pages in insert_link: {ri["items"]}'
    assert ri['context_student_id'] == d['st_vika'].student_id
    types = {x['type'] for x in ri['items']}
    assert 'lesson' in types
    assert ('assignment' in types) or ('analytics_matrix' in types) or ('checkpoint' in types)

    # 5. RBAC: Tutor A passing Tutor B's student as context_student_id gets IGNORED (zero leaks!)
    rf = client.get(f'/api/search/universal?q=&category=all&mode=insert_link&context_student_id={d["st_bob"].student_id}').get_json()
    assert rf['success'] is True
    assert rf['context_student_id'] is None
    assert not any(x['type'] == 'lesson' and x['id'] == str(d['lesson_b'].lesson_id) for x in rf['items'])
    assert not any(x['type'] == 'student' and x['id'] == str(d['st_bob'].student_id) for x in rf['items'])

    # 6. Page browse_category hint present when searching "Расписание" in insert_link mode
    rp = client.get('/api/search/universal?q=Расписание&mode=insert_link').get_json()
    sched = [x for x in rp['items'] if x['type'] == 'page' and x['id'] == 'schedule']
    assert sched and sched[0].get('browse_category') == 'lessons'


def test_v3_51_2_qa_filter_staff_exclusion_rich_metadata_and_pagination(client_and_app):
    from datetime import timedelta
    from app.models import Assignment, Lesson, Student, Tasks, db
    from app.search.universal_search import _clean_math_snippet

    client, _app = client_and_app
    d = _seed_domain()

    # Create a creator account that also has a Student profile + a QA/demo student
    creator = _mk_user('site_creator', 'creator', full_name='Главный Создатель')
    st_creator = Student(user_id=creator.id, mentor_id=d['tutor_a'].id, name='Создатель Профиль', is_active=True)
    u_qa = _mk_user('qa_sokolov', 'student', full_name='Артём Соколов (QA)')
    u_qa.is_qa_pool = True
    st_qa = _mk_student(u_qa, d['tutor_a'], name='Артём Соколов (QA)')
    db.session.add(st_creator)

    # Create LaTeX task + distant future lesson + 25 past completed lessons for pagination
    t_math = Tasks(
        course_id=d['course'].id,
        task_number=13,
        content_html='<p>Решите уравнение $$\\cos 2x = \\frac{\\sqrt{2}}{2}$$ на отрезке.</p>',
        answer='π/8',
        bank_origin='scraped',
        is_active=True,
    )
    db.session.add(t_math)

    now = datetime.now(timezone.utc)
    future_far = Lesson(
        student_id=d['st_vika'].student_id,
        teacher_id=d['tutor_a'].id,
        topic='Урок 99 весенний далёкий',
        lesson_date=now + timedelta(days=90),
        duration=60,
        status='planned',
    )
    db.session.add(future_far)
    for i in range(25):
        db.session.add(Lesson(
            student_id=d['st_vika'].student_id,
            teacher_id=d['tutor_a'].id,
            topic=f'Прошедший урок #{i + 1}',
            lesson_date=now - timedelta(days=i + 1),
            duration=90,
            status='completed',
        ))

    # Create manual_review assignment to verify ZERO raw `manual_review` label
    a_manual = Assignment(
        title='Новейшая ручная работа',
        assignment_type='manual_review',
        created_by_id=d['tutor_a'].id,
        created_at=now,
    )
    db.session.add(a_manual)
    db.session.commit()

    # 1. Clean LaTeX snippet helper
    cleaned = _clean_math_snippet('<p>Решите $$\\cos 2x = \\frac{\\sqrt{2}}{2}$$</p>', 80)
    assert '$$' not in cleaned and '\\frac' not in cleaned and '\\cos' not in cleaned
    assert 'cos' in cleaned and '√(2)' in cleaned

    # 2. Under real mode: creator excluded from students, QA student excluded completely!
    _login(client, creator)
    r_st = client.get('/api/search/universal?q=&category=students').get_json()
    assert not any(x['title'] == 'Создатель Профиль' for x in r_st['items']), 'Creator must not appear as student!'
    assert not any('Соколов (QA)' in x['title'] for x in r_st['items']), 'QA student leaked in real mode!'

    # 3. Lesson smart sort (`recent`) puts completed recent lessons ABOVE distant future lesson + rich meta
    _login(client, d['tutor_a'])
    r_l = client.get('/api/search/universal?q=&category=lessons&offset=0&limit=20').get_json()
    assert r_l['success'] is True
    assert r_l['total'] > 20
    assert r_l['has_more'] is True
    assert r_l['next_offset'] == 20
    assert len(r_l['items']) == 20
    first_lesson = r_l['items'][0]
    assert '90 мин' in first_lesson['subtitle']
    assert 'Вика Кухальская' in first_lesson['subtitle']
    assert first_lesson['badge'] == 'Проведён'
    assert first_lesson['topic'] != 'Урок 99 весенний далёкий'

    # 4. Page 2 (`offset=20`) returns distinct next batch with ZERO duplicates
    r_l2 = client.get('/api/search/universal?q=&category=lessons&offset=20&limit=20').get_json()
    ids_p1 = {x['id'] for x in r_l['items']}
    ids_p2 = {x['id'] for x in r_l2['items']}
    assert ids_p2 and ids_p1.isdisjoint(ids_p2)

    # 5. Assignments: created_at DESC, human label (NO raw manual_review), Issued/Deadline
    r_a = client.get('/api/search/universal?q=&category=assignments').get_json()
    assert r_a['items'][0]['title'] == 'Новейшая ручная работа'
    assert 'Выдано ' in r_a['items'][0]['subtitle']
    assert 'Без дедлайна' in r_a['items'][0]['subtitle']
    assert 'manual_review' not in (r_a['items'][0]['preview'] + r_a['items'][0]['badge'] + r_a['items'][0]['subtitle'])
    assert 'ДЗ (ручн.)' in r_a['items'][0]['preview']

    # 6. Bank tasks: course title + clean math snippet + course/number filters
    r_t = client.get(f'/api/search/universal?q=&category=tasks&task_course_id={d["course"].id}&task_number=13').get_json()
    assert r_t['items']
    hit = next(x for x in r_t['items'] if x['id'] == str(t_math.task_id))
    assert d['course'].title in hit['title']
    assert '$$' not in hit['subtitle'] and '\\frac' not in hit['subtitle']
    assert 'Ответ:' in hit['preview']


