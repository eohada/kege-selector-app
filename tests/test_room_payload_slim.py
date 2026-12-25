"""Regression tests for slimming /lesson/<id>/room payload and request-scoped role caching."""
from __future__ import annotations

from flask import Flask

from app.lessons.routes import _lesson_studio_state_for_viewer
from app.utils.relationship_scope import get_user_roles


def test_studio_state_for_viewer_strips_legacy_board_by_default():
    raw = {
        'phase': 'practice',
        'teacher_private_note': 'secret',
        'board': {'strokes': [{'points': [1, 2, 3]}] * 1000, 'revision': 9},
        'theory_os': {'fragments': [{'id': 1, 'revealed': True}, {'id': 2, 'revealed': False}]},
    }
    teacher_view = _lesson_studio_state_for_viewer(raw, is_teacher=True)
    assert 'board' not in teacher_view
    assert teacher_view['teacher_private_note'] == 'secret'
    assert teacher_view['phase'] == 'practice'

    student_view = _lesson_studio_state_for_viewer(raw, is_teacher=False)
    assert 'board' not in student_view
    assert 'teacher_private_note' not in student_view
    assert len(student_view['theory_os']['fragments']) == 1

    # Explicit opt-in preserves board for legacy API callers
    full_view = _lesson_studio_state_for_viewer(raw, is_teacher=True, include_board=True)
    assert 'board' in full_view
    assert full_view['board']['revision'] == 9

    # Original dict must never be mutated
    assert 'board' in raw


def test_get_user_roles_cached_per_request():
    class _FakeUser:
        id = 123
        def __init__(self):
            self.calls = 0
        def roles(self):
            self.calls += 1
            return ['creator', 'tutor']

    app = Flask(__name__)
    user = _FakeUser()

    with app.test_request_context('/schedule'):
        r1 = get_user_roles(user)
        r2 = get_user_roles(user)
        r3 = get_user_roles(user)
        assert r1 == r2 == r3 == {'creator', 'tutor'}
        assert user.calls == 1

    # Fresh request must re-evaluate roles (no cross-request staleness)
    with app.test_request_context('/schedule'):
        r4 = get_user_roles(user)
        assert r4 == {'creator', 'tutor'}
        assert user.calls == 2
