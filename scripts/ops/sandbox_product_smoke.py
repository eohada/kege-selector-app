#!/usr/bin/env python3
"""Exercise the live Sandbox with one isolated, subsequently revoked QA pair."""
from __future__ import annotations

import contextlib
import fcntl
import io
import json
import os
import re
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import traceback
from html.parser import HTMLParser
from urllib.parse import urlsplit


IMAGE = "sha256:f6e67c71746b4281cbb4f64c8e568c2c94efadde58e3068d61ede489291bb5be"
NETWORK = "boostudy_sandbox_runtime"
BASE = "http://127.0.0.1:9000"
PREFIX = "ORISTERA_QA_RESULT "


class BoardProbeError(RuntimeError):
    pass


def error_location(error):
    result = {"error_type": type(error).__name__, "frames": [
        {"file": Path(frame.filename).name, "function": frame.name, "line": frame.lineno}
        for frame in traceback.extract_tb(error.__traceback__)[-4:]
    ]}
    field = re.fullmatch(r"'([A-Za-z_][A-Za-z_0-9]*)' is an invalid keyword argument for ([A-Za-z_][A-Za-z_0-9]*)", str(error))
    if field:
        result["unavailable_field"] = ".".join(field.groups()[::-1])
    if isinstance(error, BoardProbeError) and re.fullmatch(r"[a-z0-9-]{1,100}", str(error)):
        result["probe_detail"] = str(error)
    return result


def docker_json(*args):
    return json.loads(subprocess.check_output(["docker", *args], stderr=subprocess.DEVNULL))


def host_run():
    if os.geteuid() != 0 or subprocess.check_output(["hostname", "-f"], text=True).strip() != "prod-01.boostudy.ru":
        raise RuntimeError("unexpected host")
    if "194.190.70.135" not in subprocess.check_output(["hostname", "-I"], text=True).split():
        raise RuntimeError("unexpected address")
    with open("/run/lock/boostudy-release.lock", "a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        container = docker_json("inspect", "boostudy-web_sandbox-1")[0]
        current_image = container["Image"]
        labels = docker_json("image", "inspect", current_image)[0]["Config"].get("Labels") or {}
        patch_revision = labels.get("io.oristera.sandbox-web.patch-revision", "")
        reviewed_overlay = (labels.get("io.oristera.sandbox-web.base-image-id") == IMAGE
                            and re.fullmatch(r"[0-9a-f]{40}", patch_revision))
        if (current_image != IMAGE and not reviewed_overlay) or not docker_json("network", "inspect", NETWORK)[0]["Internal"]:
            raise RuntimeError("unreviewed Sandbox image or network")
        values = dict(item.split("=", 1) for item in container["Config"]["Env"] if "=" in item)
        db = urlsplit(values["DATABASE_URL"])
        if (values.get("ENVIRONMENT") != "sandbox" or values.get("APP_URL", "").rstrip("/") != "https://sandbox.boostudy.ru"
                or db.hostname != "db" or db.path != "/boostudy_sandbox" or db.username != "boostudy_sandbox_runtime"):
            raise RuntimeError("unreviewed Sandbox database")
        env = dict(os.environ, DATABASE_URL=values["DATABASE_URL"])
        name = "oristera-sandbox-smoke-" + secrets.token_hex(12)
        command = [
            "docker", "run", "--rm", "-i", "--name", name, "--network", "container:boostudy-web_sandbox-1",
            "--workdir", "/app", "--read-only",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
            "--memory", "1g", "--memory-swap", "1g", "--cpus", "1", "--pids-limit", "128",
            "--tmpfs", "/tmp:size=32m,noexec,nosuid", "--env", "DATABASE_URL",
            "--entrypoint", "python", current_image, "-B", "-", "--inside",
        ]
        try:
            result = subprocess.run(command, input=Path(__file__).read_bytes(), env=env, capture_output=True, timeout=600)
        except subprocess.TimeoutExpired:
            subprocess.run(["docker", "stop", "--time", "30", name], capture_output=True, timeout=45)
            raise
        lines = [line for line in result.stdout.decode("utf-8", "replace").splitlines() if line.startswith(PREFIX)]
        if len(lines) != 1:
            raise RuntimeError("Sandbox smoke returned no result")
        payload = json.loads(lines[0][len(PREFIX):])
        print(json.dumps(payload, sort_keys=True))
        return 0 if result.returncode == 0 and payload.get("status") == "PASS" else 1


class CSRFParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.token = None

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "input" and fields.get("name") == "csrf_token":
            self.token = fields.get("value")


def board_probe(teacher, student, lesson):
    """Exercise cross-process realtime and durable storage in staging only."""
    import threading
    import time
    import socketio
    from core.db_models import Lesson, LessonWhiteboard, db

    database = urlsplit(os.environ.get("DATABASE_URL", "")).hostname or ""
    peer = os.environ.get("ORISTERA_QUALIFICATION_PEER", "")
    stage = re.fullmatch(r"(oristera-stage-[0-9a-f]{16})-db", database)
    qualification = os.environ.get("ORISTERA_QUALIFICATION") == "1" and stage is not None
    if not qualification and (os.environ.get("ORISTERA_SANDBOX_BASELINE") != "1" or database != "sandbox-db"):
        raise RuntimeError("Board probe requires an isolated qualification")
    allowed_peers = {stage.group(1) + "-peer"} if qualification else {"oristera-sandbox-web", "oristera-sandbox-standby"}
    if peer not in allowed_peers:
        raise RuntimeError("Board probe requires an isolated Web peer")
    for variable in ("REDIS_URL", "SOCKETIO_MESSAGE_QUEUE", "CELERY_BROKER_URL"):
        expected = stage.group(1) + "-redis" if qualification else "redis-sandbox-ra092"
        if urlsplit(os.environ.get(variable, "")).hostname != expected:
            raise RuntimeError("Board probe requires isolated Redis and broker")

    stroke_ids = ["oristera-" + secrets.token_hex(16) for _ in range(2)]
    clients = []
    events = []

    def connect(session, endpoint=BASE):
        for cookie in session.cookies:
            cookie.secure = False
        client = socketio.Client(http_session=session, reconnection=False, logger=False, engineio_logger=False)
        received = {"snapshot": threading.Event(), "snapshot_ids": set(), "ack": {}, "strokes": set(),
                    "code_ack": {}, "code_updates": set(), "code_errors": set()}
        def snapshot(data):
            received["snapshot_ids"].update(item.get("id") for item in data.get("strokes", []))
            received["snapshot"].set()
        client.on("board_snapshot", snapshot, namespace="/lesson")
        client.on("board_ack", lambda data: received["ack"].update({data.get("stroke_id"): data}), namespace="/lesson")
        client.on("board_stroke", lambda data: received["strokes"].add(
            (data.get("stroke") or {}).get("id")), namespace="/lesson")
        client.on("lesson_code_ack", lambda data: received["code_ack"].update(data), namespace="/lesson")
        client.on("lesson_code_update", lambda data: received["code_updates"].add(data.get("code")), namespace="/lesson")
        for event in ("lesson_code_conflict", "lesson_sync_degraded", "whiteboard_error"):
            client.on(event, lambda data, event=event: received["code_errors"].add(event), namespace="/lesson")
        clients.append(client)
        events.append(received)
        cookie_header = "; ".join(cookie.name + "=" + cookie.value for cookie in session.cookies)
        client.connect(endpoint, headers={"Host": "sandbox.boostudy.ru", "X-Forwarded-Proto": "https",
                                      "Referer": "https://sandbox.boostudy.ru/login", "Cookie": cookie_header},
                       namespaces=["/lesson"], transports=["polling"], wait_timeout=20)
        client.emit("join_lesson", {"lesson_id": lesson}, namespace="/lesson")
        if not received["snapshot"].wait(20):
            raise RuntimeError("Board room did not join")
        return client, received

    def wait_for(predicate, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.2)
        raise RuntimeError("Board probe timed out")

    try:
        teacher_socket, teacher_events = connect(teacher)
        student_socket, student_events = connect(student, "http://" + peer + ":9000")
        code = 'print("oristera-' + secrets.token_hex(16) + '")'
        for index, (client, own, peer) in enumerate((
            (teacher_socket, teacher_events, student_events),
            (student_socket, student_events, teacher_events),
        )):
            stroke_id = stroke_ids[index]
            client.emit("board_stroke", {"lesson_id": lesson, "stroke": {
                "id": stroke_id, "page_id": "page_1", "type": "stroke", "layer": "student",
                "color": "#2563eb", "width": 3, "points": [{"x": 10, "y": 20}, {"x": 30, "y": 40}],
            }}, namespace="/lesson")
            if index == 0:
                teacher_socket.emit("lesson_code_update", {"lesson_id": lesson, "page_id": "page_1",
                    "file_name": "main.py", "code": code, "base_revision": 1}, namespace="/lesson")
            wait_for(lambda: stroke_id in own["ack"] and stroke_id in peer["strokes"], 20)
            if own["ack"][stroke_id].get("status") != "synced":
                raise RuntimeError("Board stroke was not acknowledged")
        try:
            wait_for(lambda: teacher_events["code_ack"].get("status") == "synced"
                     and code in student_events["code_updates"], 20)
        except RuntimeError:
            status = teacher_events["code_ack"].get("status")
            status = status if status in {"synced", "degraded", "already_applied"} else "missing"
            events = sorted(event.replace("_", "-") for event in teacher_events["code_errors"] | student_events["code_errors"])
            detail = "code-ack-" + status.replace("_", "-") + "-peer-" + str(int(code in student_events["code_updates"]))
            raise BoardProbeError(detail + ("-" + "-".join(events) if events else "")) from None

        revision = max(int(item["revision"]) for received in (teacher_events, student_events)
                       for item in received["ack"].values())
        persisted = {}

        def durable():
            db.session.expire_all()
            row = db.session.get(Lesson, lesson)
            board = ((row.review_summaries or {}).get("_studio") or {}).get("board") or {}
            workspace = (row.review_summaries or {}).get("_os_workspace") or {}
            whiteboard = LessonWhiteboard.query.filter_by(lesson_id=lesson).first()
            pages = (whiteboard.document_state or {}).get("pages", []) if whiteboard else []
            saved_strokes = {item.get("id") for item in board.get("strokes", [])}
            saved_objects = {item.get("id") for page in pages for item in page.get("objects", [])}
            persisted.update(revision=int(board.get("revision") or 0) >= revision,
                             strokes=set(stroke_ids) <= saved_strokes,
                             objects=set(stroke_ids) <= saved_objects,
                             code=(workspace.get("files") or {}).get("main.py") == code)
            return all(persisted.values())

        # Keep both sockets open until the worker has persisted the snapshot.
        try:
            wait_for(durable, 65)
        except RuntimeError:
            missing = sorted(key for key, value in persisted.items() if not value)
            raise BoardProbeError("durable-missing-" + "-".join(missing)) from None
        teacher_socket.disconnect()
        _, rejoined = connect(teacher)
        if not set(stroke_ids) <= rejoined["snapshot_ids"]:
            raise RuntimeError("Board did not survive reconnect")
    finally:
        for client in clients:
            if client.connected:
                client.disconnect()

def inside_run(with_board_probe=False):
    import requests
    from flask import Flask
    from sqlalchemy import text
    from datetime import datetime, timedelta, timezone
    from core.db_models import Lesson, Student, TeacherProfile, TeacherStudent, User, UserProfile, db
    qualification = os.environ.get("ORISTERA_QUALIFICATION") == "1"
    database = urlsplit(os.environ["DATABASE_URL"]).hostname or ""
    isolated_stage = qualification and re.fullmatch(r"oristera-stage-[0-9a-f]{16}-db", database)
    if with_board_probe and not isolated_stage and (os.environ.get("ORISTERA_SANDBOX_BASELINE") != "1"
                             or database != "sandbox-db"):
        raise RuntimeError("Unexpected Sandbox baseline")
    if qualification and not re.fullmatch(r"oristera-stage-[0-9a-f]{16}-db", urlsplit(os.environ["DATABASE_URL"]).hostname or ""):
        raise RuntimeError("Unexpected qualification database")
    app = Flask("oristera-sandbox-smoke")
    app.config.update(SQLALCHEMY_DATABASE_URI=os.environ["DATABASE_URL"], SQLALCHEMY_TRACK_MODIFICATIONS=False)
    db.init_app(app)
    result = {"status": "FAIL", "checks": {}, "cleanup": "not_needed"}
    run_id = secrets.token_hex(16)
    marker = "oristera-sandbox-smoke:" + run_id
    credentials = {}
    fixture = None

    def provision():
        nonlocal fixture
        teacher_password, student_password = secrets.token_urlsafe(36), secrets.token_urlsafe(36)
        teacher = User(username="osqa_t_" + run_id, role="tutor", email=None, is_active=True,
                       about_me=marker, telegram_id=None, telegram_chat_id=None,
                       timezone_mode="manual", timezone_iana="Asia/Tomsk")
        student = User(username="osqa_s_" + run_id, role="student", email=None, is_active=True,
                       about_me=marker, telegram_id=None, telegram_chat_id=None,
                       timezone_mode="manual", timezone_iana="Asia/Tomsk")
        teacher.set_password(teacher_password)
        student.set_password(student_password)
        try:
            db.session.add_all((teacher, student))
            db.session.flush()
            db.session.add_all((
                UserProfile(user_id=teacher.id, timezone="Asia/Tomsk", internal_notes=marker, telegram_notifications_enabled=False),
                UserProfile(user_id=student.id, timezone="Asia/Tomsk", internal_notes=marker, telegram_notifications_enabled=False),
                TeacherProfile(user_id=teacher.id, bio=marker, specialization="Synthetic QA"),
            ))
            profile = Student(user_id=student.id, mentor_id=teacher.id, name="Synthetic QA",
                              notes=marker, lessons_balance=0, email=None, phone=None, telegram=None,
                              telegram_username=None, discord_id=None)
            db.session.add(profile)
            db.session.flush()
            relation = TeacherStudent(teacher_id=teacher.id, student_id=student.id, status="active")
            lesson = Lesson(student_id=profile.student_id, lesson_date=datetime.now(timezone.utc) + timedelta(days=2), duration=30,
                            status="in_progress" if qualification or with_board_probe else "planned", lesson_type="regular", topic=marker,
                            content="Synthetic QA lesson", homework="Print 42", homework_status="assigned", materials=[])
            db.session.add_all((relation, lesson))
            db.session.flush()
            realtime = None
            if with_board_probe:
                # HTTP and Socket.IO use separate board write paths. Exercise each on its own lesson.
                realtime = Lesson(student_id=profile.student_id, lesson_date=datetime.now(timezone.utc) + timedelta(days=3),
                                  duration=30, status="in_progress", lesson_type="regular", topic=marker + ":realtime",
                                  content="Synthetic realtime QA", materials=[])
                db.session.add(realtime)
                db.session.flush()
            ids = (teacher.id, student.id, profile.student_id, lesson.lesson_id,
                   realtime.lesson_id if realtime else None)
            db.session.commit()
        except Exception:
            db.session.rollback()
            raise
        fixture = ids
        credentials.update(teacher={"username": teacher.username, "password": teacher_password},
                           student={"username": student.username, "password": student_password})

    def revoke():
        teacher_id, student_id, profile_id, lesson_id, realtime_id = fixture
        db.session.rollback()
        teacher = db.session.get(User, teacher_id)
        student = db.session.get(User, student_id)
        profile = db.session.get(Student, profile_id)
        lesson = db.session.get(Lesson, lesson_id)
        realtime = db.session.get(Lesson, realtime_id) if realtime_id else None
        relation = TeacherStudent.query.filter_by(teacher_id=teacher_id, student_id=student_id).one()
        if (not teacher or not student or not profile or not lesson or teacher.about_me != marker
                or student.about_me != marker or profile.notes != marker or lesson.topic != marker
                or lesson.student_id != profile_id
                or (realtime_id and (not realtime or realtime.topic != marker + ":realtime" or realtime.student_id != profile_id))
                or profile.user_id != student_id or profile.mentor_id != teacher_id
                or any(user.email or user.telegram_id or user.telegram_chat_id for user in (teacher, student))):
            raise RuntimeError("QA ownership mismatch")
        relation.status = "inactive"
        lesson.status = "cancelled"
        if realtime:
            realtime.status = "cancelled"
        for user in (teacher, student):
            user.is_active = False
            user.set_password(secrets.token_urlsafe(48))
        db.session.commit()

    def request(session, method, path, **kwargs):
        for cookie in session.cookies:
            cookie.secure = False
        headers = {"Host": "sandbox.boostudy.ru", "X-Forwarded-Proto": "https",
                   "Referer": "https://sandbox.boostudy.ru/login"}
        headers.update(kwargs.pop("headers", {}))
        response = session.request(method, BASE + path, headers=headers, timeout=25, allow_redirects=False, **kwargs)
        return response

    def login(identity):
        session = requests.Session()
        page = request(session, "GET", "/login")
        parser = CSRFParser()
        parser.feed(page.text)
        if page.status_code != 200 or not parser.token:
            raise RuntimeError("login form unavailable")
        session.qa_csrf = parser.token
        response = request(session, "POST", "/login", data={
            "username": identity["username"], "password": identity["password"], "csrf_token": parser.token,
        })
        if response.status_code not in (302, 303) or "/login" in response.headers.get("Location", "/login"):
            result["checks"]["login_response"] = {"http": response.status_code, "pass": False,
                                                  "redirect": bool(response.headers.get("Location")),
                                                  "csrf_error": "csrf" in response.text.lower() and "error" in response.text.lower()}
            raise RuntimeError("synthetic login failed")
        return session

    def registration_probe():
        username = "osqa_" + secrets.token_hex(16)
        password = secrets.token_urlsafe(36)
        session = requests.Session()
        try:
            page = request(session, "GET", "/register")
            parser = CSRFParser()
            parser.feed(page.text)
            if page.status_code != 200 or not parser.token:
                raise RuntimeError("registration form unavailable")
            response = request(session, "POST", "/register", data={
                "username": username, "full_name": "Synthetic QA", "role": "student",
                "password": password, "password_confirm": password, "agree_offer": "1",
                "agree_consent": "1", "csrf_token": parser.token,
            })
            if response.status_code not in (302, 303) or urlsplit(response.headers.get("Location", "")).path in ("", "/register"):
                raise RuntimeError("synthetic registration failed")
            if request(session, "GET", "/workspace/profile").status_code != 200:
                raise RuntimeError("registered profile unavailable")
        finally:
            db.session.rollback()
            user = User.query.filter_by(username=username).one_or_none()
            if user:
                if user.email or user.telegram_id or user.telegram_chat_id:
                    raise RuntimeError("registration ownership mismatch")
                user.is_active = False
                user.set_password(secrets.token_urlsafe(48))
                db.session.commit()
            session.close()

    def check(session, label, path, expected_json=False):
        response = request(session, "GET", path)
        ok = response.status_code == 200 and (not expected_json or response.headers.get("Content-Type", "").startswith("application/json"))
        result["checks"][label] = {"http": response.status_code, "pass": ok}
        return response

    with app.app_context():
        actual = db.session.execute(text("SELECT current_database(), current_user")).one()
        if tuple(actual) != ("boostudy_sandbox", "boostudy_sandbox_runtime"):
            raise RuntimeError("database identity mismatch")
        for other in ("boostudy_prod", "boostudy_admin"):
            if db.session.execute(text("SELECT has_database_privilege(current_user, :db, 'CONNECT')"),
                                  {"db": other}).scalar():
                raise RuntimeError("Sandbox role can connect to another database")
        try:
            provision()
            result["cleanup"] = "pending"
            teacher, student = login(credentials["teacher"]), login(credentials["student"])
            result["checks"]["synthetic_login"] = {"pass": True}
            lesson = fixture[3]
            check(teacher, "teacher_profile", "/workspace/profile")
            check(student, "student_profile", "/workspace/profile")
            check(teacher, "teacher_schedule", "/schedule")
            check(student, "student_schedule", "/schedule")
            view = request(teacher, "GET", f"/lesson/{lesson}/view")
            result["checks"]["lesson"] = {
                "http": view.status_code,
                "pass": view.status_code == 200 or (
                    view.status_code in (302, 303)
                    and urlsplit(view.headers.get("Location", "")).path == f"/lesson/{lesson}/room"
                ),
            }
            check(teacher, "teacher_room", f"/lesson/{lesson}/room")
            room = check(student, "lesson_room", f"/lesson/{lesson}/room")
            result["checks"]["code_editor"] = {
                "pass": room.status_code == 200 and any(
                    marker in room.text for marker in ('id="os-code"', 'id="code-editor-textarea"')
                )
            }
            check(student, "homework", "/submissions")
            homework = request(teacher, "GET", f"/lesson/{lesson}/homework-tasks")
            result["checks"]["homework_entry"] = {
                "http": homework.status_code,
                "pass": homework.status_code == 302 and urlsplit(homework.headers.get("Location", "")).path == "/assignments/create",
            }
            check(teacher, "materials", "/library/materials/api", True)
            check(student, "notifications", "/notifications/unread-count", True)
            check(requests.Session(), "registration_form", "/register")
            if with_board_probe:
                registration_probe()
                result["checks"]["registration"] = {"pass": True}
                if not qualification:
                    from app.python_sandbox_client import run_python_raw
                    execution = run_python_raw('print("oristera-qa")', stdin="", timeout_seconds=2)
                    result["checks"]["isolated_python"] = {
                        "pass": execution.get("ok") is True and execution.get("stdout", "").strip() == "oristera-qa"
                    }
            for label, session, x in (("teacher", teacher, 10), ("student", student, 20)):
                response = request(session, "POST", f"/lesson/{lesson}/studio/board",
                                   json={"action": "append", "stroke": {"tool": "pen", "color": "#2563eb",
                                         "width": 4, "points": [{"x": x, "y": 10}, {"x": x + 1, "y": 11}]}},
                                   headers={"X-CSRFToken": session.qa_csrf})
                result["checks"][label + "_board_write"] = {
                    "http": response.status_code, "pass": response.status_code == 200 and response.json().get("success") is True,
                }
            board = check(teacher, "teacher_board", f"/lesson/{lesson}/studio/state", True)
            if result["checks"]["teacher_board"]["pass"]:
                strokes = board.json().get("state", {}).get("board", {}).get("strokes", [])
                result["checks"]["shared_board"] = {"pass": {s.get("author") for s in strokes} >= {"teacher", "student"}}
            check(student, "student_board", f"/lesson/{lesson}/studio/state", True)
            if with_board_probe:
                board_probe(teacher, student, fixture[4])
                result["checks"]["realtime_worker_persistence"] = {"pass": True}
            result["status"] = "PASS" if all(item["pass"] for item in result["checks"].values()) else "PARTIAL"
        except Exception as error:
            result.update(error_location(error))
        finally:
            if fixture is not None:
                try:
                    revoke()
                    result["cleanup"] = "revoked"
                except Exception:
                    result["cleanup"] = "failed"
                    result["run_id"] = run_id
                    result["status"] = "FAIL"
    return result


if __name__ == "__main__":
    if sys.argv[1:] in (["--inside"], ["--inside-board"]):
        def stop(signum, frame):
            raise TimeoutError("smoke interrupted")
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                result = inside_run(with_board_probe=sys.argv[1:] == ["--inside-board"])
        except Exception as error:
            result = {"status": "FAIL", **error_location(error)}
            if isinstance(error, ModuleNotFoundError) and error.name and all(part.isidentifier() for part in error.name.split(".")):
                result["missing_module"] = error.name
        print(PREFIX + json.dumps(result, sort_keys=True))
        raise SystemExit(0 if result["status"] == "PASS" else 1)
    if sys.argv[1:] != ["--run"]:
        raise SystemExit("Use --run on the verified production host.")
    try:
        raise SystemExit(host_run())
    except Exception as error:
        print(f"Sandbox smoke stopped ({type(error).__name__}); details omitted.", file=sys.stderr)
        raise SystemExit(1)
