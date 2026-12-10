import io
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.models import Assignment, AssignmentTask, Answer, Enrollment, Submission, Tasks, db
from core.db_models import Student, StudentWorkspaceFile, User

from .conftest import login_as


def _create_homework_fixture(app, role_users, tmp_path):
    """Create a synthetic homework assignment with EGE files on disk."""
    att_root = tmp_path / "task_attachments"
    att_root.mkdir(parents=True, exist_ok=True)
    app.config["TASK_ATTACHMENTS_ROOT"] = str(att_root)
    app.config["ANSWER_ATTACHMENTS_ROOT"] = str(tmp_path / "answer_attachments")

    with app.app_context():
        teacher_id = role_users["tutor_id"]
        student_id = role_users["student_id"]
        student_user_id = role_users["student_user_id"]

        if not Enrollment.query.filter_by(tutor_id=teacher_id, student_id=student_id).first():
            db.session.add(Enrollment(tutor_id=teacher_id, student_id=student_id, subject="Информатика", status="active"))

        # Task 1: EGE 17 (>45 KB to verify realistic file size path)
        t1 = Tasks(
            task_number=17,
            content_html="<p>Задание 17: проанализируйте последовательность в 17.txt.</p>",
            answer="3",
            answer_spec={"type": "short_answer"},
            max_score=1,
        )
        # Task 2: EGE 24
        t2 = Tasks(
            task_number=24,
            content_html="<p>Задание 24: проанализируйте строку в 24.txt.</p>",
            answer="5",
            answer_spec={"type": "code"},
            max_score=2,
        )
        db.session.add_all([t1, t2])
        db.session.flush()

        d1 = att_root / str(t1.task_id)
        d1.mkdir(parents=True, exist_ok=True)
        # Generate ~45 KB 17.txt with known tail numbers
        nums_17 = ["120" for _ in range(11000)] + ["10", "20", "35", "15"]
        (d1 / "17.txt").write_text("\n".join(nums_17) + "\n", encoding="utf-8")
        t1.attached_files = json.dumps([
            {"name": "17.txt", "path": f"/attachments/task/{t1.task_id}/17.txt"},
        ])

        d2 = att_root / str(t2.task_id)
        d2.mkdir(parents=True, exist_ok=True)
        (d2 / "24.txt").write_text("ABBBCCCCCDDA" * 10 + "\n", encoding="utf-8")
        (d2 / "26.txt").write_text("4 100\n40\n30\n25\n20\n", encoding="utf-8")
        t2.attached_files = json.dumps([
            {"name": "24.txt", "path": f"/attachments/task/{t2.task_id}/24.txt"},
            {"name": "26.txt", "url": f"/attachments/task/{t2.task_id}/26.txt"},
        ])

        assignment = Assignment(
            title="ЕГЭ Информатика · Практика с файлами",
            assignment_type="homework",
            deadline=datetime.now(timezone.utc) + timedelta(days=3),
            created_by_id=teacher_id,
            is_active=True,
        )
        db.session.add(assignment)
        db.session.flush()

        at1 = AssignmentTask(assignment_id=assignment.assignment_id, task_id=t1.task_id, order_index=1, max_score=1)
        at2 = AssignmentTask(assignment_id=assignment.assignment_id, task_id=t2.task_id, order_index=2, max_score=2)
        db.session.add_all([at1, at2])
        db.session.flush()

        submission = Submission(
            assignment_id=assignment.assignment_id,
            student_id=student_id,
            status="IN_PROGRESS",
        )
        db.session.add(submission)
        db.session.commit()
        return {
            "teacher_id": teacher_id,
            "student_id": student_id,
            "student_user_id": student_user_id,
            "submission_id": submission.submission_id,
            "at1_id": at1.assignment_task_id,
            "at2_id": at2.assignment_task_id,
            "t1_id": t1.task_id,
            "t2_id": t2.task_id,
        }


def test_ege_files_open_read_write_and_cyrillic_roundtrip(app, client, role_users, tmp_path, monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "testing")
    monkeypatch.setenv("BOOSTUDY_ALLOW_UNISOLATED_PYTHON_RUNNER", "1")
    monkeypatch.delenv("PYTHON_TASK_SANDBOX_URL", raising=False)
    app.config["UPLOAD_FOLDER"] = str(tmp_path / "uploads")
    from app.storage.s3_service import storage
    monkeypatch.setattr(storage, "local_upload_dir", str(tmp_path / "uploads"))
    monkeypatch.setattr(storage, "use_s3", False)

    fx = _create_homework_fixture(app, role_users, tmp_path)
    login_as(client, fx["student_user_id"], "student")

    # 1. Task attachment >45 KB via open('17.txt')
    resp17 = client.post(
        "/task-workspace/api/run",
        json={
            "context_type": "submission_task",
            "context_id": fx["submission_id"],
            "assignment_task_id": fx["at1_id"],
            "code": (
                "with open('17.txt') as f:\n"
                "    nums = [int(x) for x in f]\n"
                "print(len(nums), nums[-2] + nums[-1])\n"
            ),
        },
    )
    assert resp17.status_code == 200
    d17 = resp17.get_json()
    assert d17["success"] is True
    assert d17["stderr"] == ""
    assert d17["stdout"] == "11004 50"

    # 2. Classic f = open('24.txt'); s = f.readline(); f.close() + 26.txt
    resp24 = client.post(
        "/task-workspace/api/run",
        json={
            "context_type": "submission_task",
            "context_id": fx["submission_id"],
            "assignment_task_id": fx["at2_id"],
            "code": (
                "f = open('24.txt')\n"
                "s = f.readline().strip()\n"
                "f.close()\n"
                "with open('26.txt') as g:\n"
                "    n, cap = map(int, g.readline().split())\n"
                "    weights = sorted(int(line) for line in g)\n"
                "print(s[:5], n, cap, weights)\n"
            ),
        },
    )
    assert resp24.status_code == 200
    d24 = resp24.get_json()
    assert d24["stderr"] == ""
    assert d24["stdout"] == "ABBBC 4 100 [20, 25, 30, 40]"

    # 3. Student uploads Cyrillic filename данные.txt and handles conflict/replace
    up1 = client.post(
        "/workspace/upload",
        data={
            "task_id": str(fx["t2_id"]),
            "context_type": f"submission_task_{fx['at2_id']}",
            "context_id": str(fx["submission_id"]),
            "conflict_mode": "ask",
            "file": (io.BytesIO("Привет, ЕГЭ 2026!\nСтрока 2\n".encode("utf-8")), "данные.txt"),
        },
        content_type="multipart/form-data",
    )
    assert up1.status_code == 200
    up1_json = up1.get_json()
    assert up1_json["file"]["current_filename"] == "данные.txt"
    uploaded_id = up1_json["file"]["id"]

    # Duplicate ask returns 409; replace_existing=1 updates file cleanly
    up_dup = client.post(
        "/workspace/upload",
        data={
            "task_id": str(fx["t2_id"]),
            "context_type": f"submission_task_{fx['at2_id']}",
            "context_id": str(fx["submission_id"]),
            "conflict_mode": "ask",
            "file": (io.BytesIO("v2".encode("utf-8")), "данные.txt"),
        },
        content_type="multipart/form-data",
    )
    assert up_dup.status_code == 409

    up_rep = client.post(
        "/workspace/upload",
        data={
            "task_id": str(fx["t2_id"]),
            "context_type": f"submission_task_{fx['at2_id']}",
            "context_id": str(fx["submission_id"]),
            "replace_existing": "1",
            "file": (io.BytesIO("Русский текст из данные.txt".encode("utf-8")), "данные.txt"),
        },
        content_type="multipart/form-data",
    )
    assert up_rep.status_code == 200
    assert up_rep.get_json()["replaced"] is True

    # 4. Run Python reading данные.txt + writing/reading result.txt + input()
    resp_rw = client.post(
        "/task-workspace/api/run",
        json={
            "context_type": "submission_task",
            "context_id": fx["submission_id"],
            "assignment_task_id": fx["at2_id"],
            "input": "125\n",
            "code": (
                "val = input().strip()\n"
                "with open('данные.txt', encoding='utf-8') as f:\n"
                "    src = f.read()\n"
                "with open('result.txt', 'w', encoding='utf-8') as out:\n"
                "    out.write(f'Результат вычислений: {val} | {src}')\n"
                "with open('result.txt', encoding='utf-8') as out_r:\n"
                "    print(out_r.read())\n"
            ),
        },
    )
    assert resp_rw.status_code == 200
    drw = resp_rw.get_json()
    assert drw["stderr"] == ""
    assert "Результат вычислений: 125 | Русский текст из данные.txt" in drw["stdout"]
    assert any(cf["filename"] == "result.txt" for cf in drw["created_files"])

    # Verify result.txt persisted in workspace and previewable
    files_resp = client.get(
        "/workspace/files",
        query_string={
            "task_id": fx["t2_id"],
            "context_type": f"submission_task_{fx['at2_id']}",
            "context_id": fx["submission_id"],
        },
    )
    assert files_resp.status_code == 200
    ws_names = [f["current_filename"] for f in files_resp.get_json()["files"]]
    assert "данные.txt" in ws_names
    assert "result.txt" in ws_names

    result_file = next(f for f in files_resp.get_json()["files"] if f["current_filename"] == "result.txt")
    content_resp = client.get(f"/workspace/{result_file['id']}/content")
    assert content_resp.status_code == 200
    assert "Результат вычислений: 125" in content_resp.get_json()["content"]

    # Delete uploaded file cleanly
    del_resp = client.delete(f"/workspace/{uploaded_id}")
    assert del_resp.status_code == 200
    assert del_resp.get_json()["success"] is True

    # 5. Save code, reload, submit homework, and verify teacher sees code & files
    save_resp = client.post(
        "/task-workspace/api/code",
        json={
            "context_type": "submission_task",
            "context_id": fx["submission_id"],
            "assignment_task_id": fx["at2_id"],
            "code": "print('final ege answer')",
            "revision": 1,
        },
    )
    assert save_resp.status_code == 200

    submit_resp = client.post(
        f"/submissions/{fx['submission_id']}/submit",
        json={"dirty_answers": {str(fx["at1_id"]): "3"}},
    )
    assert submit_resp.status_code == 200

    login_as(client, fx["teacher_id"], "tutor")
    review_api = client.get(
        "/task-workspace/api/context",
        query_string={
            "context_type": "submission_task",
            "context_id": fx["submission_id"],
            "assignment_task_id": fx["at2_id"],
        },
    )
    assert review_api.status_code == 200
    assert "final ege answer" in review_api.get_json()["workspace"]["code"]


def test_homework_sandbox_security_readonly_and_idor(app, client, role_users, tmp_path, monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "testing")
    monkeypatch.setenv("BOOSTUDY_ALLOW_UNISOLATED_PYTHON_RUNNER", "1")
    monkeypatch.delenv("PYTHON_TASK_SANDBOX_URL", raising=False)
    app.config["UPLOAD_FOLDER"] = str(tmp_path / "uploads")
    from app.storage.s3_service import storage
    monkeypatch.setattr(storage, "local_upload_dir", str(tmp_path / "uploads"))
    monkeypatch.setattr(storage, "use_s3", False)

    fx = _create_homework_fixture(app, role_users, tmp_path)
    login_as(client, fx["student_user_id"], "student")

    # Cannot overwrite read-only teacher attachment 17.txt
    ro_resp = client.post(
        "/task-workspace/api/run",
        json={
            "context_type": "submission_task",
            "context_id": fx["submission_id"],
            "assignment_task_id": fx["at1_id"],
            "code": "open('17.txt', 'w').write('hacked')",
        },
    )
    assert ro_resp.status_code == 200
    assert "PermissionError" in ro_resp.get_json()["stderr"]

    # Path traversal and forbidden imports blocked
    for bad_code in [
        "open('../etc/passwd').read()",
        "open('/etc/passwd').read()",
        "import os\nprint(os.listdir('.'))",
        "open('.boostudy_turtle.svg', 'w').write('x')",
    ]:
        r = client.post(
            "/task-workspace/api/run",
            json={
                "context_type": "submission_task",
                "context_id": fx["submission_id"],
                "assignment_task_id": fx["at1_id"],
                "code": bad_code,
            },
        )
        assert r.status_code == 200
        assert r.get_json()["stderr"] != ""

    # Missing file and syntax error return structured non-crashing stderr
    miss_r = client.post(
        "/task-workspace/api/run",
        json={
            "context_type": "submission_task",
            "context_id": fx["submission_id"],
            "assignment_task_id": fx["at1_id"],
            "code": "open('missing_file.txt')",
        },
    )
    assert "FileNotFoundError" in miss_r.get_json()["stderr"]

    syn_r = client.post(
        "/task-workspace/api/run",
        json={
            "context_type": "submission_task",
            "context_id": fx["submission_id"],
            "assignment_task_id": fx["at1_id"],
            "code": "for i in range(5)\n    print(i)",
        },
    )
    assert "SyntaxError" in syn_r.get_json()["stderr"]

    # Upload file as student 1, then verify other student cannot access (IDOR)
    up_resp = client.post(
        "/workspace/upload",
        data={
            "task_id": str(fx["t1_id"]),
            "context_type": f"submission_task_{fx['at1_id']}",
            "context_id": str(fx["submission_id"]),
            "file": (io.BytesIO(b"secret"), "note.txt"),
        },
        content_type="multipart/form-data",
    )
    file_id = up_resp.get_json()["file"]["id"]

    with app.app_context():
        other_u = User(username="hw_other_student", email="hw_other@example.test", role="student", is_active=True)
        db.session.add(other_u)
        db.session.flush()
        other_s = Student(user_id=other_u.id, name="Other Student", is_active=True)
        db.session.add(other_s)
        db.session.commit()
        other_uid = other_u.id

    login_as(client, other_uid, "student")
    assert client.get(f"/workspace/{file_id}/content").status_code == 403
    assert client.delete(f"/workspace/{file_id}").status_code == 403
    assert client.post(
        "/task-workspace/api/run",
        json={
            "context_type": "submission_task",
            "context_id": fx["submission_id"],
            "assignment_task_id": fx["at1_id"],
            "code": "print(1)",
        },
    ).status_code == 403


def test_python_sandbox_client_large_file_and_stdin_line_entry(monkeypatch):
    import sys
    from app import python_sandbox_client
    from app.sandbox import python_runner
    monkeypatch.setitem(sys.modules, "python_runner", python_runner)
    from app.tasks import python_sandbox_entry

    captured = {}

    def fake_post(path, payload, timeout=12):
        captured["path"] = path
        captured["payload"] = payload
        return {"success": True, "stdout": "ok", "stderr": "", "created_files": [{"name": "out.txt", "size": 2}]}

    monkeypatch.setattr(python_sandbox_client, "_post", fake_post)
    big_bytes = b"A" * 80_000
    res = python_sandbox_client.run_python_code(
        "print(len(open('big.txt').read()))",
        task_files=[("big.txt", big_bytes, True)],
        input_text="42",
    )
    assert res["stdout"] == "ok"
    assert res["created_files"] == [{"name": "out.txt", "size": 2}]
    assert captured["payload"]["task_files"][0]["readonly"] is True

    # Verify entry --stdin-line decoder works cleanly for oversized payloads
    encoded = python_sandbox_client.base64.urlsafe_b64encode(
        json.dumps({"mode": "run", "code": "print(1)", "task_files": []}).encode("utf-8")
    ) + b"\n"
    monkeypatch.setattr(python_sandbox_entry.sys, "argv", ["entry.py", "--stdin-line"])
    monkeypatch.setattr(python_sandbox_entry.sys, "stdin", io.TextIOWrapper(io.BytesIO(encoded)))
    decoded = python_sandbox_entry._decode_payload()
    assert decoded["mode"] == "run"


def test_python_sandbox_blocks_io_fileio_write_cap_and_fail_closed(app, client, role_users, tmp_path, monkeypatch):
    import sys
    from app.sandbox import python_runner
    monkeypatch.setitem(sys.modules, "python_runner", python_runner)
    from app.tasks import python_sandbox_entry

    monkeypatch.setenv("ENVIRONMENT", "testing")
    monkeypatch.setenv("BOOSTUDY_ALLOW_UNISOLATED_PYTHON_RUNNER", "1")
    monkeypatch.delenv("PYTHON_TASK_SANDBOX_URL", raising=False)

    # 1. Raw io.open / io.FileIO / io.open_code MUST be blocked while StringIO/BytesIO work
    for exploit in [
        "import io\nio.open('/etc/passwd').read()",
        "from io import FileIO\nFileIO('/etc/passwd').read()",
        "import io\nio.open_code('/etc/passwd')",
        "import csv, json, operator\nopen('/etc/hostname').read()",
    ]:
        res = python_runner.run_python_sandbox_detailed(exploit, task_files=[], input_text="")
        assert res["stderr"] != ""
        assert "root:" not in res["stdout"]

    ok_io = python_runner.run_python_sandbox_detailed(
        "import io\ns = io.StringIO('ok')\nb = io.BytesIO(b'hi')\nprint(s.read(), b.read().decode())",
        task_files=[],
        input_text="",
    )
    assert ok_io["stderr"] == ""
    assert ok_io["stdout"] == "ok hi"

    # 2. Write file creation cap (max 16 files) prevents inode spam
    spam = python_runner.run_python_sandbox_detailed(
        "for i in range(20):\n    open(f'f_{i}.txt', 'w').write('x')",
        task_files=[],
        input_text="",
    )
    assert "OSError" in spam["stderr"]

    # 3. Entry _run_python creates isolated workdir, supports legacy (without readonly key) & cleans up
    res_entry = python_sandbox_entry._run_python(
        source="with open('legacy.txt') as f:\n    print(f.read().strip())\nopen('res.txt', 'w').write('done')",
        input_text="",
        task_files=[{
            "name": "legacy.txt",
            "content": python_runner.base64.b64encode(b"42").decode("ascii"),
        }],
    )
    assert res_entry["success"] is True
    assert res_entry["stdout"] == "42\n" or res_entry["stdout"].strip() == "42"
    assert any(f["name"] == "res.txt" for f in res_entry["created_files"])

    # 4. Production fail-closed: when ENVIRONMENT=production and sandbox is unreachable,
    #    /task-workspace/api/run NEVER runs code inside the web process!
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("BOOSTUDY_ALLOW_UNISOLATED_PYTHON_RUNNER", raising=False)
    monkeypatch.setenv("PYTHON_TASK_SANDBOX_URL", "http://127.0.0.1:8777")  # disallowed host in production
    monkeypatch.setenv("PYTHON_TASK_SANDBOX_TOKEN", "test-token")

    import subprocess as _sp
    called_in_web = []
    monkeypatch.setattr(_sp, "run", lambda *a, **kw: called_in_web.append(a))

    fx = _create_homework_fixture(app, role_users, tmp_path)
    login_as(client, fx["student_user_id"], "student")
    fail_resp = client.post(
        "/task-workspace/api/run",
        json={
            "context_type": "submission_task",
            "context_id": fx["submission_id"],
            "assignment_task_id": fx["at1_id"],
            "code": "print(123)",
        },
    )
    assert fail_resp.status_code == 200
    fail_json = fail_resp.get_json()
    assert fail_json["stdout"] == ""
    assert "временно недоступен" in fail_json["stderr"]
    assert called_in_web == []
