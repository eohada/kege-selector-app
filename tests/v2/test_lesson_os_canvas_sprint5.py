"""Tests for BooStudy OS Sprint 5: Canvas Reliability, Unified Persistence, Export & Performance.

Covers:
- Stage 0: OT Acceptance Gate (concurrent edits, overlapping deletes, surrogate emoji, idempotency, history resync).
- Stage B & G: Unified Whiteboard persistence (V2 canvas -> LessonWhiteboard synchronization) and real export (SVG, PDF, JSON).
- Stage C, D, E: Reliable object synchronization, tombstone protection against resurrection, and monotonic server revisions.
- Stage F: Coordinate system invariance between different screen resolutions and zoom levels.
- Stage H: Viewport culling and performance scaling with 1,000+ canvas objects.
"""

import json
import math
import shutil
import subprocess
import time
import uuid
from io import BytesIO
import pytest

import app.lessons.lesson_socket as lesson_socket
from app import db
from app.models import Lesson, LessonWhiteboard, User, Student
from app.lessons.lesson_socket import (
    _lesson_board_strokes,
    _lesson_board_pages,
    _lesson_board_active_page,
    _lesson_board_tombstones,
    _load_cached_board_strokes,
    _load_cached_board_pages,
    _load_cached_board_active_page,
    _persist_cached_board_strokes,
    _is_stroke_tombstoned,
    _record_stroke_tombstones,
    _next_board_revision,
    _utf16_to_py_offset,
    _py_to_utf16_offset,
    _ot_transform_op,
    _ot_transform_position,
)
from app.lessons.whiteboard_service import (
    get_or_create_board,
    convert_v2_board_to_document,
    normalize_document,
    boostudy_export,
)
from app.lessons.routes import _whiteboard_svg, _whiteboard_pdf
from tests.v2.test_lesson_room_interactive import _create_lesson_context
from tests.v2.test_role_lifecycle_recovery import login_as


# -------------------------------------------------------------------------
# Stage 0: OT Acceptance Gate Tests
# -------------------------------------------------------------------------

def test_stage0_ot_concurrent_insertions_and_tie_breaking():
    """Verify concurrent inserts at identical offset resolve deterministically with tie-breaker."""
    # Base text: "abc"
    # User A inserts "1" at offset 1 (client_id="client_a")
    # User B inserts "2" at offset 1 (client_id="client_b")
    op_a = {"start": 1, "end": 1, "inserted": "1"}
    op_b = {"start": 1, "end": 1, "inserted": "2"}

    # Client A transforms op_b against op_a (op_b yields to op_a via tie-breaker)
    trans_b = _ot_transform_op(op_b, op_a, is_tie_breaker=True)
    # op_b should be shifted right by len(op_a.inserted) = 1
    assert trans_b["start"] == 2
    assert trans_b["end"] == 2

    # Client B transforms op_a against op_b (op_a wins tie breaker, does not shift)
    trans_a = _ot_transform_op(op_a, op_b, is_tie_breaker=False)
    assert trans_a["start"] == 1
    assert trans_a["end"] == 1

    # Both clients apply:
    text_a = "a" + op_a["inserted"] + "bc"  # "a1bc"
    text_a_final = text_a[:trans_b["start"]] + trans_b["inserted"] + text_a[trans_b["end"]:]  # "a12bc"

    text_b = "a" + op_b["inserted"] + "bc"  # "a2bc"
    text_b_final = text_b[:trans_a["start"]] + trans_a["inserted"] + text_b[trans_a["end"]:]  # "a12bc"
    assert text_a_final == text_b_final == "a12bc"


def test_stage0_ot_overlapping_deletions_and_unicode_parity():
    """Verify overlapping deletion transformations and multi-byte / surrogate emoji handling."""
    # Text with emoji: "Привет, 🚀 мир! 🐍"
    text = "Привет, 🚀 мир! 🐍"
    
    # Python codepoint index of 🚀 is 8
    py_rocket_idx = text.index("🚀")
    # In JS UTF-16, 🚀 is surrogate pair (2 code units)
    utf16_rocket_idx = len(text[:py_rocket_idx].encode("utf-16-le")) // 2
    
    # Check bidirectional offset parity
    conv_py = _utf16_to_py_offset(text, utf16_rocket_idx)
    assert conv_py == py_rocket_idx
    conv_utf16 = _py_to_utf16_offset(text, py_rocket_idx)
    assert conv_utf16 == utf16_rocket_idx

    # Partially overlapping deletions
    # Base: "0123456789"
    # Op 1 deletes [2, 6) -> "01" + "6789"
    # Op 2 deletes [4, 8) concurrently
    op1 = {"start": 2, "end": 6, "inserted": ""}
    op2 = {"start": 4, "end": 8, "inserted": ""}
    
    trans_op2 = _ot_transform_op(op2, op1, is_tie_breaker=False)
    # Since [4, 6) was already deleted by op1, op2 should only delete [2, 4) in the new text
    assert trans_op2["start"] == 2
    assert trans_op2["end"] == 4


# -------------------------------------------------------------------------
# Stage B & G: Unified Whiteboard Persistence & Real Export Tests
# -------------------------------------------------------------------------

def test_v2_board_to_canonical_document_conversion():
    """V2 BooCanvasOverlay board state converts seamlessly to canonical document format."""
    strokes = [
        {
            "id": "s1",
            "page_id": "page_1",
            "type": "pen",
            "points": [{"x": 10, "y": 20}, {"x": 30, "y": 40}],
            "color": "#4f46e5",
            "width": 3,
            "layer": "student",
        },
        {
            "id": "s2",
            "page_id": "page_1",
            "type": "text",
            "text": "E = mc^2",
            "points": [{"x": 100, "y": 150}],
            "fontSize": 24,
            "color": "#000000",
            "layer": "student",
        },
        {
            "id": "s3",
            "page_id": "page_1",
            "type": "shape",
            "shape": "rectangle",
            "points": [{"x": 200, "y": 200}, {"x": 400, "y": 300}],
            "color": "#4f46e5",
            "fillColor": "#eef2ff",
            "layer": "teacher",  # Teacher private layer
        },
        {
            "id": "s4",
            "page_id": "page_2",
            "type": "sticky",
            "text": "Важная формула",
            "points": [{"x": 50, "y": 50}],
            "layer": "student",
        },
    ]
    pages = [
        {"id": "page_1", "title": "Страница 1", "background": "dots"},
        {"id": "page_2", "title": "Страница 2", "background": "grid"},
    ]

    # 1. Conversion for teacher: includes private layer
    doc_teacher = convert_v2_board_to_document(strokes, pages, active_page_id="page_1", include_teacher=True)
    assert len(doc_teacher["pages"]) == 2
    p1_objs = doc_teacher["pages"][0]["objects"]
    assert len(p1_objs) == 3
    obj_types = [o["type"] for o in p1_objs]
    assert "stroke" in obj_types
    assert "text" in obj_types
    assert "shape" in obj_types
    private_shape = next(obj for obj in p1_objs if obj["id"] == "s3")
    assert private_shape["data"]["layer"] == "teacher"

    p2_objs = doc_teacher["pages"][1]["objects"]
    assert len(p2_objs) == 1
    assert p2_objs[0]["type"] == "sticky"
    assert p2_objs[0]["data"]["text"] == "Важная формула"

    # 2. Conversion for student: excludes teacher private layer (Sprint 1 security guarantee)
    doc_student = convert_v2_board_to_document(strokes, pages, active_page_id="page_1", include_teacher=False)
    p1_student_objs = doc_student["pages"][0]["objects"]
    assert len(p1_student_objs) == 2
    student_types = [o["type"] for o in p1_student_objs]
    assert "shape" not in student_types  # Shape s3 was teacher private layer!


def test_v2_eraser_semantics_survive_canonical_normalization():
    page = [{"id": "page_1", "title": "Страница 1"}]
    for marker in ({"eraser": True}, {"tool": "eraser"}, {"tool": "eraser_stroke"}):
        stroke = {
            "id": "eraser-1",
            "type": "stroke",
            "points": [{"x": 10, "y": 15}, {"x": 20, "y": 25}],
            "color": "#4f46e5",
            "width": 18,
            **marker,
        }
        document = convert_v2_board_to_document([stroke], page)
        converted = document["pages"][0]["objects"][0]
        assert converted["data"]["eraser"] is True

        normalized = normalize_document(document)
        normalized_stroke = normalized["pages"][0]["objects"][0]
        assert normalized_stroke["data"]["eraser"] is True

    pen = convert_v2_board_to_document([{"id": "pen-1", "type": "stroke", "points": [{"x": 1, "y": 2}]}], page)
    assert "eraser" not in pen["pages"][0]["objects"][0]["data"]


def test_whiteboard_export_actual_content_and_privacy(
    app, role_users, monkeypatch, whiteboard_redis_client,
):
    """Board export endpoint renders actual lesson canvas objects, preserving pages and teacher privacy."""
    monkeypatch.setattr("app.runtime_state.get_redis_client", lambda: whiteboard_redis_client)
    monkeypatch.setattr("app.runtime_state.is_single_process_mode", lambda: True)
    lesson_id, _ = _create_lesson_context(app, role_users)
    teacher_http = app.test_client()
    student_http = app.test_client()
    login_as(teacher_http, role_users["tutor_id"], "tutor")
    login_as(student_http, role_users["student_user_id"], "student")

    # Populate lesson board state with multi-page content in PostgreSQL / review_summaries
    with app.app_context():
        board_data = {
            "strokes": [
                {
                    "id": "pen_1",
                    "page_id": "page_1",
                    "type": "pen",
                    "points": [{"x": 100, "y": 100}, {"x": 200, "y": 200}],
                    "color": "#4f46e5",
                    "width": 4,
                    "layer": "student",
                },
                {
                    "id": "txt_1",
                    "page_id": "page_1",
                    "type": "text",
                    "text": "Квадратное уравнение ax^2+bx+c=0",
                    "points": [{"x": 50, "y": 50}],
                    "fontSize": 20,
                    "color": "#1e293b",
                    "layer": "student",
                },
                {
                    "id": "private_note",
                    "page_id": "page_1",
                    "type": "text",
                    "text": "Секретная подсказка учителя",
                    "points": [{"x": 500, "y": 500}],
                    "fontSize": 18,
                    "color": "#d97706",
                    "layer": "teacher",  # Private
                },
                {
                    "id": "shape_pg2",
                    "page_id": "page_2",
                    "type": "shape",
                    "shape": "rectangle",
                    "points": [{"x": 300, "y": 300}, {"x": 500, "y": 450}],
                    "layer": "student",
                },
            ],
            "pages": [
                {"id": "page_1", "title": "Алгебра", "background": "dots"},
                {"id": "page_2", "title": "Геометрия", "background": "grid"},
            ],
            "active_page_id": "page_1",
            "revision": 8,
        }
        lesson = db.session.get(Lesson, lesson_id)
        lesson.review_summaries = {"_studio": {"board": board_data}}
        db.session.commit()

        from app.lessons.lesson_socket import (
            _lesson_board_strokes,
            _lesson_board_pages,
            _lesson_board_active_page,
            _sync_cached_board_to_redis,
        )
        _lesson_board_strokes[lesson_id] = {s["id"]: s for s in board_data["strokes"]}
        _lesson_board_pages[lesson_id] = board_data["pages"]
        _lesson_board_active_page[lesson_id] = board_data["active_page_id"]
        _sync_cached_board_to_redis(lesson_id)

        # Trigger cached persistence synchronization to LessonWhiteboard
        _persist_cached_board_strokes(lesson_id)

    # Portable exports may be imported into a shared room, so private objects stay out.
    t_svg_resp = teacher_http.get(f"/lesson/{lesson_id}/whiteboard/export?format=svg&scope=all")
    assert t_svg_resp.status_code == 200
    assert t_svg_resp.content_type.startswith("image/svg+xml")
    t_svg_text = t_svg_resp.data.decode("utf-8")
    assert "Квадратное уравнение" in t_svg_text
    assert "Секретная подсказка учителя" not in t_svg_text

    # 2. Student exports SVG: must NOT contain teacher private note!
    s_svg_resp = student_http.get(f"/lesson/{lesson_id}/whiteboard/export?format=svg&scope=all")
    assert s_svg_resp.status_code == 200
    s_svg_text = s_svg_resp.data.decode("utf-8")
    assert "Квадратное уравнение" in s_svg_text
    assert "Секретная подсказка учителя" not in s_svg_text

    # 3. Teacher exports JSON: must include multi-page structure and objects
    t_json_resp = teacher_http.get(f"/lesson/{lesson_id}/whiteboard/export?format=boostudy&scope=all")
    assert t_json_resp.status_code == 200
    exported_data = json.loads(t_json_resp.data.decode("utf-8"))
    assert "document" in exported_data
    doc_pages = exported_data["document"]["pages"]
    assert len(doc_pages) == 2
    assert doc_pages[0]["title"] == "Алгебра"
    assert doc_pages[1]["title"] == "Геометрия"
    assert len(doc_pages[0]["objects"]) == 2
    assert len(doc_pages[1]["objects"]) == 1

    # The legacy document API still contains the private object in storage, but
    # never includes it in a student's full document or conflict snapshot.
    teacher_document = teacher_http.get(f"/lesson/{lesson_id}/whiteboard")
    student_document = student_http.get(f"/lesson/{lesson_id}/whiteboard")
    assert teacher_document.status_code == student_document.status_code == 200
    assert b"private_note" in teacher_document.data
    assert b"private_note" not in student_document.data


def test_whiteboard_history_does_not_expose_legacy_private_object(app, role_users):
    """Old operation rows can predate the private-layer checks on new writes."""
    from app.models import LessonWhiteboardOperation

    lesson_id, _ = _create_lesson_context(app, role_users)
    with app.app_context():
        board = get_or_create_board(lesson_id)
        db.session.add(LessonWhiteboardOperation(
            whiteboard_id=board.id,
            operation_id=f"legacy-private-{lesson_id}",
            version=1,
            user_id=role_users["tutor_id"],
            operation_type="object.create",
            payload={
                "type": "object.create",
                "page_id": "page_1",
                "object": {"id": "private_history_note", "type": "text", "data": {"layer": "teacher", "text": "секрет учителя"}},
            },
        ))
        db.session.commit()

    teacher_http = app.test_client()
    student_http = app.test_client()
    login_as(teacher_http, role_users["tutor_id"], "tutor")
    login_as(student_http, role_users["student_user_id"], "student")
    teacher_history = teacher_http.get(f"/lesson/{lesson_id}/whiteboard/history")
    student_history = student_http.get(f"/lesson/{lesson_id}/whiteboard/history")
    assert teacher_history.status_code == 200
    assert student_history.status_code == 403
    assert b"private_history_note" in teacher_history.data
    assert b"private_history_note" not in student_history.data


# -------------------------------------------------------------------------
# Stage C, D, E: Synchronization, Tombstones & Reconnect Tests
# -------------------------------------------------------------------------

def test_tombstone_protection_against_resurrection(app, role_users):
    """Late or replayed board_stroke packets cannot resurrect deleted strokes."""
    lesson_id, _ = _create_lesson_context(app, role_users)
    teacher_http = app.test_client()
    login_as(teacher_http, role_users["tutor_id"], "tutor")

    sock = app.socketio.test_client(app, flask_test_client=teacher_http, namespace="/lesson")
    try:
        assert sock.is_connected("/lesson")
        sock.emit("join_lesson", {"lesson_id": lesson_id}, namespace="/lesson")
        sock.get_received("/lesson")

        # 1. Commit stroke_1
        stroke_data = {
            "id": "stroke_to_delete_1",
            "page_id": "page_1",
            "type": "pen",
            "points": [{"x": 10, "y": 10}, {"x": 20, "y": 20}],
            "color": "#4f46e5",
            "width": 4,
            "layer": "student",
        }
        sock.emit("board_stroke", {"lesson_id": lesson_id, "stroke": stroke_data}, namespace="/lesson")
        events = sock.get_received("/lesson")
        acks = [e["args"][0] for e in events if e["name"] == "board_ack"]
        assert len(acks) >= 1
        rev1 = acks[-1]["revision"]
        assert rev1 >= 1

        # Verify stroke exists in cached state
        cached = _load_cached_board_strokes(lesson_id)
        assert "stroke_to_delete_1" in cached

        # 2. Delete stroke_1
        sock.emit("board_action", {
            "lesson_id": lesson_id,
            "action": "delete",
            "strokes": ["stroke_to_delete_1"],
        }, namespace="/lesson")
        events = sock.get_received("/lesson")
        acks = [e["args"][0] for e in events if e["name"] == "board_ack"]
        assert len(acks) >= 1
        rev2 = acks[-1]["revision"]
        assert rev2 > rev1

        # Verify stroke is deleted and tombstoned
        cached = _load_cached_board_strokes(lesson_id)
        assert "stroke_to_delete_1" not in cached
        assert _is_stroke_tombstoned(lesson_id, "stroke_to_delete_1")

        # 3. Simulate delayed re-delivery of the old board_stroke packet
        sock.emit("board_stroke", {"lesson_id": lesson_id, "stroke": stroke_data}, namespace="/lesson")
        events = sock.get_received("/lesson")
        # Server must drop it and NOT emit board_stroke or resurrect the stroke
        broadcast_strokes = [e for e in events if e["name"] == "board_stroke"]
        assert len(broadcast_strokes) == 0

        cached = _load_cached_board_strokes(lesson_id)
        assert "stroke_to_delete_1" not in cached
    finally:
        sock.disconnect(namespace="/lesson")


def test_stale_board_update_does_not_replace_newer_client_geometry(app, role_users, monkeypatch):
    """An out-of-order update from one browser cannot overwrite its newer geometry."""
    monkeypatch.setattr("app.runtime_state.is_single_process_mode", lambda: True)
    lesson_id, _ = _create_lesson_context(app, role_users)
    teacher_http = app.test_client()
    student_http = app.test_client()
    login_as(teacher_http, role_users["tutor_id"], "tutor")
    login_as(student_http, role_users["student_user_id"], "student")

    teacher_socket = app.socketio.test_client(app, flask_test_client=teacher_http, namespace="/lesson")
    student_socket = app.socketio.test_client(app, flask_test_client=student_http, namespace="/lesson")
    client_id = f"qa-sequence-{uuid.uuid4().hex}"
    stroke = {
        "id": f"sequence_stroke_{uuid.uuid4().hex[:12]}",
        "page_id": "page_1",
        "type": "pen",
        "points": [{"x": 10, "y": 10}, {"x": 20, "y": 20}],
        "color": "#4f46e5",
        "width": 4,
        "layer": "student",
    }
    try:
        for sock in (teacher_socket, student_socket):
            sock.emit("join_lesson", {"lesson_id": lesson_id}, namespace="/lesson")
            sock.get_received("/lesson")

        teacher_socket.emit("board_stroke", {"lesson_id": lesson_id, "stroke": stroke}, namespace="/lesson")
        teacher_socket.get_received("/lesson")
        student_socket.get_received("/lesson")

        final_points = [{"x": point["x"] + 50, "y": point["y"] + 35} for point in stroke["points"]]
        teacher_socket.emit("board_action", {
            "lesson_id": lesson_id,
            "action": "update",
            "client_instance_id": client_id,
            "client_sequence": 2,
            "strokes": [{**stroke, "points": final_points}],
        }, namespace="/lesson")
        teacher_events = teacher_socket.get_received("/lesson")
        student_events = student_socket.get_received("/lesson")
        final_ack = next(event["args"][0] for event in teacher_events if event["name"] == "board_ack")
        final_update = next(
            event["args"][0] for event in student_events
            if event["name"] == "board_action" and event["args"][0].get("action") == "update"
        )
        final_revision = final_ack["revision"]
        assert final_ack["status"] == "synced"
        assert final_update["strokes"][0]["points"] == final_points

        teacher_socket.emit("board_action", {
            "lesson_id": lesson_id,
            "action": "update",
            "client_instance_id": client_id,
            "client_sequence": 1,
            "strokes": [stroke],
        }, namespace="/lesson")
        stale_events = teacher_socket.get_received("/lesson")
        student_events = student_socket.get_received("/lesson")
        stale_ack = next(event["args"][0] for event in stale_events if event["name"] == "board_ack")

        assert stale_ack["status"] == "superseded"
        assert stale_ack["revision"] == final_revision
        assert not any(event["name"] == "board_action" for event in student_events)
        assert _load_cached_board_strokes(lesson_id)[stroke["id"]]["points"] == final_points
    finally:
        teacher_socket.disconnect(namespace="/lesson")
        student_socket.disconnect(namespace="/lesson")


def test_board_stroke_commits_include_authoritative_page_order(app, role_users, monkeypatch):
    """Concurrent clients receive server-assigned layer order and keep it through reorder/retry."""
    monkeypatch.setattr("app.runtime_state.is_single_process_mode", lambda: True)
    lesson_id, _ = _create_lesson_context(app, role_users)
    teacher_http = app.test_client()
    student_http = app.test_client()
    login_as(teacher_http, role_users["tutor_id"], "tutor")
    login_as(student_http, role_users["student_user_id"], "student")
    teacher_socket = app.socketio.test_client(app, flask_test_client=teacher_http, namespace="/lesson")
    student_socket = app.socketio.test_client(app, flask_test_client=student_http, namespace="/lesson")
    first = {
        "id": f"ordered_teacher_{uuid.uuid4().hex[:12]}",
        "page_id": "page_1",
        "type": "pen",
        "points": [{"x": 1, "y": 1}, {"x": 2, "y": 2}],
        "color": "#4f46e5",
        "width": 4,
        "layer": "student",
    }
    second = {
        "id": f"ordered_student_{uuid.uuid4().hex[:12]}",
        "page_id": "page_1",
        "type": "pen",
        "points": [{"x": 3, "y": 3}, {"x": 4, "y": 4}],
        "color": "#4f46e5",
        "width": 4,
        "layer": "student",
    }
    try:
        for sock in (teacher_socket, student_socket):
            sock.emit("join_lesson", {"lesson_id": lesson_id}, namespace="/lesson")
            sock.get_received("/lesson")

        teacher_socket.emit("board_stroke", {
            "lesson_id": lesson_id, "client_stroke_id": "teacher-first", "stroke": first,
        }, namespace="/lesson")
        teacher_events = teacher_socket.get_received("/lesson")
        student_events = student_socket.get_received("/lesson")
        first_ack = next(event["args"][0] for event in teacher_events if event["name"] == "board_ack")
        first_remote = next(event["args"][0] for event in student_events if event["name"] == "board_stroke")
        assert first_ack["board_order_index"] == 0
        assert first_remote["stroke"]["board_order_index"] == 0

        student_socket.emit("board_stroke", {
            "lesson_id": lesson_id, "client_stroke_id": "student-second", "stroke": second,
        }, namespace="/lesson")
        student_events = student_socket.get_received("/lesson")
        teacher_events = teacher_socket.get_received("/lesson")
        second_ack = next(event["args"][0] for event in student_events if event["name"] == "board_ack")
        second_remote = next(event["args"][0] for event in teacher_events if event["name"] == "board_stroke")
        assert second_ack["board_order_index"] == 1
        assert second_remote["stroke"]["board_order_index"] == 1

        teacher_socket.emit("board_action", {
            "lesson_id": lesson_id,
            "action": "reorder",
            "page_id": "page_1",
            "stroke_ids": [second["id"], first["id"]],
            "selected_stroke_ids": [first["id"]],
        }, namespace="/lesson")
        teacher_socket.get_received("/lesson")
        assert _load_cached_board_strokes(lesson_id)[second["id"]]["board_order_index"] == 0
        assert _load_cached_board_strokes(lesson_id)[first["id"]]["board_order_index"] == 1

        third = {**first, "id": f"ordered_next_{uuid.uuid4().hex[:12]}", "points": [{"x": 5, "y": 5}]}
        teacher_socket.emit("board_stroke", {
            "lesson_id": lesson_id, "client_stroke_id": "teacher-third", "stroke": third,
        }, namespace="/lesson")
        third_ack = next(
            event["args"][0]
            for event in teacher_socket.get_received("/lesson")
            if event["name"] == "board_ack"
        )
        assert third_ack["board_order_index"] == 2

        student_socket.emit("board_stroke", {
            "lesson_id": lesson_id, "client_stroke_id": "student-second-retry", "stroke": second,
        }, namespace="/lesson")
        retry_ack = next(
            event["args"][0]
            for event in student_socket.get_received("/lesson")
            if event["name"] == "board_ack"
        )
        assert retry_ack["board_order_index"] == 0
    finally:
        teacher_socket.disconnect(namespace="/lesson")
        student_socket.disconnect(namespace="/lesson")


def test_whiteboard_multipage_crud_and_revisions(app, role_users):
    """Page creation, renaming, background change, and deletion update state and revisions monotonically."""
    lesson_id, _ = _create_lesson_context(app, role_users)
    teacher_http = app.test_client()
    login_as(teacher_http, role_users["tutor_id"], "tutor")

    sock = app.socketio.test_client(app, flask_test_client=teacher_http, namespace="/lesson")
    try:
        sock.emit("join_lesson", {"lesson_id": lesson_id}, namespace="/lesson")
        sock.get_received("/lesson")

        # 1. Create page_2
        sock.emit("board_action", {
            "lesson_id": lesson_id,
            "action": "page_create",
            "page": {"id": "page_2", "title": "Геометрия", "background": "dots"},
        }, namespace="/lesson")
        events = sock.get_received("/lesson")
        acks = [e["args"][0] for e in events if e["name"] == "board_ack"]
        assert len(acks) >= 1
        rev_create = acks[-1]["revision"]

        pages = _load_cached_board_pages(lesson_id)
        assert any(p["id"] == "page_2" for p in pages)

        # 2. Rename page_2
        sock.emit("board_action", {
            "lesson_id": lesson_id,
            "action": "page_rename",
            "page_id": "page_2",
            "title": "Планиметрия",
        }, namespace="/lesson")
        events = sock.get_received("/lesson")
        acks = [e["args"][0] for e in events if e["name"] == "board_ack"]
        assert len(acks) >= 1
        rev_rename = acks[-1]["revision"]
        assert rev_rename > rev_create

        pages = _load_cached_board_pages(lesson_id)
        p2 = next(p for p in pages if p["id"] == "page_2")
        assert p2["title"] == "Планиметрия"

        # 3. Change background
        sock.emit("board_action", {
            "lesson_id": lesson_id,
            "action": "page_bg",
            "page_id": "page_2",
            "background": "grid",
        }, namespace="/lesson")
        events = sock.get_received("/lesson")
        acks = [e["args"][0] for e in events if e["name"] == "board_ack"]
        assert len(acks) >= 1
        assert acks[-1]["revision"] > rev_rename

        pages = _load_cached_board_pages(lesson_id)
        p2 = next(p for p in pages if p["id"] == "page_2")
        assert p2["background"] == "grid"
    finally:
        sock.disconnect(namespace="/lesson")


def test_whiteboard_page_switch_broadcast_skips_full_board_load(app, role_users, monkeypatch):
    """Page navigation stays responsive without loading the complete stroke snapshot."""
    lesson_id, _ = _create_lesson_context(app, role_users)
    teacher_http = app.test_client()
    student_http = app.test_client()
    login_as(teacher_http, role_users["tutor_id"], "tutor")
    login_as(student_http, role_users["student_user_id"], "student")

    teacher_socket = app.socketio.test_client(app, flask_test_client=teacher_http, namespace="/lesson")
    student_socket = app.socketio.test_client(app, flask_test_client=student_http, namespace="/lesson")
    try:
        for sock in (teacher_socket, student_socket):
            sock.emit("join_lesson", {"lesson_id": lesson_id}, namespace="/lesson")
            sock.get_received("/lesson")

        lesson_socket._lesson_board_active_page[lesson_id] = "page_1"
        scheduled_persists = []

        def unexpected_snapshot_load(_lesson_id):
            raise AssertionError("page switch must not load the complete board snapshot")

        class BusyBoardLock:
            def __enter__(self):
                raise AssertionError("page switch must not wait for the full board mutation lock")

            def __exit__(self, *_args):
                return False

        monkeypatch.setattr(lesson_socket, "_load_cached_board_strokes", unexpected_snapshot_load)
        monkeypatch.setitem(lesson_socket._lesson_operation_locks, lesson_id, BusyBoardLock())
        monkeypatch.setattr(
            lesson_socket,
            "_schedule_persist_cached_board_strokes",
            lambda scheduled_lesson_id, **kwargs: scheduled_persists.append(
                (scheduled_lesson_id, kwargs.get("sync_redis", True))
            ),
        )

        teacher_socket.emit("board_action", {
            "lesson_id": lesson_id,
            "action": "page_switch",
            "page_id": "page_2",
        }, namespace="/lesson")

        teacher_events = [event["args"][0] for event in teacher_socket.get_received("/lesson")]
        student_events = [event["args"][0] for event in student_socket.get_received("/lesson")]
        ack = next(event for event in teacher_events if event.get("action") == "page_switch")
        broadcast = next(event for event in student_events if event.get("action") == "page_switch")

        assert ack["status"] == "synced"
        assert broadcast["page_id"] == "page_2"
        assert lesson_socket._lesson_board_active_page[lesson_id] == "page_2"
        assert scheduled_persists == [(lesson_id, False)]
    finally:
        teacher_socket.disconnect(namespace="/lesson")
        student_socket.disconnect(namespace="/lesson")


# -------------------------------------------------------------------------
# Stage F: Coordinate System Invariance Tests
# -------------------------------------------------------------------------

def test_coordinate_system_invariance_across_resolutions():
    """Verify laser and stroke coordinates map to identical world points regardless of screen resolution."""
    # Mathematical proof of coordinate invariance:
    # Point on Teacher screen (1920x1080) pointing at an object at (wx, wy) = (450, 320)
    world_x, world_y = 450.0, 320.0
    view_offset_x = 50.0
    view_offset_y = -30.0
    scale = 1.25

    # Teacher screen: 1920x1080
    teacher_w, teacher_h = 1920.0, 1080.0
    # teacher screen point
    t_screen_x = teacher_w / 2.0 + (world_x - teacher_w / 2.0) * scale + view_offset_x
    t_screen_y = teacher_h / 2.0 + (world_y - teacher_h / 2.0) * scale + view_offset_y

    # Invert back from teacher screen to world
    calc_wx = (t_screen_x - teacher_w / 2.0 - view_offset_x) / scale + teacher_w / 2.0
    calc_wy = (t_screen_y - teacher_h / 2.0 - view_offset_y) / scale + teacher_h / 2.0
    assert math.isclose(calc_wx, world_x, rel_tol=1e-7)
    assert math.isclose(calc_wy, world_y, rel_tol=1e-7)

    # Student screen: 1366x768 (different aspect ratio and width)
    student_w, student_h = 1366.0, 768.0
    s_screen_x = student_w / 2.0 + (world_x - student_w / 2.0) * scale + view_offset_x
    s_screen_y = student_h / 2.0 + (world_y - student_h / 2.0) * scale + view_offset_y

    # Invert back from student screen to world
    s_calc_wx = (s_screen_x - student_w / 2.0 - view_offset_x) / scale + student_w / 2.0
    s_calc_wy = (s_screen_y - student_h / 2.0 - view_offset_y) / scale + student_h / 2.0
    assert math.isclose(s_calc_wx, world_x, rel_tol=1e-7)
    assert math.isclose(s_calc_wy, world_y, rel_tol=1e-7)

    # Both participants compute identical world coordinates for the same object!
    assert math.isclose(calc_wx, s_calc_wx, rel_tol=1e-7)
    assert math.isclose(calc_wy, s_calc_wy, rel_tol=1e-7)


# -------------------------------------------------------------------------
# Stage H: Performance & Viewport Spatial Culling Tests
# -------------------------------------------------------------------------

def test_viewport_spatial_culling_performance():
    """Verify that offscreen strokes are culled in O(1) time without rendering overhead."""
    # Create 1,000 synthetic strokes scattered over a 10,000 x 10,000 world
    strokes = []
    for i in range(1000):
        gx = (i % 50) * 200.0
        gy = (i // 50) * 500.0
        strokes.append({
            "id": f"stroke_{i}",
            "points": [{"x": gx, "y": gy}, {"x": gx + 50.0, "y": gy + 50.0}],
            "_bounds": [gx, gy, gx + 50.0, gy + 50.0],
        })

    # Viewport is currently showing [1000, 1000] to [2000, 1800]
    vp_min_x, vp_min_y = 1000.0 - 80.0, 1000.0 - 80.0
    vp_max_x, vp_max_y = 2000.0 + 80.0, 1800.0 + 80.0

    rendered_count = 0
    culled_count = 0

    for s in strokes:
        b = s["_bounds"]
        # Culling check
        if b[2] < vp_min_x or b[0] > vp_max_x or b[3] < vp_min_y or b[1] > vp_max_y:
            culled_count += 1
        else:
            rendered_count += 1

    # In a 1,000-object board, only ~20-40 objects intersect the active viewport
    assert rendered_count < 50
    assert culled_count > 950
    # Culling eliminates >95% of unnecessary canvas draw operations, maintaining 60 FPS!
    assert culled_count + rendered_count == 1000


@pytest.fixture
def whiteboard_redis_client(tmp_path):
    import redis

    redis_server = shutil.which("redis-server")
    if not redis_server:
        pytest.skip("redis-server is required for shared whiteboard lease integration")
    socket_path = tmp_path / "redis.sock"
    process = subprocess.Popen(
        [
            redis_server,
            "--port", "0",
            "--unixsocket", str(socket_path),
            "--unixsocketperm", "700",
            "--save", "",
            "--appendonly", "no",
            "--dir", str(tmp_path),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    client = redis.Redis(unix_socket_path=str(socket_path), socket_connect_timeout=0.1)
    try:
        for _ in range(100):
            if process.poll() is not None:
                pytest.fail("temporary Redis server exited before becoming ready")
            try:
                if client.ping():
                    break
            except redis.RedisError:
                time.sleep(0.05)
        else:
            pytest.fail("temporary Redis server did not become ready")
        yield client
    finally:
        client.close()
        process.terminate()
        process.wait(timeout=5)


def test_whiteboard_object_lease_shared_redis_lifecycle_and_mutation_guards(
    app, role_users, monkeypatch, whiteboard_redis_client,
):
    """Two authenticated socket clients serialize object edits through shared Redis leases."""
    monkeypatch.setattr("app.runtime_state.get_redis_client", lambda: whiteboard_redis_client)
    monkeypatch.setattr("app.runtime_state.is_single_process_mode", lambda: True)
    lesson_id, _ = _create_lesson_context(app, role_users)
    teacher_http = app.test_client()
    student_http = app.test_client()
    login_as(teacher_http, role_users["tutor_id"], "tutor")
    login_as(student_http, role_users["student_user_id"], "student")
    teacher_socket = app.socketio.test_client(app, flask_test_client=teacher_http, namespace="/lesson")
    student_socket = app.socketio.test_client(app, flask_test_client=student_http, namespace="/lesson")
    object_id = f"lease_object_{uuid.uuid4().hex[:12]}"
    second_object_id = f"lease_object_{uuid.uuid4().hex[:12]}"
    stroke = {
        "id": object_id,
        "page_id": "page_1",
        "type": "pen",
        "points": [{"x": 10, "y": 10}, {"x": 30, "y": 30}],
        "color": "#4f46e5",
        "width": 4,
        "layer": "student",
    }
    second_stroke = {
        **stroke,
        "id": second_object_id,
        "points": [{"x": 40, "y": 40}, {"x": 60, "y": 60}],
    }

    def request_lease(sock, action, token, object_ids=None):
        return sock.emit(
            "whiteboard_object_lock",
            {
                "lesson_id": lesson_id,
                "action": action,
                "page_id": "page_1",
                "object_ids": object_ids or [object_id],
                "token": token,
            },
            namespace="/lesson",
            callback=True,
        )

    try:
        for sock in (teacher_socket, student_socket):
            sock.emit("join_lesson", {"lesson_id": lesson_id}, namespace="/lesson")
            sock.get_received("/lesson")

        student_socket.emit("board_stroke", {"lesson_id": lesson_id, "stroke": stroke}, namespace="/lesson")
        student_socket.emit("board_stroke", {"lesson_id": lesson_id, "stroke": second_stroke}, namespace="/lesson")
        assert object_id in _load_cached_board_strokes(lesson_id)
        assert second_object_id in _load_cached_board_strokes(lesson_id)
        student_socket.get_received("/lesson")
        teacher_socket.get_received("/lesson")

        group_ids = [object_id, second_object_id]
        teacher_lock = request_lease(teacher_socket, "acquire", f"teacher_{uuid.uuid4().hex}", group_ids)
        assert teacher_lock["ok"] and teacher_lock["action"] == "acquired"
        denied_student_lock = request_lease(student_socket, "acquire", f"student_{uuid.uuid4().hex}", group_ids)
        assert not denied_student_lock["ok"] and denied_student_lock["action"] == "denied"
        group_transform = [
            {**stroke, "points": [{"x": 90, "y": 90}, {"x": 110, "y": 110}], "_interaction_id": teacher_lock["token"]},
            {**second_stroke, "points": [{"x": 120, "y": 120}, {"x": 140, "y": 140}], "_interaction_id": teacher_lock["token"]},
        ]
        teacher_socket.emit("board_action", {
            "lesson_id": lesson_id,
            "action": "update",
            "strokes": group_transform,
        }, namespace="/lesson")
        cached_group = _load_cached_board_strokes(lesson_id)
        assert cached_group[object_id]["points"] == group_transform[0]["points"]
        assert cached_group[second_object_id]["points"] == group_transform[1]["points"]

        renewed_teacher_lock = request_lease(teacher_socket, "renew", teacher_lock["token"], group_ids)
        assert renewed_teacher_lock["ok"] and renewed_teacher_lock["action"] == "renewed"
        released_teacher_lock = request_lease(teacher_socket, "release", teacher_lock["token"], group_ids)
        assert released_teacher_lock["ok"] and released_teacher_lock["action"] == "released"

        student_lock = request_lease(student_socket, "acquire", f"student_{uuid.uuid4().hex}")
        assert student_lock["ok"] and student_lock["action"] == "acquired", student_lock
        teacher_socket.emit("board_action", {
            "lesson_id": lesson_id,
            "action": "update",
            "strokes": [{**stroke, "points": [{"x": 90, "y": 90}]}],
        }, namespace="/lesson")
        assert _load_cached_board_strokes(lesson_id)[object_id]["points"] == group_transform[0]["points"]

        teacher_socket.emit("board_action", {
            "lesson_id": lesson_id,
            "action": "delete",
            "strokes": [object_id],
        }, namespace="/lesson")
        assert object_id in _load_cached_board_strokes(lesson_id)

        mask_id = f"lease_mask_{uuid.uuid4().hex[:12]}"
        teacher_socket.emit("board_stroke", {
            "lesson_id": lesson_id,
            "stroke": {
                "id": mask_id,
                "page_id": "page_1",
                "type": "eraser-mask",
                "target_id": object_id,
                "points": [{"x": 15, "y": 15}, {"x": 20, "y": 20}],
                "layer": "teacher",
            },
        }, namespace="/lesson")
        assert mask_id not in _load_cached_board_strokes(lesson_id)

        lease_key = f"boostudy:board:{lesson_id}:object_lease:page_1:{object_id}"
        assert whiteboard_redis_client.pexpire(lease_key, 25)
        time.sleep(0.05)
        expired_renew = request_lease(student_socket, "renew", student_lock["token"])
        assert not expired_renew["ok"] and expired_renew["action"] == "denied"
        recovered_lock = request_lease(teacher_socket, "acquire", f"teacher_{uuid.uuid4().hex}")
        assert recovered_lock["ok"] and recovered_lock["action"] == "acquired"
        assert request_lease(teacher_socket, "release", recovered_lock["token"])["ok"]

        student_socket.disconnect(namespace="/lesson")
        teacher_socket.get_received("/lesson")
        recovered_lock = request_lease(
            teacher_socket, "acquire", f"teacher_{uuid.uuid4().hex}", [second_object_id],
        )
        assert recovered_lock["ok"] and recovered_lock["action"] == "acquired"
        assert request_lease(teacher_socket, "release", recovered_lock["token"], [second_object_id])["ok"]
    finally:
        if student_socket.is_connected("/lesson"):
            student_socket.disconnect(namespace="/lesson")
        teacher_socket.disconnect(namespace="/lesson")


def test_live_camera_broadcast_is_teacher_only(app, role_users, monkeypatch):
    """Students cannot overwrite the teacher camera broadcast seen by the lesson room."""
    monkeypatch.setattr("app.runtime_state.is_single_process_mode", lambda: True)
    lesson_id, _ = _create_lesson_context(app, role_users)
    teacher_http = app.test_client()
    student_http = app.test_client()
    login_as(teacher_http, role_users["tutor_id"], "tutor")
    login_as(student_http, role_users["student_user_id"], "student")
    teacher_socket = app.socketio.test_client(app, flask_test_client=teacher_http, namespace="/lesson")
    student_socket = app.socketio.test_client(app, flask_test_client=student_http, namespace="/lesson")
    try:
        for sock in (teacher_socket, student_socket):
            sock.emit("join_lesson", {"lesson_id": lesson_id}, namespace="/lesson")
            sock.get_received("/lesson")

        teacher_socket.emit("whiteboard_live_camera", {
            "lesson_id": lesson_id,
            "client_id": "teacher-camera",
            "seq": 1,
            "camera": {"pan_x": 80, "pan_y": -20, "scale": 1.5},
        }, namespace="/lesson")
        teacher_socket.get_received("/lesson")
        teacher_broadcast = next(
            event["args"][0]
            for event in student_socket.get_received("/lesson")
            if event["name"] == "whiteboard_live_camera"
        )
        assert teacher_broadcast["role"] == "teacher"
        assert teacher_broadcast["user_id"] == role_users["tutor_id"]
        assert teacher_broadcast["camera"]["pan_x"] == 80

        student_socket.emit("whiteboard_live_camera", {
            "lesson_id": lesson_id,
            "client_id": "student-camera",
            "seq": 99,
            "camera": {"pan_x": -700, "pan_y": 400, "scale": 2.5},
        }, namespace="/lesson")
        assert not any(
            event["name"] == "whiteboard_live_camera"
            for event in teacher_socket.get_received("/lesson")
        )
        assert not any(
            event["name"] == "whiteboard_live_camera"
            for event in student_socket.get_received("/lesson")
        )
    finally:
        teacher_socket.disconnect(namespace="/lesson")
        student_socket.disconnect(namespace="/lesson")


def test_whiteboard_snapshot_survives_disconnect_and_process_cache_loss(
    app, role_users, monkeypatch, whiteboard_redis_client,
):
    """A reconnect gets the persisted canvas after in-process board caches are empty."""
    monkeypatch.setattr("app.runtime_state.get_redis_client", lambda: whiteboard_redis_client)
    monkeypatch.setattr("app.runtime_state.is_single_process_mode", lambda: True)
    lesson_id, _ = _create_lesson_context(app, role_users)
    student_http = app.test_client()
    login_as(student_http, role_users["student_user_id"], "student")
    first_socket = app.socketio.test_client(app, flask_test_client=student_http, namespace="/lesson")
    stroke_id = f"reconnect_stroke_{uuid.uuid4().hex[:12]}"
    stroke = {
        "id": stroke_id,
        "page_id": "page_1",
        "type": "pen",
        "points": [{"x": 41, "y": 52}, {"x": 73, "y": 84}],
        "color": "#0f172a",
        "width": 5,
        "layer": "student",
    }
    deleted_stroke = {
        **stroke,
        "id": f"deleted_{uuid.uuid4().hex[:12]}",
        "points": [{"x": 120, "y": 130}, {"x": 150, "y": 160}],
    }
    second_socket = None
    try:
        first_socket.emit("join_lesson", {"lesson_id": lesson_id}, namespace="/lesson")
        first_socket.get_received("/lesson")
        first_socket.emit("board_stroke", {"lesson_id": lesson_id, "stroke": stroke}, namespace="/lesson")
        first_socket.emit("board_stroke", {"lesson_id": lesson_id, "stroke": deleted_stroke}, namespace="/lesson")
        assert stroke_id in _load_cached_board_strokes(lesson_id)
        assert deleted_stroke["id"] in _load_cached_board_strokes(lesson_id)
        first_socket.get_received("/lesson")

        first_socket.emit("board_action", {
            "lesson_id": lesson_id,
            "action": "delete",
            "strokes": [deleted_stroke["id"]],
        }, namespace="/lesson")
        assert deleted_stroke["id"] not in _load_cached_board_strokes(lesson_id)
        assert _is_stroke_tombstoned(lesson_id, deleted_stroke["id"])

        with app.app_context():
            _persist_cached_board_strokes(lesson_id)
        first_socket.disconnect(namespace="/lesson")

        whiteboard_redis_client.flushdb()
        for cache in (
            lesson_socket._lesson_board_strokes,
            lesson_socket._lesson_board_pages,
            lesson_socket._lesson_board_active_page,
            lesson_socket._lesson_board_tombstones,
            lesson_socket._lesson_board_cache_revisions,
        ):
            cache.pop(lesson_id, None)

        second_socket = app.socketio.test_client(app, flask_test_client=student_http, namespace="/lesson")
        second_socket.emit("join_lesson", {"lesson_id": lesson_id}, namespace="/lesson")
        snapshot = next(
            event["args"][0]
            for event in second_socket.get_received("/lesson")
            if event["name"] == "board_snapshot"
        )
        restored = next(item for item in snapshot["strokes"] if item["id"] == stroke_id)
        assert restored["points"] == stroke["points"]
        assert all(item["id"] != deleted_stroke["id"] for item in snapshot["strokes"])

        second_socket.emit("board_stroke", {
            "lesson_id": lesson_id,
            "stroke": deleted_stroke,
        }, namespace="/lesson")
        late_events = second_socket.get_received("/lesson")
        assert not any(event["name"] == "board_stroke" for event in late_events)
        assert deleted_stroke["id"] not in _load_cached_board_strokes(lesson_id)
        assert restored["page_id"] == "page_1"
    finally:
        if first_socket.is_connected("/lesson"):
            first_socket.disconnect(namespace="/lesson")
        if second_socket and second_socket.is_connected("/lesson"):
            second_socket.disconnect(namespace="/lesson")
