"""End-to-end 2-client stress verification for BooStudy lesson sync (v3.8.0)."""
from __future__ import annotations

from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

from app.lessons import lesson_socket
from app.lessons.whiteboard_service import normalize_control


class _FakeIO:
    async_mode = "threading"

    def __init__(self) -> None:
        self.handlers: dict[str, object] = {}
        self.emitted: list[tuple[str, dict, dict]] = []

    def on(self, event: str, namespace: str = "/"):
        def _dec(fn):
            self.handlers[f"{namespace}:{event}"] = fn
            return fn
        return _dec

    def emit(self, event: str, payload: dict, **kwargs):
        self.emitted.append((event, payload, kwargs))


class _FakeUser:
    def __init__(self, uid: int, role: str, name: str) -> None:
        self.id = uid
        self._role = role
        self.username = name
        self.is_authenticated = True

    def is_student(self) -> bool:
        return self._role == "student"

    def is_parent(self) -> bool:
        return self._role == "parent"


class _FakeRedis:
    def __init__(self) -> None:
        self.kv: dict[str, str] = {}
        self.hashes: dict[str, dict[str, str]] = {}
        self.lists: dict[str, list[str]] = {}

    def exists(self, key: str) -> bool:
        return key in self.kv or key in self.hashes or key in self.lists

    def get(self, key: str):
        return self.kv.get(key)

    def set(self, key: str, value, nx: bool = False):
        if nx and key in self.kv:
            return False
        self.kv[key] = str(value)
        return True

    def incr(self, key: str) -> int:
        nxt = int(self.kv.get(key, "0")) + 1
        self.kv[key] = str(nxt)
        return nxt

    def eval(self, script: str, numkeys: int, *args):
        if "SETEX" in script and numkeys == 1:
            key = args[0]
            tgt = int(args[1])
            cur = int(self.kv.get(key, "0"))
            if tgt > cur:
                self.kv[key] = str(tgt)
                return tgt
            return cur
        raise NotImplementedError(script)


def _reset(lid: int) -> None:
    for d in (
        lesson_socket._lesson_presence,
        lesson_socket._lesson_object_locks,
        lesson_socket._lesson_board_op_log,
        lesson_socket._lesson_board_op_ids,
        lesson_socket._lesson_board_op_id_order,
        lesson_socket._lesson_camera_state,
        lesson_socket._lesson_control_cache,
        lesson_socket._lesson_board_strokes,
        lesson_socket._lesson_board_tombstones,
        lesson_socket._lesson_board_pages,
        lesson_socket._lesson_board_active_page,
        lesson_socket._lesson_board_cache_revisions,
        lesson_socket._lesson_persist_timers,
    ):
        d.pop(lid, None)


def _env(lid: int, control: dict | None = None):
    io = _FakeIO()
    teacher = _FakeUser(1, "teacher", "Преподаватель")
    student = _FakeUser(2, "student", "Ученик")
    ctx = {"user": teacher, "sid": "sid-t"}
    ctrl = normalize_control(control or {})

    class _CurUser:
        def __getattr__(self, name):
            return getattr(ctx["user"], name)

    class _Req:
        @property
        def sid(self):
            return ctx["sid"]

    class _Sess:
        def get(self, key, default=None):
            return str(ctx["user"].id) if key == "_user_id" else default

    class _G:
        _login_user = None
        def pop(self, key, default=None):
            return default

    def auth(lesson_id):
        return SimpleNamespace(id=lesson_id), ctx["user"]._role

    return io, teacher, student, ctx, ctrl, auth, _CurUser(), _Req(), _Sess(), _G()


def test_scenario_1_100_strokes_overlap_retries_disconnect_and_delta_sync():
    lid = 98001
    _reset(lid)
    io, teacher, student, ctx, ctrl, auth, cur, req, sess, g = _env(lid)
    strokes_db: dict[str, dict] = {}
    rev_box = {"rev": 0}
    fake_board = SimpleNamespace(id=1, document_state={"pages": [{"id": "page_1", "objects": []}], "active_page_id": "page_1", "presentation": {"control": ctrl}})

    def commit(_lid, sid, stroke):
        rev_box["rev"] += 1
        stroke["revision"] = rev_box["rev"]
        strokes_db[sid] = stroke
        lesson_socket._lesson_board_cache_revisions[_lid] = rev_box["rev"]
        return rev_box["rev"]

    try:
        with ExitStack() as st:
            for cm in (
                patch("flask_login.current_user", cur),
                patch("flask.request", req),
                patch("flask.session", sess),
                patch("flask.g", g),
                patch("app.runtime_state.get_redis_client", return_value=None),
                patch("app.runtime_state.is_distributed_runtime_healthy", return_value=True),
                patch.object(lesson_socket, "_get_lesson_auth", auth),
                patch.object(lesson_socket, "_room_control", side_effect=lambda _l: dict(ctrl)),
                patch.object(lesson_socket, "_load_cached_board_strokes", side_effect=lambda _l: strokes_db),
                patch.object(lesson_socket, "_load_cached_board_pages", return_value=[{"id": "page_1", "title": "1", "background": "dots"}]),
                patch.object(lesson_socket, "_load_cached_board_active_page", return_value="page_1"),
                patch.object(lesson_socket, "_load_cached_code_state", return_value=None),
                patch.object(lesson_socket, "_is_stroke_tombstoned", return_value=False),
                patch.object(lesson_socket, "_commit_board_stroke_to_redis", side_effect=commit),
                patch.object(lesson_socket, "_schedule_persist_cached_board_strokes"),
                patch.object(lesson_socket, "_resolve_user_presence_info", return_value={"name": "U", "school_class": None}),
                patch.object(lesson_socket, "is_user_banned_from_lesson", return_value=False),
                patch.object(lesson_socket, "_get_all_room_ui", return_value=[]),
                patch("flask_socketio.join_room"),
                patch("app.lessons.whiteboard_service.get_or_create_board", return_value=fake_board),
                patch("app.lessons.whiteboard_service.board_payload", return_value={"document": fake_board.document_state, "version": 1}),
            ):
                st.enter_context(cm)
            lesson_socket.register_lesson_socket(io)
            lesson_socket._lesson_presence[lid] = {
                1: {"user_id": 1, "role": "teacher", "name": "T", "sid": "sid-t"},
                2: {"user_id": 2, "role": "student", "name": "S", "sid": "sid-s"},
            }
            batch = io.handlers["/lesson:board_strokes_batch"]
            join = io.handlers["/lesson:whiteboard_join"]

            # 40 teacher + 40 student strokes with overlapping batches
            for i in range(4):
                ctx["user"], ctx["sid"] = teacher, "sid-t"
                batch({"lesson_id": lid, "items": [
                    {"client_stroke_id": f"t_{i}_{j}", "op_id": f"op_t_{i}_{j}", "stroke": {"id": f"t_{i}_{j}", "page_id": "page_1", "points": [{"x": j, "y": i}]}}
                    for j in range(10)
                ]})
                ctx["user"], ctx["sid"] = student, "sid-s"
                batch({"lesson_id": lid, "items": [
                    {"client_stroke_id": f"s_{i}_{j}", "op_id": f"op_s_{i}_{j}", "stroke": {"id": f"s_{i}_{j}", "page_id": "page_1", "points": [{"x": j, "y": i}]}}
                    for j in range(10)
                ]})
            assert len(strokes_db) == 80
            assert rev_box["rev"] == 80

            # Retry duplicate batch -> 0 new strokes, rev stays 80
            batch({"lesson_id": lid, "items": [
                {"client_stroke_id": "s_0_0", "op_id": "op_s_0_0", "stroke": {"id": "s_0_0", "page_id": "page_1", "points": [{"x": 0, "y": 0}]}}
            ]})
            assert rev_box["rev"] == 80

            # Student disconnects; teacher draws 20 more strokes (81..100)
            ctx["user"], ctx["sid"] = teacher, "sid-t"
            batch({"lesson_id": lid, "items": [
                {"client_stroke_id": f"t_4_{j}", "op_id": f"op_t_4_{j}", "stroke": {"id": f"t_4_{j}", "page_id": "page_1", "points": [{"x": j, "y": 4}]}}
                for j in range(20)
            ]})
            assert len(strokes_db) == 100
            assert rev_box["rev"] == 100

            # Student reconnects at rev=80 -> exact 20 delta ops
            ctx["user"], ctx["sid"] = student, "sid-s"
            io.emitted.clear()
            join({"lesson_id": lid, "page_id": "page_1", "last_board_revision": 80})
            deltas = [p for ev, p, _ in io.emitted if ev == "board_delta_sync"]
            assert len(deltas) == 1
            assert len(deltas[0]["ops"]) == 20
            assert deltas[0]["current_revision"] == 100

            # Edge case: client claims last_board_revision > server_rev -> falls back to board_snapshot
            io.emitted.clear()
            join({"lesson_id": lid, "page_id": "page_1", "last_board_revision": 999})
            assert any(ev == "board_snapshot" for ev, _, _ in io.emitted)
    finally:
        _reset(lid)


def test_scenario_2_instant_f5_before_celery_flush_reads_fresh_stroke_and_photo():
    from app import create_app

    lid = 98002
    _reset(lid)
    app = create_app()
    fake_teacher = SimpleNamespace(
        id=1, role="teacher", is_authenticated=True, is_active=True, is_anonymous=False,
        get_id=lambda: "1", is_student=lambda: False, is_parent=lambda: False,
        is_admin=lambda: False, is_creator=lambda: False,
    )
    stale_pg_board = SimpleNamespace(
        id=1,
        document_version=10,
        document_state={"pages": [{"id": "page_1", "title": "1", "order": 0, "objects": []}], "active_page_id": "page_1", "presentation": {"control": {}}},
    )
    # Unflushed Redis cache holds new stroke + moved photo (at x=320, y=240)
    cached_strokes = {
        "st_fresh": {"id": "st_fresh", "page_id": "page_1", "type": "pen", "layer": "student", "points": [{"x": 1, "y": 1}, {"x": 50, "y": 50}]},
        "img_moved": {"id": "img_moved", "page_id": "page_1", "type": "image", "src": "data:image/png;base64,AA", "obj_version": 3, "points": [{"x": 320, "y": 240}, {"x": 520, "y": 390}]},
    }
    try:
        with app.test_request_context(f"/lesson/{lid}/whiteboard"):
            with ExitStack() as st:
                for cm in (
                    patch("flask_login.utils._get_user", return_value=fake_teacher),
                    patch("app.lessons.routes._whiteboard_access", return_value=(SimpleNamespace(id=lid), "teacher")),
                    patch("app.lessons.routes.get_or_create_board", return_value=stale_pg_board),
                    patch("app.lessons.routes.board_payload", return_value={"version": 10, "document": stale_pg_board.document_state}),
                    patch.object(lesson_socket, "_current_board_revision", return_value=14),
                    patch.object(lesson_socket, "_load_cached_board_data", return_value=(cached_strokes, [{"id": "page_1", "title": "1", "background": "dots"}], "page_1")),
                ):
                    st.enter_context(cm)
                from app.lessons.routes import lesson_whiteboard_get
                body = lesson_whiteboard_get.__wrapped__(lid).get_json()
                assert body["server_revision"] == 14
                assert body["version"] == 14
                objs = {o["id"]: o for o in body["document"]["pages"][0]["objects"]}
                assert "st_fresh" in objs
                assert "img_moved" in objs
                assert objs["img_moved"]["x"] == 320
    finally:
        _reset(lid)


def test_scenario_3_socketio_restart_preserves_redis_revision():
    lid = 98003
    _reset(lid)
    fake_redis = _FakeRedis()
    fake_redis.kv[lesson_socket._board_revision_key(lid)] = "77"
    try:
        with (
            patch("app.runtime_state.get_redis_client", return_value=fake_redis),
            patch.object(lesson_socket, "_get_db_board_revision", return_value=40),
        ):
            # Simulate RAM wipe on restart
            lesson_socket._lesson_board_strokes.clear()
            lesson_socket._lesson_board_cache_revisions.clear()
            assert lesson_socket._current_board_revision(lid) == 77
            assert lesson_socket._next_board_revision(lid) == 78
            # HTTP mutation sync advances revision monotonically
            assert lesson_socket._advance_board_revision_to(lid, 50) == 78
            assert lesson_socket._advance_board_revision_to(lid, 95) == 95
    finally:
        _reset(lid)


def test_scenario_4_soft_lock_fight_and_disconnect_releases_lock():
    lid = 98004
    _reset(lid)
    io, teacher, student, ctx, ctrl, auth, cur, req, sess, g = _env(lid)
    try:
        with ExitStack() as st:
            for cm in (
                patch("flask_login.current_user", cur),
                patch("flask.request", req),
                patch("flask.session", sess),
                patch("flask.g", g),
                patch("app.runtime_state.is_distributed_runtime_healthy", return_value=True),
                patch.object(lesson_socket, "_get_lesson_auth", auth),
                patch.object(lesson_socket, "_room_control", side_effect=lambda _l: dict(ctrl)),
                patch.object(lesson_socket, "_load_cached_board_strokes", return_value={"img_1": {"id": "img_1", "page_id": "page_1", "points": [{"x": 0, "y": 0}]}}),
                patch.object(lesson_socket, "_is_stroke_tombstoned", return_value=False),
                patch.object(lesson_socket, "_unregister_user_presence", return_value=([], False)),
                patch.object(lesson_socket, "_presence_payload", return_value={"presence": []}),
            ):
                st.enter_context(cm)
            lesson_socket.register_lesson_socket(io)
            lesson_socket._lesson_presence[lid] = {
                1: {"user_id": 1, "role": "teacher", "name": "T", "sid": "sid-t"},
                2: {"user_id": 2, "role": "student", "name": "S", "sid": "sid-s"},
            }
            lock_fn = io.handlers["/lesson:board_object_lock"]
            action_fn = io.handlers["/lesson:board_action"]
            disc_fn = io.handlers["/lesson:disconnect"]

            # Teacher grabs lock
            ctx["user"], ctx["sid"] = teacher, "sid-t"
            lock_fn({"lesson_id": lid, "page_id": "page_1", "ids": ["img_1"], "drag_id": "dt"})
            # Student denied lock + update rejected
            ctx["user"], ctx["sid"] = student, "sid-s"
            io.emitted.clear()
            lock_fn({"lesson_id": lid, "page_id": "page_1", "ids": ["img_1"], "drag_id": "ds"})
            assert any(ev == "board_object_lock_denied" for ev, _, _ in io.emitted)
            io.emitted.clear()
            action_fn({"lesson_id": lid, "action": "update", "strokes": [{"id": "img_1", "points": [{"x": 99, "y": 99}]}]})
            assert any(ev == "board_object_lock_denied" for ev, _, _ in io.emitted)

            # Teacher suddenly disconnects -> lock released & unlocked broadcast
            ctx["user"], ctx["sid"] = teacher, "sid-t"
            io.emitted.clear()
            disc_fn()
            assert any(ev == "board_object_unlock" and "img_1" in p.get("ids", []) for ev, p, _ in io.emitted)

            # Student now successfully acquires lock
            ctx["user"], ctx["sid"] = student, "sid-s"
            io.emitted.clear()
            lock_fn({"lesson_id": lid, "page_id": "page_1", "ids": ["img_1"], "drag_id": "ds2"})
            assert any(ev == "board_object_lock" and "img_1" in p.get("ids", []) for ev, p, _ in io.emitted)
    finally:
        _reset(lid)


def test_scenario_5_and_6_camera_windows_permissions_and_code_sync():
    lid = 98005
    _reset(lid)
    io, teacher, student, ctx, ctrl, auth, cur, req, sess, g = _env(lid)
    try:
        with ExitStack() as st:
            for cm in (
                patch("flask_login.current_user", cur),
                patch("flask.request", req),
                patch("flask.session", sess),
                patch("flask.g", g),
                patch("app.runtime_state.is_distributed_runtime_healthy", return_value=True),
                patch("app.lessons.routes._whiteboard_access", auth),
                patch.object(lesson_socket, "_get_lesson_auth", auth),
                patch.object(lesson_socket, "_room_control", side_effect=lambda _l: dict(ctrl)),
                patch.object(lesson_socket, "_save_room_ui_state"),
                patch.object(lesson_socket, "_resolve_user_presence_info", return_value={"name": "U", "school_class": None}),
            ):
                st.enter_context(cm)
            lesson_socket.register_lesson_socket(io)
            lesson_socket._lesson_presence[lid] = {
                1: {"user_id": 1, "role": "teacher", "name": "T", "sid": "sid-t"},
                2: {"user_id": 2, "role": "student", "name": "S", "sid": "sid-s"},
            }
            # Camera fight: student ignored, teacher zoom clamped [0.2, 4.0]
            ctx["user"], ctx["sid"] = student, "sid-s"
            io.handlers["/lesson:whiteboard_live_camera"]({"lesson_id": lid, "seq": 1, "camera": {"pan_x": 500, "pan_y": 500, "scale": 2.0}})
            assert lid not in lesson_socket._lesson_camera_state
            ctx["user"], ctx["sid"] = teacher, "sid-t"
            io.handlers["/lesson:whiteboard_live_camera"]({"lesson_id": lid, "seq": 2, "camera": {"pan_x": 10, "pan_y": 20, "scale": 10.0}})
            assert lesson_socket._lesson_camera_state[lid]["camera"]["scale"] == 4.0

            # student_editing=False blocks stroke, action AND lock on server
            ctrl["student_editing"] = False
            ctx["user"], ctx["sid"] = student, "sid-s"
            io.emitted.clear()
            io.handlers["/lesson:board_stroke"]({"lesson_id": lid, "stroke": {"id": "s1", "points": []}})
            assert any(ev == "whiteboard_error" for ev, _, _ in io.emitted)
            io.emitted.clear()
            io.handlers["/lesson:board_object_lock"]({"lesson_id": lid, "ids": ["img_1"], "drag_id": "d1"})
            assert any(ev == "board_object_lock_denied" for ev, _, _ in io.emitted)

            # Relative window coordinates 1920x1080 -> 1280x720 preserved in [0..1]
            ctx["user"], ctx["sid"] = teacher, "sid-t"
            ctrl["windows_mode"] = "teacher"
            ctrl["windows_sync"] = True
            ctrl["window_positions_sync"] = True
            io.emitted.clear()
            io.handlers["/lesson:lesson_room_ui"]({
                "lesson_id": lid, "kind": "window_layout", "window_id": "code-window",
                "phase": "commit", "left": 960, "top": 270, "width": 640, "height": 540,
                "rx": 0.5, "ry": 0.25, "rw": 0.3333, "rh": 0.5,
            })
            ui_ev = [p for ev, p, _ in io.emitted if ev == "lesson_room_ui"][0]
            assert ui_ev["rx"] == 0.5 and ui_ev["ry"] == 0.25
            assert ui_ev["rw"] == 0.3333 and ui_ev["rh"] == 0.5

            # Ephemeral code cursor & line ping allowed for teacher with code_sync=True
            ctrl["code_sync"] = True
            io.emitted.clear()
            io.handlers["/lesson:lesson_code_line_ping"]({"lesson_id": lid, "page_id": "page_1", "file_name": "main.py", "line": 7})
            assert any(ev == "lesson_code_line_ping" for ev, _, _ in io.emitted)
    finally:
        _reset(lid)
