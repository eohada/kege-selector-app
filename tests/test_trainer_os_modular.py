"""Regression tests for Stage 1 modularization of templates/sandbox/trainer.html."""
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from jinja2 import Environment


ROOT = Path(__file__).resolve().parents[1]


def test_no_jinja_tags_in_extracted_trainer_os_assets():
    for folder in (ROOT / 'static' / 'js' / 'trainer-os', ROOT / 'static' / 'css' / 'trainer-os'):
        files = sorted(f for f in folder.iterdir() if f.is_file() and f.suffix in {'.js', '.css'})
        assert files, f'No assets found in {folder}'
        for f in files:
            content = f.read_text(encoding='utf-8')
            assert '{{' not in content, f'Found {{ in {f}'
            assert '{%' not in content, f'Found {{% in {f}'


def test_css_brace_balance_for_trainer_os_stylesheets():
    css_dir = ROOT / 'static' / 'css' / 'trainer-os'
    for f in sorted(css_dir.glob('*.css')):
        content = re.sub(r'/\*.*?\*/', '', f.read_text(encoding='utf-8'), flags=re.S)
        assert content.count('{') == content.count('}'), f'Unbalanced braces in {f.name}'


def test_all_trainer_os_partials_parse_cleanly():
    env = Environment()
    targets = [ROOT / 'templates' / 'sandbox' / 'trainer.html']
    targets += sorted((ROOT / 'templates' / 'sandbox' / 'partials' / 'trainer_os').glob('*.html'))
    for p in targets:
        env.parse(p.read_text(encoding='utf-8'))


def test_trainer_os_js_preserves_key_fixes():
    wm_js = (ROOT / 'static' / 'js' / 'trainer-os' / '02-modes-and-window-manager.js').read_text(encoding='utf-8')
    assert "'video-window'" in wm_js
    assert 'ROOM_SCOPED_WINDOWS' in wm_js
    assert 'defaultOpen = false;' in wm_js
    assert "if (id === 'video-window') continue;" in wm_js

    board_js = (ROOT / 'static' / 'js' / 'trainer-os' / '04-board-and-init.js').read_text(encoding='utf-8')
    assert 'socket_io_url' in board_js


def test_trainer_html_renders_all_three_modes():
    from app import create_app

    app = create_app()
    fake_user = SimpleNamespace(
        id=3,
        is_authenticated=True,
        is_active=True,
        username='teacher',
        role='creator',
        avatar_url=None,
        is_student=lambda: False,
        is_teacher=lambda: True,
        is_parent=lambda: False,
        is_admin=lambda: True,
        is_creator=lambda: True,
        is_qa_pool=False,
        has_permission=lambda _p: True,
        get_role_display=lambda: 'Создатель',
        student=None,
    )
    fake_lesson = SimpleNamespace(
        lesson_id=902,
        topic='Тригонометрия',
        status='in_progress',
        balance_deducted=False,
        duration=120,
        lesson_date=None,
        student_id=106,
        subject='Математика',
        notes='',
        homework_result_notes='',
    )
    fake_student = SimpleNamespace(student_id=106, name='Вика', user_id=106, lessons_balance=5)
    fake_hw = dict(
        assignment_title='ДЗ №1',
        assignment_id=1,
        assignment_task_id=1,
        completed_task_count=0,
        task_count=1,
        return_url='/assignments',
        return_to_lesson=False,
        can_review=False,
        can_edit=True,
        answer_spec={},
        tasks=[],
        attachments=[],
        student_files=[],
    )

    from flask import render_template

    for mode, ctx in [
        (
            'room_mode',
            dict(
                room_mode=True,
                homework_mode=False,
                sandbox_mode=False,
                lesson=fake_lesson,
                lesson_id=902,
                student=fake_student,
                is_studio_teacher=True,
                livekit_enabled=True,
                previous_lesson_summary={
                    'lesson_id': 897,
                    'date_label': '19.12',
                    'subject': 'Математика',
                    'notes': 'Итог урока: тригонометрия',
                    'homework_result_notes': '',
                },
            ),
        ),
        (
            'homework_mode',
            dict(
                room_mode=True,
                homework_mode=True,
                sandbox_mode=False,
                homework_workspace=fake_hw,
                is_studio_teacher=False,
            ),
        ),
        (
            'sandbox_mode',
            dict(
                room_mode=False,
                homework_mode=False,
                sandbox_mode=True,
                sandbox_workspace_id=1,
                sandbox_workspace_name='Песочница',
                sandbox_readonly=False,
                sandbox_is_staff=False,
                sandbox_is_owner=True,
                sandbox_version=1,
                sandbox_initial_page_id='page_1',
            ),
        ),
    ]:
        with app.test_request_context('/'):
            with patch('flask_login.utils._get_user', return_value=fake_user):
                html = render_template('sandbox/trainer.html', **ctx)
        assert 'js/trainer-os/01-modals-and-vfs.js?v=' in html, mode
        assert 'js/trainer-os/04-board-and-init.js?v=' in html, mode
        assert 'css/trainer-os/base.css?v=' in html, mode
        assert 'canvas-overlay/canvas-overlay.js' in html, mode
        assert 'id="dock-icon-code-window"' in html, mode
        if mode == 'homework_mode':
            assert 'id="homework-files-window"' in html
        else:
            assert 'id="files-window"' in html, mode
        if mode == 'room_mode':
            assert 'id="teacher-notes-window"' in html
            assert 'Итоги прошлого урока' in html
            assert 'id="video-window"' in html
            assert 'js/trainer-os/05-room-live-sync.js?v=' in html
            assert 'js/trainer-os/06-room-collaboration.js?v=' in html


def test_track_presence_skips_room_whiteboard_and_studio_endpoints():
    src = (ROOT / 'app' / 'utils' / 'hooks.py').read_text(encoding='utf-8')
    assert "'/whiteboard' in request.path" in src
    assert "'/studio/' in request.path" in src


def test_local_stroke_preview_draws_on_base_canvas():
    board_js = (ROOT / 'static' / 'js' / 'trainer-os' / '04-board-and-init.js').read_text(encoding='utf-8')
    start = board_js.index('onStrokePreviewLocal:')
    end = board_js.index('onStrokeLive:', start)
    snippet = board_js[start:end]
    assert 'return false;' in snippet
    assert 'return true;' not in snippet


def test_trainer_os_browser_script_syntax_via_vm_script():
    import subprocess

    script = r"""
const fs = require('fs');
const vm = require('vm');
const files = fs.readdirSync('static/js/trainer-os').filter(f => f.endsWith('.js')).sort().map(f => 'static/js/trainer-os/' + f);
for (const f of files) {
  new vm.Script(fs.readFileSync(f, 'utf8'), { filename: f });
}
"""
    res = subprocess.run(['node', '-e', script], cwd=ROOT, capture_output=True, text=True)
    assert res.returncode == 0, f'vm.Script failed:\n{res.stderr}\n{res.stdout}'
