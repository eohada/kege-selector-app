"""Loopback-only Telegram QA server with disposable synthetic data and Redis."""
import hashlib
import hmac
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlencode


QA_ROLES = {'teacher': (101, 'Преподаватель'), 'student': (102, 'Ученик'),
            'parent': (103, 'Родитель'), 'admin': (104, 'Администратор'), 'creator': (105, 'Создатель'),
            'student_empty': (107, 'Ученик без заданий'), 'student_busy': (108, 'Ученик с заданиями'),
            'teacher_busy': (109, 'Преподаватель с плотным расписанием')}


def qa_proof(user_id):
    fields = {'auth_date': str(int(time.time())), 'query_id': uuid.uuid4().hex,
              'user': json.dumps({'id': 10000 + user_id}, separators=(',', ':'))}
    check = '\n'.join(f'{key}={fields[key]}' for key in sorted(fields))
    secret = hmac.new(b'WebAppData', b'synthetic-telegram-token', hashlib.sha256).digest()
    fields['hash'] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def install_local_review(app, platform_reference=False):
    from flask import abort, request
    port = 19877 if platform_reference else 19876

    @app.before_request
    def local_only():
        # Reject DNS rebinding and cross-origin writes to this synthetic-only server.
        if request.remote_addr != '127.0.0.1' or request.host not in {f'127.0.0.1:{port}', f'localhost:{port}'}:
            abort(403)
        origin = request.headers.get('Origin')
        if request.method not in {'GET', 'HEAD', 'OPTIONS'} and origin and origin != request.host_url.rstrip('/'):
            abort(403)

    if platform_reference:
        from flask import redirect
        from flask_login import login_user
        from app.models import User

        pages = {'dashboard': None, 'schedule': '/schedule', 'assignments': '/assignments',
                 'theory': '/theory', 'form': '/dev/ui'}

        @app.get('/tg-app/qa-review/platform')
        def platform_index():
            links = ''.join(
                f'<li><a href="/tg-app/qa-review/platform/{role}/{page}">{label} · {title}</a></li>'
            for role, (_, label) in QA_ROLES.items()
                for page, title in [('dashboard', 'Кабинет'), ('schedule', 'Расписание'),
                                    ('assignments', 'Задания'), ('theory', 'Теория'), ('form', 'Компоненты')])
            return f'<!doctype html><meta charset="utf-8"><h1>Локальные экраны платформы</h1><ul>{links}</ul>'

        @app.get('/tg-app/qa-review/platform/<role>/<page>')
        def platform_page(role, page):
            if role not in QA_ROLES or page not in pages:
                abort(404)
            user = User.query.filter_by(id=QA_ROLES[role][0], is_qa_pool=True).one_or_none()
            if not user:
                abort(404)
            login_user(user)
            target = pages[page] or ('/student/dashboard' if role == 'student' else '/dashboard')
            return redirect(target)

    @app.get('/tg-app/qa-review/')
    def review_home():
        links = ''.join(f'<li><a href="/tg-app/?qa_role={role}&amp;context={role.split("_")[0]}">{label}</a></li>'
                        for role, (_, label) in QA_ROLES.items())
        return ('<!doctype html><html lang="ru"><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                '<title>BooStudy · Локальная приёмка</title><body><h1>Локальная приёмка</h1>'
                '<p>Синтетические данные. Telegram и внешняя доставка отключены.</p>'
                f'<ul>{links}</ul></body></html>')

    @app.get('/tg-app/qa-review/preview')
    def responsive_preview():
        role = request.args.get('role', 'student')
        width = request.args.get('width', '390')
        if role not in QA_ROLES or width not in {'390', '1024', '1366', '1440'}:
            abort(404)
        context = role.split('_')[0]
        height = 844 if width == '390' else 900
        return ('<!doctype html><html lang="ru"><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                '<title>Проверка адаптивности</title><style>body{margin:0;background:#e8e5ee;'
                'display:grid;justify-items:center;gap:12px;padding:12px;font:14px system-ui}'
                'iframe{max-width:100%;border:1px solid #c9c4d2;border-radius:16px;background:white}'
                '</style><body><span>Предпросмотр · ' + width + ' px</span>'
                f'<iframe title="Кабинет" width="{width}" height="{height}" '
                f'src="/tg-app/?qa_role={role}&amp;context={context}"></iframe></body></html>')

    @app.after_request
    def add_review_bridge(response):
        role = request.args.get('qa_role')
        if request.path != '/tg-app/' or request.method != 'GET' or role not in QA_ROLES or response.status_code != 200:
            return response
        proof = json.dumps(qa_proof(QA_ROLES[role][0]))
        theme = 'dark' if request.args.get('qa_theme') == 'dark' else 'light'
        colors = {'bg_color': '#17212b', 'text_color': '#ffffff'} if theme == 'dark' else {
            'bg_color': '#ffffff', 'text_color': '#111111'}
        bridge = ('<script>window.Telegram={WebApp:{initData:' + proof + ',colorScheme:' + json.dumps(theme) + ','
                  'themeParams:' + json.dumps(colors) + ','
                  'ready(){},expand(){},onEvent(){},setHeaderColor(){},setBackgroundColor(){},'
                  'BackButton:{show(){},hide(){},onClick(){}}}};</script>')
        html = response.get_data(as_text=True)
        import re
        html, count = re.subn(r'<script defer src="[^"]*js/vendor/telegram-web-app\.js"></script>',
                              lambda _: bridge, html, count=1)
        if count != 1:
            raise RuntimeError('QA Telegram bridge could not be installed')
        response.set_data(html)
        response.headers['Cache-Control'] = 'no-store'
        return response


def main():
    platform_reference = '--platform-reference' in sys.argv
    root = Path(os.environ.get('BOOSTUDY_REFERENCE_ROOT', '')) if platform_reference else Path(__file__).resolve().parents[2]
    if not (root / 'app/__init__.py').is_file():
        raise RuntimeError('A platform source directory is required')
    sys.path.insert(0, str(root))
    path = os.environ.get('PATH', '')
    os.environ.clear()
    os.environ.update(PATH=path, ENVIRONMENT='local', DATABASE_URL='sqlite:///:memory:',
        SECRET_KEY='telegram-qa-only', TRAINER_SHARED_SECRET='telegram-qa-only',
        BOOSTUDY_SKIP_DATABASE_BOOTSTRAP='1', BOOSTUDY_BACKGROUND_WORKERS_ENABLED='0',
        BOOSTUDY_TIMESPACE_PERSONAL_ENABLED='1',
        DISABLE_BACKGROUND_WORKERS='1', TELEGRAM_DELIVERY_DISABLED='1',
        TELEGRAM_ECOSYSTEM_V1_ENABLED='1', TELEGRAM_MINI_APP_ENABLED='1',
        TELEGRAM_MINI_APP_PILOT_ONLY='0', TELEGRAM_DEV_BOT_TOKEN='synthetic-telegram-token',
        PYTHON_DOTENV_DISABLED='1', BOOSTUDY_UI_DEV='1' if platform_reference else '0')
    # Never load the workstation's application secrets into this QA process.
    import dotenv
    dotenv.load_dotenv = lambda *args, **kwargs: False
    with tempfile.TemporaryDirectory(prefix='telegram-ui-qa-', dir='/tmp') as tmp:
        redis_socket = str(Path(tmp) / 'redis.sock')
        os.environ['REDIS_URL'] = 'unix://' + redis_socket
        server = subprocess.Popen(['redis-server', '--port', '0', '--unixsocket', redis_socket,
            '--unixsocketperm', '700', '--save', '', '--appendonly', 'no', '--dir', tmp],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            import redis
            client = redis.Redis(unix_socket_path=redis_socket, decode_responses=True)
            for _ in range(100):
                try:
                    client.ping()
                    break
                except redis.RedisError:
                    if server.poll() is not None:
                        raise RuntimeError('QA Redis failed to start')
                    time.sleep(.05)
            else:
                raise RuntimeError('QA Redis did not start')
            # The QA application may accept HTTP and use Unix sockets, but cannot
            # connect to Telegram, cloud storage, mail, or other network services.
            connect = socket.socket.connect
            def local_connect(sock, address):
                if sock.family != socket.AF_UNIX:
                    raise OSError('Network connections are disabled in Telegram QA')
                return connect(sock, address)
            socket.socket.connect = local_connect
            from app import create_app, db
            from app.models import (Assignment, AssignmentTask, AuditLog, FamilyTie, Lesson, LibraryMaterial, PlatformBugReport,
                                    Student, Submission, TariffPlan, Tasks, User, UserNotification, UserProfile, UserSubscription)
            from app.utils.timezone import utc_now, utc_to_local_naive
            app = create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
                              'WTF_CSRF_ENABLED': False, 'LIBRARY_STORAGE_DIR': str(Path(tmp) / 'library'),
                              'ANSWER_ATTACHMENTS_ROOT': str(Path(tmp) / 'answers')})
            library = Path(tmp) / 'library'
            library.mkdir()
            (library / 'qa-material.txt').write_text('QA: материал', encoding='utf-8')
            install_local_review(app, platform_reference)
            app.extensions['telegram_session_redis'] = client
            with app.app_context():
                db.create_all()
                for uid, role, name in [(101,'teacher','Анна'), (102,'student','Илья'),
                    (103,'parent','Мария'), (104,'admin','Олег'), (105,'creator','Елена'), (106,'student','Лев'),
                    (107,'student','Саша'), (108,'student','Дарья'), (109,'teacher','Никита')]:
                    db.session.add(User(id=uid, username=f'qa-{role}-{uid}', role=role, is_active=True,
                                        is_qa_pool=True, timezone_iana='Europe/Moscow'))
                    db.session.flush()
                    db.session.add(UserProfile(user_id=uid, first_name=name, telegram_chat_id=10000+uid))
                db.session.add_all([Student(student_id=201, user_id=102, mentor_id=101, name='Илья Морозов', is_active=True),
                    Student(student_id=202, user_id=106, mentor_id=101, name='Лев Соколов', is_active=True),
                    Student(student_id=207, user_id=107, mentor_id=109, name='Саша Орлов', is_active=True),
                    Student(student_id=208, user_id=108, mentor_id=109, name='Дарья Крылова', is_active=True),
                    FamilyTie(parent_id=103, student_id=102, is_confirmed=True, access_level='full'),
                    FamilyTie(parent_id=103, student_id=106, is_confirmed=True, access_level='schedule_only')])
                db.session.flush()
                now = utc_now()
                db.session.add(Lesson(student_id=201, teacher_id=101, topic='Поиск в отсортированном массиве', subject='Информатика',
                                      lesson_date=now+timedelta(hours=1), duration=60, status='planned'))
                db.session.add(Lesson(student_id=202, teacher_id=101, topic='Дроби и пропорции', subject='Математика',
                                      lesson_date=now+timedelta(hours=2), duration=60, status='planned'))
                db.session.add(Lesson(student_id=202, teacher_id=101, topic='Уравнения с одной переменной',
                                      lesson_date=now-timedelta(days=3), duration=60, status='missed'))
                completed = Lesson(student_id=201, teacher_id=101, topic='Сортировка слиянием',
                                   lesson_date=now-timedelta(days=2), duration=90, status='completed', balance_deducted=True)
                plan = TariffPlan(title='Индивидуальные занятия')
                db.session.add_all([completed, plan]); db.session.flush()
                from app.models import ExamSkill, LessonOutcome, StudentSkill
                skills = [ExamSkill(title=title, topic='Алгоритмы') for title in ('Сортировка', 'Поиск')]
                db.session.add_all(skills); db.session.flush()
                db.session.add_all([
                    LessonOutcome(lesson_id=completed.lesson_id, covered=['Сортировка']),
                    StudentSkill(student_id=201, skill_id=skills[0].skill_id, mastery_percent=90,
                                 state='mastered', last_checked_at=now),
                    StudentSkill(student_id=201, skill_id=skills[1].skill_id, mastery_percent=40,
                                 state='learning', last_checked_at=now),
                ])
                db.session.add(AuditLog(action='lesson.balance_deducted', entity='Lesson', entity_id=completed.lesson_id,
                                        status='success', meta_data=json.dumps({'units': 2})))
                db.session.add(UserSubscription(user_id=102, plan_id=plan.plan_id, status='active',
                                                started_at=now.replace(tzinfo=None), lessons_remaining=8))
                db.session.add(UserNotification(user_id=102, kind='lesson_balance_changed', title='Баланс занятий обновлён',
                    created_at=utc_to_local_naive(now, 'Europe/Moscow'),
                    meta={'student_user_id': 102, 'recipient_role': 'student', 'delta': '+3', 'lessons_remaining': 8}))
                for number, (title, status) in enumerate([('Двоичный поиск в массиве','ASSIGNED'),
                                                          ('Сортировка слиянием','SUBMITTED'),
                                                          ('Разбор сложности алгоритмов','ASSIGNED'),
                                                          ('Задачи на поиск','ASSIGNED')], 1):
                    task = Tasks(task_number=number, content_html='Объясните алгоритм сортировки.', ingest_status='ready',
                                 answer_spec={'type':'long_answer'}, is_active=True)
                    db.session.add(task); db.session.flush()
                    assignment = Assignment(title=title, created_by_id=101, assignment_type='homework',
                                            deadline=now+timedelta(days=2), hide_before_start=True)
                    db.session.add(assignment); db.session.flush()
                    db.session.add(AssignmentTask(assignment_id=assignment.assignment_id, task_id=task.task_id,
                                                  max_score=5, requires_manual_grading=True))
                    submission = Submission(assignment_id=assignment.assignment_id, student_id=201, status=status)
                    db.session.add(submission); db.session.flush()
                    if number == 1:
                        from app.notifications.service import notify_user
                        notify_user(102, kind='assignment_assigned', title='Назначено домашнее задание',
                                    meta={'assignment_id': assignment.assignment_id,
                                          'submission_id': submission.submission_id, 'student_id': 201,
                                          'recipient_role': 'student'})
                db.session.add(PlatformBugReport(user_id=102, description='Не открывается файл с условием задания.', status='new'))
                db.session.add(LibraryMaterial(id=901, title='Шпаргалка по сортировкам', filename='qa-material.txt',
                    original_filename='материал.txt', file_path='uploads/library/qa-material.txt', teacher_id=101,
                    is_visible_to_students=True))
                for n, topic in enumerate(['Квадратные уравнения', 'Функции и графики', 'Дроби', 'Геометрия', 'Производные'], 1):
                    db.session.add(Lesson(student_id=208, teacher_id=109, topic=topic, subject='Математика',
                        lesson_date=now + timedelta(hours=n), duration=45, status='planned'))
                for n in range(8):
                    work = Assignment(title=f'Практика по теме {n+1}', created_by_id=109, assignment_type='homework',
                                      deadline=now+timedelta(days=n-2))
                    db.session.add(work); db.session.flush()
                    db.session.add(Submission(assignment_id=work.assignment_id, student_id=208, status='ASSIGNED'))
                db.session.commit()
            signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
            app.run(host='127.0.0.1', port=19877 if platform_reference else 19876,
                    debug=False, use_reloader=False, threaded=False)
        finally:
            server.terminate()
            server.wait(timeout=5)


if __name__ == '__main__':
    main()
