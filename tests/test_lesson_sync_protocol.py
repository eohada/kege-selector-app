from __future__ import annotations

from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.lessons import lesson_socket
from app.lessons.whiteboard_service import normalize_control


ROOT = Path(__file__).resolve().parents[1]


class FakeSocketIO:
    async_mode = "threading"

    def __init__(self) -> None:
        self.handlers: dict[str, object] = {}
        self.emitted: list[tuple[str, dict, dict]] = []

    def on(self, event: str, namespace: str = "/"):
        def decorator(fn):
            self.handlers[f"{namespace}:{event}"] = fn
            return fn
        return decorator

    def emit(self, event: str, payload: dict, **kwargs):
        self.emitted.append((event, payload, kwargs))


class FakeUser:
    def __init__(self, user_id: int, role: str, name: str = "User") -> None:
        self.id = user_id
        self.username = name
        self._role = role
        self.is_authenticated = True

    def is_student(self) -> bool:
        return self._role == "student"

    def is_parent(self) -> bool:
        return self._role == "parent"


def _clear_socket_state(lesson_id: int) -> None:
    lesson_socket._lesson_presence.pop(lesson_id, None)
    lesson_socket._lesson_object_locks.pop(lesson_id, None)
    lesson_socket._lesson_board_op_log.pop(lesson_id, None)
    lesson_socket._lesson_board_op_ids.pop(lesson_id, None)
    lesson_socket._lesson_board_op_id_order.pop(lesson_id, None)
    lesson_socket._lesson_camera_state.pop(lesson_id, None)
    lesson_socket._lesson_control_cache.pop(lesson_id, None)
    lesson_socket._lesson_board_strokes.pop(lesson_id, None)
    lesson_socket._lesson_board_tombstones.pop(lesson_id, None)
    lesson_socket._lesson_board_pages.pop(lesson_id, None)
    lesson_socket._lesson_board_active_page.pop(lesson_id, None)
    lesson_socket._lesson_board_cache_revisions.pop(lesson_id, None)


def _make_harness(lesson_id: int, control: dict | None = None):
    fake_io = FakeSocketIO()
    state = {"user": FakeUser(1, "teacher", "Преподаватель"), "sid": "sid-teacher"}
    ctrl = normalize_control(control or {})

    class CurrentUserProxy:
        def __getattr__(self, name):
            return getattr(state["user"], name)

    class RequestProxy:
        @property
        def sid(self):
            return state["sid"]

    class SessionProxy:
        def get(self, key, default=None):
            if key == "_user_id":
                return str(state["user"].id)
            return default

    class GProxy:
        _login_user = None
        def pop(self, key, default=None):
            return default

    def fake_auth(lid: int):
        role = state["user"]._role
        return SimpleNamespace(id=lid), role

    def fake_control(lid: int):
        return dict(ctrl)

    def fake_set_control(patch_dict: dict):
        ctrl.update(patch_dict)
        lesson_socket._lesson_control_cache.pop(lesson_id, None)

    return fake_io, state, ctrl, fake_auth, fake_control, fake_set_control, CurrentUserProxy(), RequestProxy(), SessionProxy(), GProxy()


def test_soft_lock_acquire_deny_renew_release_and_disconnect():
    lesson_id = 99001
    _clear_socket_state(lesson_id)
    try:
        granted1, denied1, exp1 = lesson_socket._acquire_object_locks(
            lesson_id, ["img_1", "img_2"], user_id=1, name="Teacher", sid="s1", drag_id="d1"
        )
        assert granted1 == ["img_1", "img_2"]
        assert denied1 == []
        assert exp1 > 0

        # Second user cannot lock img_1 while teacher holds lease
        granted2, denied2, _ = lesson_socket._acquire_object_locks(
            lesson_id, ["img_1", "img_3"], user_id=2, name="Student", sid="s2", drag_id="d2"
        )
        assert granted2 == ["img_3"]
        assert len(denied2) == 1
        assert denied2[0]["id"] == "img_1"
        assert denied2[0]["name"] == "Teacher"

        # Renew keeps teacher lock alive
        owner_before = lesson_socket._object_lock_owner(lesson_id, "img_1")
        assert owner_before is not None
        lesson_socket._renew_object_lock(lesson_id, "img_1", user_id=1, drag_id="d1", now=owner_before["expires_at"] - 0.1)
        owner_after = lesson_socket._object_lock_owner(lesson_id, "img_1")
        assert owner_after is not None and owner_after["expires_at"] > owner_before["expires_at"]

        # Release by wrong user does nothing
        assert lesson_socket._release_object_locks(lesson_id, user_id=2, object_ids=["img_1"]) == []
        assert lesson_socket._object_lock_owner(lesson_id, "img_1") is not None

        # Release by owning sid frees both locks
        released = lesson_socket._release_object_locks(lesson_id, user_id=1, sid="s1")
        assert set(released) == {"img_1", "img_2"}
        assert lesson_socket._object_lock_owner(lesson_id, "img_1") is None
    finally:
        _clear_socket_state(lesson_id)


def test_oplog_ring_buffer_and_delta_sync_fallback():
    lesson_id = 99002
    _clear_socket_state(lesson_id)
    try:
        with patch("app.runtime_state.get_redis_client", return_value=None):
            for rev in range(1, 11):
                layer = "teacher" if rev == 5 else "student"
                lesson_socket._record_board_op(
                    lesson_id,
                    rev,
                    "add",
                    {"stroke": {"id": f"s{rev}", "layer": layer}, "layer": layer},
                )

            # Student delta misses teacher-layer op #5
            ops_student = lesson_socket._get_board_ops_since(lesson_id, since_revision=3, current_revision=10, include_teacher=False)
            assert ops_student is not None
            assert [e["rev"] for e in ops_student] == [4, 6, 7, 8, 9, 10]

            # Teacher receives teacher-layer op #5
            ops_teacher = lesson_socket._get_board_ops_since(lesson_id, since_revision=3, current_revision=10, include_teacher=True)
            assert ops_teacher is not None
            assert [e["rev"] for e in ops_teacher] == [4, 5, 6, 7, 8, 9, 10]

            # Overflow beyond maxlen=400 causes fallback (None)
            lesson_socket._lesson_board_op_log[lesson_id] = deque(maxlen=lesson_socket._BOARD_OPLOG_MAX_ENTRIES)
            for rev in range(100, 100 + lesson_socket._BOARD_OPLOG_MAX_ENTRIES + 5):
                lesson_socket._record_board_op(lesson_id, rev, "add", {"stroke": {"id": f"s{rev}"}, "layer": "student"})
            assert lesson_socket._get_board_ops_since(lesson_id, since_revision=50, current_revision=600, include_teacher=True) is None
            assert lesson_socket._get_board_ops_since(lesson_id, since_revision=104, current_revision=504, include_teacher=True) is not None
    finally:
        _clear_socket_state(lesson_id)


def test_op_id_idempotency_cache():
    lesson_id = 99003
    _clear_socket_state(lesson_id)
    try:
        assert lesson_socket._lookup_board_op_id(lesson_id, "op-abc") is None
        lesson_socket._remember_board_op_id(lesson_id, "op-abc", 42)
        assert lesson_socket._lookup_board_op_id(lesson_id, "op-abc") == 42
    finally:
        _clear_socket_state(lesson_id)


def test_camera_ownership_zoom_clamp_and_show_here():
    lesson_id = 99004
    _clear_socket_state(lesson_id)
    fake_io, state, ctrl, fake_auth, fake_control, set_ctrl, cur_user, req, sess, g_proxy = _make_harness(lesson_id)
    try:
        with (
            patch("flask_login.current_user", cur_user),
            patch("flask.request", req),
            patch("flask.session", sess),
            patch("flask.g", g_proxy),
            patch.object(lesson_socket, "_get_lesson_auth", fake_auth),
            patch.object(lesson_socket, "_room_control", fake_control),
            patch("app.lessons.routes._whiteboard_access", fake_auth),
            patch.object(lesson_socket, "_load_cached_board_strokes", return_value={}),
            patch.object(lesson_socket, "_schedule_persist_cached_board_strokes") as mock_persist,
        ):
            lesson_socket.register_lesson_socket(fake_io)
            fake_io.handlers["/lesson:whiteboard_live_camera"]

            # Student CANNOT overwrite teacher camera
            state["user"] = FakeUser(2, "student", "Ученик")
            state["sid"] = "sid-student"
            lesson_socket._lesson_presence[lesson_id] = {
                1: {"user_id": 1, "role": "teacher", "name": "Преподаватель", "sid": "sid-teacher"},
                2: {"user_id": 2, "role": "student", "name": "Ученик", "sid": "sid-student"},
            }
            fake_io.handlers["/lesson:whiteboard_live_camera"]({
                "lesson_id": lesson_id, "seq": 1, "camera": {"pan_x": 999, "pan_y": 999, "scale": 2.0}
            })
            assert lesson_id not in lesson_socket._lesson_camera_state
            assert not any(ev == "whiteboard_live_camera" for ev, _, _ in fake_io.emitted)

            # Teacher broadcasts camera with zoom clamped to [0.2, 4.0]
            state["user"] = FakeUser(1, "teacher", "Преподаватель")
            state["sid"] = "sid-teacher"
            fake_io.handlers["/lesson:whiteboard_live_camera"]({
                "lesson_id": lesson_id, "seq": 2, "camera": {"pan_x": 10, "pan_y": 20, "scale": 9.9}
            })
            assert lesson_socket._lesson_camera_state[lesson_id]["camera"]["scale"] == 4.0
            fake_io.handlers["/lesson:whiteboard_live_camera"]({
                "lesson_id": lesson_id, "seq": 3, "camera": {"pan_x": 10, "pan_y": 20, "scale": 0.01}
            })
            assert lesson_socket._lesson_camera_state[lesson_id]["camera"]["scale"] == 0.2

            # Disabling canvas_sync blocks live camera, but show_here STILL works!
            set_ctrl({"canvas_sync": False})
            fake_io.emitted.clear()
            fake_io.handlers["/lesson:whiteboard_live_camera"]({
                "lesson_id": lesson_id, "seq": 4, "camera": {"pan_x": 50, "pan_y": 50, "scale": 1.0}
            })
            assert not any(ev == "whiteboard_live_camera" for ev, _, _ in fake_io.emitted)

            fake_io.handlers["/lesson:whiteboard_show_here"]({
                "lesson_id": lesson_id, "page_id": "page_1", "world_x": 0, "world_y": 0, "world_w": 500, "world_h": 400, "scale": 8.0
            })
            show_events = [p for ev, p, _ in fake_io.emitted if ev == "whiteboard_show_here"]
            assert len(show_events) == 1
            assert show_events[0]["scale"] == 4.0
            mock_persist.assert_not_called()
    finally:
        _clear_socket_state(lesson_id)


def test_ephemeral_object_transform_no_persist_and_soft_lock_enforcement():
    lesson_id = 99005
    _clear_socket_state(lesson_id)
    fake_io, state, ctrl, fake_auth, fake_control, set_ctrl, cur_user, req, sess, g_proxy = _make_harness(lesson_id)
    try:
        lesson_socket._lesson_presence[lesson_id] = {
            1: {"user_id": 1, "role": "teacher", "name": "Преподаватель", "sid": "sid-teacher"},
            2: {"user_id": 2, "role": "student", "name": "Ученик", "sid": "sid-student"},
        }
        with (
            patch("flask_login.current_user", cur_user),
            patch("flask.request", req),
            patch("flask.session", sess),
            patch("flask.g", g_proxy),
            patch.object(lesson_socket, "_get_lesson_auth", fake_auth),
            patch.object(lesson_socket, "_room_control", fake_control),
            patch("app.lessons.routes._whiteboard_access", fake_auth),
            patch.object(lesson_socket, "_schedule_persist_cached_board_strokes") as mock_persist,
        ):
            lesson_socket.register_lesson_socket(fake_io)
            # Teacher locks obj_1
            fake_io.handlers["/lesson:board_object_lock"]({
                "lesson_id": lesson_id, "page_id": "page_1", "ids": ["obj_1"], "drag_id": "d_t"
            })
            assert any(ev == "board_object_lock" and kw.get("include_self") is False for ev, _, kw in fake_io.emitted)

            # Teacher streams ephemeral transform: zero DB persist, include_self=False, strips heavy fields
            fake_io.emitted.clear()
            fake_io.handlers["/lesson:board_object_transform"]({
                "lesson_id": lesson_id, "page_id": "page_1", "drag_id": "d_t", "seq": 1,
                "items": [{"id": "obj_1", "x": 100, "y": 200, "w": 300, "h": 150, "dx": 5, "dy": 10, "rot": 0, "src": "data:image/png;base64,HUGE", "points": [1, 2, 3]}],
            })
            tx_events = [(p, kw) for ev, p, kw in fake_io.emitted if ev == "board_object_transform"]
            assert len(tx_events) == 1
            assert tx_events[0][1].get("include_self") is False
            assert "src" not in tx_events[0][0]["items"][0]
            assert "points" not in tx_events[0][0]["items"][0]
            mock_persist.assert_not_called()

            # Student denied lock on obj_1
            state["user"] = FakeUser(2, "student", "Ученик")
            state["sid"] = "sid-student"
            fake_io.emitted.clear()
            fake_io.handlers["/lesson:board_object_lock"]({
                "lesson_id": lesson_id, "page_id": "page_1", "ids": ["obj_1"], "drag_id": "d_s"
            })
            denied = [p for ev, p, _ in fake_io.emitted if ev == "board_object_lock_denied"]
            assert len(denied) == 1 and denied[0]["denied"][0]["id"] == "obj_1"

            # Student transform for locked obj_1 is dropped
            fake_io.emitted.clear()
            fake_io.handlers["/lesson:board_object_transform"]({
                "lesson_id": lesson_id, "page_id": "page_1", "drag_id": "d_s", "seq": 1,
                "items": [{"id": "obj_1", "x": 999, "y": 999}],
            })
            assert not any(ev == "board_object_transform" for ev, _, _ in fake_io.emitted)
    finally:
        _clear_socket_state(lesson_id)


def test_control_panel_windows_mode_matrix_and_window_filters():
    lesson_id = 99006
    _clear_socket_state(lesson_id)
    fake_io, state, ctrl, fake_auth, fake_control, set_ctrl, cur_user, req, sess, g_proxy = _make_harness(lesson_id)
    try:
        lesson_socket._lesson_presence[lesson_id] = {
            1: {"user_id": 1, "role": "teacher", "name": "Преподаватель", "sid": "sid-teacher"},
            2: {"user_id": 2, "role": "student", "name": "Ученик", "sid": "sid-student"},
        }
        with (
            patch("flask_login.current_user", cur_user),
            patch("flask.request", req),
            patch("flask.session", sess),
            patch("flask.g", g_proxy),
            patch.object(lesson_socket, "_get_lesson_auth", fake_auth),
            patch.object(lesson_socket, "_room_control", fake_control),
            patch.object(lesson_socket, "_save_room_ui_state"),
            patch.object(lesson_socket, "_resolve_user_presence_info", return_value={"name": "User", "school_class": None}),
        ):
            lesson_socket.register_lesson_socket(fake_io)
            ui_handler = fake_io.handlers["/lesson:lesson_room_ui"]

            # lesson-info-window is private and never broadcast
            fake_io.emitted.clear()
            ui_handler({"lesson_id": lesson_id, "kind": "window", "window_id": "lesson-info-window", "action": "open"})
            assert not any(ev == "lesson_room_ui" for ev, _, _ in fake_io.emitted)

            # mode=teacher: teacher allowed, student blocked
            set_ctrl({"windows_mode": "teacher", "windows_sync": True, "windows_allowed": ["code-window", "task-window"]})
            state["user"] = FakeUser(1, "teacher")
            state["sid"] = "sid-teacher"
            fake_io.emitted.clear()
            ui_handler({"lesson_id": lesson_id, "kind": "window", "window_id": "code-window", "action": "open"})
            assert any(ev == "lesson_room_ui" for ev, _, _ in fake_io.emitted)

            state["user"] = FakeUser(2, "student")
            state["sid"] = "sid-student"
            fake_io.emitted.clear()
            ui_handler({"lesson_id": lesson_id, "kind": "window", "window_id": "code-window", "action": "open"})
            assert not any(ev == "lesson_room_ui" for ev, _, _ in fake_io.emitted)
            assert any(ev == "whiteboard_error" for ev, _, _ in fake_io.emitted)

            # mode=both: both allowed, disallowed window blocked for student
            set_ctrl({"windows_mode": "both", "windows_sync": True, "windows_allowed": ["code-window"]})
            fake_io.emitted.clear()
            ui_handler({"lesson_id": lesson_id, "kind": "window", "window_id": "code-window", "action": "open"})
            assert any(ev == "lesson_room_ui" for ev, _, _ in fake_io.emitted)
            fake_io.emitted.clear()
            ui_handler({"lesson_id": lesson_id, "kind": "window", "window_id": "notes-window", "action": "open"})
            assert not any(ev == "lesson_room_ui" for ev, _, _ in fake_io.emitted)

            # mode=student: student allowed, teacher blocked
            set_ctrl({"windows_mode": "student", "windows_sync": True, "windows_allowed": ["code-window", "notes-window"]})
            fake_io.emitted.clear()
            ui_handler({"lesson_id": lesson_id, "kind": "window", "window_id": "notes-window", "action": "open"})
            assert any(ev == "lesson_room_ui" for ev, _, _ in fake_io.emitted)
            state["user"] = FakeUser(1, "teacher")
            state["sid"] = "sid-teacher"
            fake_io.emitted.clear()
            ui_handler({"lesson_id": lesson_id, "kind": "window", "window_id": "notes-window", "action": "open"})
            assert not any(ev == "lesson_room_ui" for ev, _, _ in fake_io.emitted)

            # mode=independent: neither broadcasts
            set_ctrl({"windows_mode": "independent", "windows_sync": False})
            fake_io.emitted.clear()
            ui_handler({"lesson_id": lesson_id, "kind": "window", "window_id": "code-window", "action": "open"})
            assert not any(ev == "lesson_room_ui" for ev, _, _ in fake_io.emitted)

            # window_positions_sync=False blocks window_layout but keeps open/minimize working
            set_ctrl({"windows_mode": "teacher", "windows_sync": True, "window_positions_sync": False})
            fake_io.emitted.clear()
            ui_handler({"lesson_id": lesson_id, "kind": "window_layout", "window_id": "code-window", "left": 100, "top": 100})
            assert not any(ev == "lesson_room_ui" for ev, _, _ in fake_io.emitted)
            ui_handler({"lesson_id": lesson_id, "kind": "window", "window_id": "code-window", "action": "open"})
            assert any(ev == "lesson_room_ui" for ev, _, _ in fake_io.emitted)

            # focus_suggestion / set_focus allowed only for teacher
            state["user"] = FakeUser(2, "student")
            state["sid"] = "sid-student"
            fake_io.emitted.clear()
            ui_handler({"lesson_id": lesson_id, "kind": "focus_suggestion", "target_focus": "code", "command_id": "c1"})
            assert not any(ev == "lesson_room_ui" for ev, _, _ in fake_io.emitted)
            state["user"] = FakeUser(1, "teacher")
            state["sid"] = "sid-teacher"
            fake_io.emitted.clear()
            ui_handler({"lesson_id": lesson_id, "kind": "focus_suggestion", "target_focus": "code", "command_id": "c1"})
            assert any(ev == "lesson_room_ui" and p.get("kind") == "focus_suggestion" for ev, p, _ in fake_io.emitted)
            ui_handler({"lesson_id": lesson_id, "kind": "set_focus", "target_focus": "board", "command_id": "c2"})
            assert any(ev == "lesson_room_ui" and p.get("kind") == "set_focus" for ev, p, _ in fake_io.emitted)
    finally:
        _clear_socket_state(lesson_id)


def test_whiteboard_join_emits_delta_sync_and_falls_back_to_snapshot():
    lesson_id = 99008
    _clear_socket_state(lesson_id)
    fake_io, state, ctrl, fake_auth, fake_control, set_ctrl, cur_user, req, sess, g_proxy = _make_harness(lesson_id)
    try:
        with patch("app.runtime_state.get_redis_client", return_value=None):
            lesson_socket._lesson_board_cache_revisions[lesson_id] = 10
            lesson_socket._lesson_board_strokes[lesson_id] = {"s1": {"id": "s1", "page_id": "page_1", "layer": "student"}}
            for rev in range(1, 11):
                lesson_socket._record_board_op(lesson_id, rev, "add", {"stroke": {"id": f"s{rev}", "layer": "student"}, "layer": "student"})

            fake_board = SimpleNamespace(id=1, document_state={"pages": [{"id": "page_1", "objects": []}], "active_page_id": "page_1", "presentation": {"control": ctrl}})
            with (
                patch("flask_login.current_user", cur_user),
                patch("flask.request", req),
                patch("flask.session", sess),
                patch("flask.g", g_proxy),
                patch.object(lesson_socket, "_get_lesson_auth", fake_auth),
                patch.object(lesson_socket, "_room_control", fake_control),
                patch.object(lesson_socket, "_resolve_user_presence_info", return_value={"name": "Teacher", "school_class": None}),
                patch.object(lesson_socket, "is_user_banned_from_lesson", return_value=False),
                patch.object(lesson_socket, "_get_all_room_ui", return_value=[]),
                patch.object(lesson_socket, "_load_cached_board_strokes", return_value={"s1": {"id": "s1", "page_id": "page_1", "layer": "student"}}),
                patch.object(lesson_socket, "_load_cached_board_pages", return_value=[{"id": "page_1", "title": "1", "background": "dots"}]),
                patch.object(lesson_socket, "_load_cached_board_active_page", return_value="page_1"),
                patch.object(lesson_socket, "_load_cached_code_state", return_value=None),
                patch.object(lesson_socket, "_current_board_revision", return_value=10),
                patch("flask_socketio.join_room"),
                patch("app.lessons.whiteboard_service.get_or_create_board", return_value=fake_board),
                patch("app.lessons.whiteboard_service.board_payload", return_value={"document": fake_board.document_state, "version": 1}),
            ):
                lesson_socket.register_lesson_socket(fake_io)
                join = fake_io.handlers["/lesson:whiteboard_join"]

                # Reconnect with last_board_revision=8 -> board_delta_sync with ops 9, 10
                fake_io.emitted.clear()
                join({"lesson_id": lesson_id, "page_id": "page_1", "last_board_revision": 8})
                delta = [p for ev, p, _ in fake_io.emitted if ev == "board_delta_sync"]
                assert len(delta) == 1
                assert [o["rev"] for o in delta[0]["ops"]] == [9, 10]
                assert not any(ev == "board_snapshot" for ev, _, _ in fake_io.emitted)

                # Fresh join with last_board_revision=0 -> full board_snapshot with server_revision=10
                fake_io.emitted.clear()
                join({"lesson_id": lesson_id, "page_id": "page_1", "last_board_revision": 0})
                snaps = [p for ev, p, _ in fake_io.emitted if ev == "board_snapshot"]
                assert len(snaps) == 1
                assert snaps[0]["server_revision"] == 10
    finally:
        _clear_socket_state(lesson_id)


def test_student_editing_false_blocks_board_stroke_and_action():
    lesson_id = 99007
    _clear_socket_state(lesson_id)
    fake_io, state, ctrl, fake_auth, fake_control, set_ctrl, cur_user, req, sess, g_proxy = _make_harness(
        lesson_id, control={"student_editing": False}
    )
    try:
        state["user"] = FakeUser(2, "student")
        state["sid"] = "sid-student"
        with (
            patch("flask_login.current_user", cur_user),
            patch("flask.request", req),
            patch("flask.session", sess),
            patch("flask.g", g_proxy),
            patch.object(lesson_socket, "_get_lesson_auth", fake_auth),
            patch.object(lesson_socket, "_room_control", fake_control),
            patch("app.runtime_state.is_distributed_runtime_healthy", return_value=True),
        ):
            lesson_socket.register_lesson_socket(fake_io)
            fake_io.handlers["/lesson:board_stroke"]({"lesson_id": lesson_id, "stroke": {"id": "st1", "points": []}})
            assert any(ev == "whiteboard_error" for ev, _, _ in fake_io.emitted)
            fake_io.emitted.clear()
            fake_io.handlers["/lesson:board_action"]({"lesson_id": lesson_id, "action": "update", "strokes": [{"id": "st1"}]})
            assert any(ev == "whiteboard_error" for ev, _, _ in fake_io.emitted)
    finally:
        _clear_socket_state(lesson_id)


def test_client_source_invariants_phase1():
    board_js = (ROOT / "static/js/trainer-os/04-board-and-init.js").read_text(encoding="utf-8")
    sync_js = (ROOT / "static/canvas-overlay/modules/06-lifecycle-and-sync.js").read_text(encoding="utf-8")
    tools_js = (ROOT / "static/canvas-overlay/modules/04-tools-and-input.js").read_text(encoding="utf-8")
    header_html = (ROOT / "templates/sandbox/partials/trainer_os/header.html").read_text(encoding="utf-8")
    css_v2 = (ROOT / "static/css/lesson-os-v2.css").read_text(encoding="utf-8")

    # Pending stroke commits merged in setAllStrokes
    assert "pendingCommitsProvider" in sync_js
    assert "pendingBoardStrokeCommits" in sync_js
    # Sliding window batch commits
    assert "board_strokes_batch" in board_js
    assert "MAX_IN_FLIGHT = 5" in board_js
    # Camera soft-pause & unified zoom [0.2, 4.0]
    assert "if (state.role === 'teacher' || state.canPresent || trainerOsConfig.is_studio_teacher || trainerOsConfig.room_role === 'teacher') return;" in board_js
    assert "const scale = Math.min(4.0, Math.max(0.2" in board_js
    # Ephemeral transform & soft-lock wired
    assert "board_object_transform" in board_js
    assert "board_object_lock" in board_js
    assert "syncSelectedTransform();" in tools_js
    # Desktop focus suggestion & code_sync preserved
    assert "boo-focus-suggestion-banner" in board_js
    assert "code_sync: studentCodeEnabled ? true : (ctrl.code_sync !== false)" in board_js
    # All 6 synced windows present in control panel
    for win_id in ("code-window", "task-window", "terminal-window", "notes-window", "theory-window", "files-window"):
        assert f'data-window-id="{win_id}"' in header_html
    # Popover z-index above page bar
    assert "z-index: 1250;" in css_v2


def test_phase2_lightweight_live_stroke_end_without_full_points():
    lesson_id = 99009
    _clear_socket_state(lesson_id)
    fake_io, state, ctrl, fake_auth, fake_control, set_ctrl, cur_user, req, sess, g_proxy = _make_harness(lesson_id)
    try:
        state["user"] = FakeUser(1, "teacher", "Преподаватель")
        state["sid"] = "sid-teacher"
        lesson_socket._lesson_presence[lesson_id] = {
            1: {"user_id": 1, "role": "teacher", "name": "Преподаватель", "sid": "sid-teacher"},
        }
        with (
            patch("flask_login.current_user", cur_user),
            patch("flask.request", req),
            patch("flask.session", sess),
            patch("flask.g", g_proxy),
            patch.object(lesson_socket, "_get_lesson_auth", fake_auth),
            patch.object(lesson_socket, "_room_control", fake_control),
            patch.object(lesson_socket, "_load_board_page_ids", return_value={"page_1"}),
            patch.object(lesson_socket, "_lesson_is_completed", return_value=False),
        ):
            lesson_socket.register_lesson_socket(fake_io)
            live = fake_io.handlers["/lesson:whiteboard_live_stroke"]
            live({
                "lesson_id": lesson_id, "stroke_id": "ls_1", "page_id": "page_1",
                "phase": "start", "seq": 1, "points": [{"x": 10, "y": 10}],
                "style": {"color": "#4f46e5", "size": 4, "opacity": 1},
            })
            live({
                "lesson_id": lesson_id, "stroke_id": "ls_1", "page_id": "page_1",
                "phase": "move", "seq": 2, "points": [{"x": i, "y": i} for i in range(11, 51)],
                "style": {"color": "#4f46e5", "size": 4, "opacity": 1},
            })
            fake_io.emitted.clear()
            # Light end: only tail_points, no stroke.points duplication!
            live({
                "lesson_id": lesson_id, "stroke_id": "ls_1", "page_id": "page_1",
                "phase": "end", "seq": 3, "tail_points": [{"x": 51, "y": 51}, {"x": 52, "y": 52}],
                "style": {"color": "#4f46e5", "size": 4, "opacity": 1},
            })
            end_events = [p for ev, p, _ in fake_io.emitted if ev == "whiteboard_live_stroke"]
            assert len(end_events) == 1
            ev_payload = end_events[0]
            assert ev_payload["phase"] == "end"
            assert ev_payload["stroke"] is None
            assert len(ev_payload["tail_points"]) == 2
            import json as _json
            assert len(_json.dumps(ev_payload, ensure_ascii=False)) < 2048
    finally:
        _clear_socket_state(lesson_id)


def test_phase2_relative_window_coords_and_resize_seq_drag_id():
    lesson_id = 99010
    _clear_socket_state(lesson_id)
    fake_io, state, ctrl, fake_auth, fake_control, set_ctrl, cur_user, req, sess, g_proxy = _make_harness(
        lesson_id, control={"windows_mode": "teacher", "windows_sync": True, "window_positions_sync": True}
    )
    try:
        lesson_socket._lesson_presence[lesson_id] = {
            1: {"user_id": 1, "role": "teacher", "name": "Преподаватель", "sid": "sid-teacher"},
        }
        with (
            patch("flask_login.current_user", cur_user),
            patch("flask.request", req),
            patch("flask.session", sess),
            patch("flask.g", g_proxy),
            patch.object(lesson_socket, "_get_lesson_auth", fake_auth),
            patch.object(lesson_socket, "_room_control", fake_control),
            patch.object(lesson_socket, "_save_room_ui_state"),
            patch.object(lesson_socket, "_resolve_user_presence_info", return_value={"name": "Teacher", "school_class": None}),
        ):
            lesson_socket.register_lesson_socket(fake_io)
            ui = fake_io.handlers["/lesson:lesson_room_ui"]
            ui({
                "lesson_id": lesson_id, "kind": "window_layout", "window_id": "code-window",
                "phase": "resize", "transient": True, "drag_id": "r_123", "seq": 7,
                "left": 100, "top": 80, "width": 640, "height": 420,
                "rx": 0.1, "ry": 1.5, "rw": 0.5, "rh": -0.2,
            })
            ev = [p for e, p, _ in fake_io.emitted if e == "lesson_room_ui"][0]
            assert ev["phase"] == "resize"
            assert ev["drag_id"] == "r_123"
            assert ev["seq"] == 7
            assert ev["rx"] == 0.1
            assert ev["ry"] == 1.0  # clamped to [0..1]
            assert ev["rw"] == 0.5
            assert ev["rh"] == 0.0  # clamped to [0..1]
    finally:
        _clear_socket_state(lesson_id)


def test_phase2_exponential_lerp_convergence_and_netsim_js():
    import subprocess, json as _json
    script = r"""
const assert = require('assert');
// 1. Exponential lerp convergence invariant across 60Hz and 165Hz, snaps cleanly to 0 CPU
function simulate(hz) {
  let cur = 0; const target = 500; const dt = Math.min(0.05, 1 / hz);
  const lambda = 18;
  let steps = 0;
  while (steps < hz * 2) {
    steps++;
    const diff = target - cur;
    if (Math.abs(diff) < 0.35) { cur = target; break; }
    cur += diff * (1 - Math.exp(-lambda * dt));
  }
  return { cur, elapsed: steps / hz };
}
const s60 = simulate(60);
const s165 = simulate(165);
assert.strictEqual(s60.cur, 500);
assert.strictEqual(s165.cur, 500);
assert.ok(Math.abs(s60.elapsed - s165.elapsed) < 0.08, `drift: ${s60.elapsed} vs ${s165.elapsed}`);

// 2. Source checks for Phase 2 invariants (BooNetSim hidden from non-admins, legacy object_drag removed, light end)
const fs = require('fs');
const header = fs.readFileSync('templates/sandbox/partials/trainer_os/header.html', 'utf8');
const board = fs.readFileSync('static/js/trainer-os/04-board-and-init.js', 'utf8');
assert.ok(header.includes('is_admin') && header.includes('is_creator') && header.includes('control-netsim-presets'));
assert.ok(board.includes('window.BooNetSim ='));
assert.ok(!board.includes("payload.action === 'object_drag'"));
assert.ok(!board.includes("payload.action === 'object_resize'"));
assert.ok(board.includes('tail_points: tailPoints'));
assert.ok(board.includes('translate3d('));
assert.ok(board.includes('stopRemoteCameraAnimation'));
console.log('PHASE2_VM_OK');
"""
    res = subprocess.run(["node", "-e", script], cwd=str(ROOT), capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"stderr={res.stderr} stdout={res.stdout}"
    assert "PHASE2_VM_OK" in res.stdout


def test_phase3_multiclient_stress_delta_reconnect_and_op_id_dedupe():
    lesson_id = 99011
    _clear_socket_state(lesson_id)
    fake_io, state, ctrl, fake_auth, fake_control, set_ctrl, cur_user, req, sess, g_proxy = _make_harness(lesson_id)
    try:
        cached_strokes: dict[str, dict] = {}
        lesson_socket._lesson_presence[lesson_id] = {
            1: {"user_id": 1, "role": "teacher", "name": "Преподаватель", "sid": "sid-teacher"},
            2: {"user_id": 2, "role": "student", "name": "Ученик", "sid": "sid-student"},
        }
        rev_box = {"rev": 0}

        def fake_commit(_lid, sid, stroke):
            rev_box["rev"] += 1
            stroke["revision"] = rev_box["rev"]
            cached_strokes[sid] = stroke
            lesson_socket._lesson_board_cache_revisions[_lid] = rev_box["rev"]
            return rev_box["rev"]

        fake_board = SimpleNamespace(
            id=1,
            document_state={"pages": [{"id": "page_1", "objects": []}], "active_page_id": "page_1", "presentation": {"control": ctrl}},
        )
        from contextlib import ExitStack
        with ExitStack() as stack:
            for cm in (
                patch("flask_login.current_user", cur_user),
                patch("flask.request", req),
                patch("flask.session", sess),
                patch("flask.g", g_proxy),
                patch("app.runtime_state.get_redis_client", return_value=None),
                patch("app.runtime_state.is_distributed_runtime_healthy", return_value=True),
                patch.object(lesson_socket, "_get_lesson_auth", fake_auth),
                patch.object(lesson_socket, "_room_control", fake_control),
                patch.object(lesson_socket, "_load_cached_board_strokes", side_effect=lambda _lid: cached_strokes),
                patch.object(lesson_socket, "_load_cached_board_pages", return_value=[{"id": "page_1", "title": "1", "background": "dots"}]),
                patch.object(lesson_socket, "_load_cached_board_active_page", return_value="page_1"),
                patch.object(lesson_socket, "_load_cached_code_state", return_value=None),
                patch.object(lesson_socket, "_is_stroke_tombstoned", return_value=False),
                patch.object(lesson_socket, "_commit_board_stroke_to_redis", side_effect=fake_commit),
                patch.object(lesson_socket, "_schedule_persist_cached_board_strokes"),
                patch.object(lesson_socket, "_resolve_user_presence_info", return_value={"name": "User", "school_class": None}),
                patch.object(lesson_socket, "is_user_banned_from_lesson", return_value=False),
                patch.object(lesson_socket, "_get_all_room_ui", return_value=[]),
                patch("flask_socketio.join_room"),
                patch("app.lessons.whiteboard_service.get_or_create_board", return_value=fake_board),
                patch("app.lessons.whiteboard_service.board_payload", return_value={"document": fake_board.document_state, "version": 1}),
            ):
                stack.enter_context(cm)
            lesson_socket.register_lesson_socket(fake_io)
            batch_fn = fake_io.handlers["/lesson:board_strokes_batch"]
            stroke_fn = fake_io.handlers["/lesson:board_stroke"]
            join_fn = fake_io.handlers["/lesson:whiteboard_join"]

            # Teacher sends 50 strokes in 5 batches of 10
            for b in range(5):
                items = [
                    {
                        "client_stroke_id": f"cs_{b}_{i}",
                        "op_id": f"op_{b}_{i}",
                        "stroke": {"id": f"s_{b}_{i}", "page_id": "page_1", "points": [{"x": i, "y": b}]},
                    }
                    for i in range(10)
                ]
                batch_fn({"lesson_id": lesson_id, "items": items})
            assert len(cached_strokes) == 50
            assert rev_box["rev"] == 50

            # Duplicate replay of op_0_0 does NOT increment revision or duplicate stroke
            fake_io.emitted.clear()
            stroke_fn({
                "lesson_id": lesson_id,
                "client_stroke_id": "cs_0_0",
                "op_id": "op_0_0",
                "stroke": {"id": "s_0_0", "page_id": "page_1", "points": [{"x": 0, "y": 0}]},
            })
            assert rev_box["rev"] == 50
            acks = [p for ev, p, _ in fake_io.emitted if ev == "board_ack"]
            assert len(acks) == 1 and acks[0]["status"] == "duplicate"

            # Student reconnects after falling behind at revision 35 -> receives exact 15 delta ops
            state["user"] = FakeUser(2, "student", "Ученик")
            state["sid"] = "sid-student"
            fake_io.emitted.clear()
            join_fn({"lesson_id": lesson_id, "page_id": "page_1", "last_board_revision": 35})
            deltas = [p for ev, p, _ in fake_io.emitted if ev == "board_delta_sync"]
            assert len(deltas) == 1
            assert len(deltas[0]["ops"]) == 15
            assert deltas[0]["current_revision"] == 50
    finally:
        _clear_socket_state(lesson_id)


def test_phase3_revision_monotonicity_after_restart_and_graceful_flush():
    lesson_id = 99012
    _clear_socket_state(lesson_id)
    try:
        # Simulate cold start / restart where Redis & memory cache are empty, DB has rev=120
        class FakeRedis:
            def __init__(self):
                self.store = {}
            def exists(self, k):
                return k in self.store
            def get(self, k):
                return self.store.get(k)
            def set(self, k, v, nx=False):
                if nx and k in self.store:
                    return False
                self.store[k] = str(v)
                return True
            def incr(self, k):
                self.store[k] = str(int(self.store.get(k, "0")) + 1)
                return int(self.store[k])

        fake_redis = FakeRedis()
        with (
            patch("app.runtime_state.get_redis_client", return_value=fake_redis),
            patch.object(lesson_socket, "_get_db_board_revision", return_value=120),
        ):
            assert lesson_socket._current_board_revision(lesson_id) == 120
            r1 = lesson_socket._next_board_revision(lesson_id)
            r2 = lesson_socket._next_board_revision(lesson_id)
            assert r1 == 121
            assert r2 == 122
            # Second nx=True set cannot move revision backwards!
            assert fake_redis.set(lesson_socket._board_revision_key(lesson_id), 120, nx=True) is False
            assert lesson_socket._current_board_revision(lesson_id) == 122

        # Graceful flush cancels pending timer and persists immediately
        class FakeTimer:
            def __init__(self):
                self.cancelled = False
            def cancel(self):
                self.cancelled = True

        ft = FakeTimer()
        lesson_socket._lesson_persist_timers[lesson_id] = ft
        with (
            patch.object(lesson_socket, "_sync_cached_board_to_redis") as mock_sync,
            patch.object(lesson_socket, "_persist_cached_board_strokes") as mock_persist,
            patch.dict("os.environ", {"ENVIRONMENT": "testing", "A05_BOARD_PERSIST_USE_CELERY": "0"}),
        ):
            flushed = lesson_socket.flush_all_pending_board_persists()
        assert flushed == [lesson_id]
        assert ft.cancelled is True
        mock_sync.assert_called_once_with(lesson_id)
        mock_persist.assert_called_once_with(lesson_id)
        assert lesson_id not in lesson_socket._lesson_persist_timers
    finally:
        lesson_socket._lesson_persist_timers.pop(lesson_id, None)
        _clear_socket_state(lesson_id)


def test_phase3_read_your_writes_on_fast_f5_filters_teacher_layer():
    from app import create_app
    from flask_login import login_user

    lesson_id = 99013
    _clear_socket_state(lesson_id)
    app = create_app()
    fake_student = SimpleNamespace(
        id=2, role="student", is_authenticated=True, is_active=True, is_anonymous=False,
        get_id=lambda: "2", is_student=lambda: True, is_parent=lambda: False,
        is_admin=lambda: False, is_creator=lambda: False,
    )
    fake_board = SimpleNamespace(
        id=1,
        document_version=5,
        document_state={
            "pages": [{"id": "page_1", "title": "1", "order": 0, "objects": []}],
            "active_page_id": "page_1",
            "presentation": {"control": {}},
        },
    )
    cached_strokes = {
        "pub_1": {"id": "pub_1", "page_id": "page_1", "type": "pen", "layer": "student", "points": [{"x": 1, "y": 1}, {"x": 20, "y": 20}]},
        "priv_1": {"id": "priv_1", "page_id": "page_1", "type": "pen", "layer": "teacher", "points": [{"x": 2, "y": 2}, {"x": 30, "y": 30}]},
    }
    cached_pages = [{"id": "page_1", "title": "1", "background": "dots"}]

    with app.test_request_context(f"/lesson/{lesson_id}/whiteboard"):
        with (
            patch("flask_login.utils._get_user", return_value=fake_student),
            patch("app.lessons.routes._whiteboard_access", return_value=(SimpleNamespace(id=lesson_id), "student")),
            patch("app.lessons.routes.get_or_create_board", return_value=fake_board),
            patch("app.lessons.routes.board_payload", return_value={
                "version": 5,
                "document": {
                    "pages": [{"id": "page_1", "title": "1", "order": 0, "objects": []}],
                    "active_page_id": "page_1",
                    "presentation": {"control": {}},
                },
            }),
            patch.object(lesson_socket, "_current_board_revision", return_value=9),
            patch.object(lesson_socket, "_load_cached_board_data", return_value=(cached_strokes, cached_pages, "page_1")),
            patch.object(lesson_socket, "_load_cached_board_strokes", return_value=cached_strokes),
        ):
            from app.lessons.routes import lesson_whiteboard_get
            resp = lesson_whiteboard_get.__wrapped__(lesson_id)
            data = resp.get_json()
            assert data["version"] == 9
            obj_ids = {o["id"] for o in data["document"]["pages"][0]["objects"]}
            assert "pub_1" in obj_ids
            assert "priv_1" not in obj_ids


