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


def test_google_drive_upload_532kb_and_attachment_open_read_write(app, client, role_users, tmp_path, monkeypatch):
    """P0 regression: student-uploaded gdrive:// files (532.4 KB) & Drive attachments must work in open()."""
    import uuid
    from app.storage.s3_service import storage
    from app.assignments.routes import _collect_sandbox_files

    class _FakeDrive:
        def __init__(self):
            self.blobs = {}

        def files(self):
            return self

        def create(self, body=None, media_body=None, fields=None, supportsAllDrives=True):
            fid = f"drv_{uuid.uuid4().hex[:12]}"
            if hasattr(media_body, "_fd") and hasattr(media_body._fd, "seek"):
                media_body._fd.seek(0)
            raw = media_body._fd.read() if hasattr(media_body, "_fd") else b""
            self.blobs[fid] = (raw, (body or {}).get("mimeType") or "text/plain", (body or {}).get("name") or "file")

            class _Exec:
                def execute(self_inner, num_retries=1):
                    return {"id": fid}

            return _Exec()

        def get(self, fileId=None, fields=None, supportsAllDrives=True):
            _, mime, name = self.blobs[fileId]

            class _Exec:
                def execute(self_inner):
                    return {"mimeType": mime, "name": name}

            return _Exec()

        def get_media(self, fileId=None, supportsAllDrives=True):
            raw = self.blobs[fileId][0]

            class _Exec:
                def execute(self_inner):
                    return raw

            return _Exec()

        def delete(self, fileId=None, supportsAllDrives=True):
            self.blobs.pop(fileId, None)

            class _Exec:
                def execute(self_inner):
                    return {}

            return _Exec()

    fx = _create_homework_fixture(app, role_users, tmp_path)
    fake_drive = _FakeDrive()
    monkeypatch.setenv("ENVIRONMENT", "testing")
    monkeypatch.setenv("BOOSTUDY_ALLOW_UNISOLATED_PYTHON_RUNNER", "1")
    monkeypatch.delenv("PYTHON_TASK_SANDBOX_URL", raising=False)
    monkeypatch.setattr(storage, "use_google_drive", True)
    monkeypatch.setattr(storage, "use_s3", False)
    monkeypatch.setattr(storage, "google_drive", fake_drive)
    monkeypatch.setattr(storage, "google_drive_folder_id", "folder_root")
    monkeypatch.setattr(storage, "local_upload_dir", str(tmp_path / "uploads_isolated"))

    # Store teacher attachment ONLY in fake Google Drive (no URL or local disk copy!)
    fake_drive.blobs["att_ods_1"] = (b"ODS_BINARY_HEADER_9" * 500, "application/vnd.oasis.opendocument.spreadsheet", "9.ods")
    with app.app_context():
        t1 = db.session.get(Tasks, fx["t1_id"])
        t1.attached_files = json.dumps([{
            "name": "9.ods",
            "path": "/storage/google-drive/att_ods_1",
            "storage_key": "gdrive://att_ods_1",
        }])
        db.session.commit()

    login_as(client, fx["student_user_id"], "student")

    # Student uploads 9.txt of exact 532.4 KB (545,139 bytes)
    first_line = b"101 202 303 404\n"
    data_532k = first_line + (b"10 20 30 40 50\n" * 40000)[:545139 - len(first_line)]
    assert len(data_532k) == 545139

    up_resp = client.post(
        "/workspace/upload",
        data={
            "task_id": str(fx["t1_id"]),
            "context_type": f"submission_task_{fx['at1_id']}",
            "context_id": str(fx["submission_id"]),
            "conflict_mode": "ask",
            "file": (io.BytesIO(data_532k), "9.txt"),
        },
        content_type="multipart/form-data",
    )
    assert up_resp.status_code == 200
    up_json = up_resp.get_json()
    assert up_json["success"] is True
    wf_id = up_json["file"]["id"]
    with app.app_context():
        assert db.session.get(StudentWorkspaceFile, wf_id).storage_path.startswith("gdrive://")

    # Also upload a Cyrillic + space filename
    up_sp = client.post(
        "/workspace/upload",
        data={
            "task_id": str(fx["t1_id"]),
            "context_type": f"submission_task_{fx['at1_id']}",
            "context_id": str(fx["submission_id"]),
            "file": (io.BytesIO("Строка с пробелом\n".encode("utf-8")), "ЕГЭ файл 9.txt"),
        },
        content_type="multipart/form-data",
    )
    assert up_sp.status_code == 200

    # Clear local gdrive_cache so we ALSO test live Drive download path!
    cache_dir = tmp_path / "uploads_isolated" / "gdrive_cache"
    if cache_dir.exists():
        import shutil
        shutil.rmtree(cache_dir)

    # Preview & download work for gdrive://
    assert client.get(f"/workspace/{wf_id}/content").get_json()["content"].startswith("101 202 303 404")
    dl = client.get(f"/workspace/{wf_id}/download")
    assert dl.status_code == 200
    assert dl.data == data_532k

    # /workspace/files marks them python_available=True
    files_list = client.get(
        f"/workspace/files?task_id={fx['t1_id']}&context_type=submission_task_{fx['at1_id']}&context_id={fx['submission_id']}"
    ).get_json()["files"]
    assert all(item["python_available"] is True for item in files_list)

    # Execute Python reading 9.txt, 9.ods (rb), Cyrillic space file, and writing result.txt back to gdrive://
    run_resp = client.post(
        "/task-workspace/api/run",
        json={
            "context_type": "submission_task",
            "context_id": fx["submission_id"],
            "assignment_task_id": fx["at1_id"],
            "code": (
                "with open('9.txt') as f:\n"
                "    line1 = f.readline().strip()\n"
                "with open('9.ods', 'rb') as fods:\n"
                "    ods_len = len(fods.read())\n"
                "with open('ЕГЭ файл 9.txt', encoding='utf-8') as fsp:\n"
                "    sp_txt = fsp.read().strip()\n"
                "with open('result.txt', 'w', encoding='utf-8') as out:\n"
                "    out.write(f'{line1}|{ods_len}|{sp_txt}')\n"
                "print(line1, ods_len, sp_txt)\n"
            ),
        },
    )
    assert run_resp.status_code == 200
    rj = run_resp.get_json()
    assert rj["stderr"] == ""
    assert f"101 202 303 404 {len(b'ODS_BINARY_HEADER_9' * 500)} Строка с пробелом" in rj["stdout"]
    assert rj["excluded_files"] == []
    assert any(f["name"] == "9.txt" for f in rj["available_files"])
    assert any(f["name"] == "9.ods" for f in rj["available_files"])
    assert any(cf["name"] == "result.txt" for cf in rj["created_files"])

    # Created result.txt must be persisted as gdrive:// and readable in task 1, but NOT leaked to task 2!
    with app.app_context():
        res_row = StudentWorkspaceFile.query.filter_by(
            task_id=fx["t1_id"], current_filename="result.txt"
        ).first()
        assert res_row is not None
        assert res_row.storage_path.startswith("gdrive://")

        t2_files = _collect_sandbox_files(
            task_id=fx["t2_id"],
            user_id=fx["student_user_id"],
            context_type="submission_task",
            context_id=fx["submission_id"],
            assignment_task_id=fx["at2_id"],
            submission_id=fx["submission_id"],
        )
        assert not any(fname in {"9.txt", "result.txt", "9.ods"} for fname, _ in t2_files)


def test_ege_size_matrix_and_limit_diagnostics(app, client, role_users, tmp_path, monkeypatch):
    """Verify full EGE size matrix (1 KB .. 10 MB) and zero silent exclusions when oversized."""
    import sys
    from app import python_sandbox_client
    from app.assignments.routes import _collect_sandbox_files
    from app.sandbox import python_runner

    monkeypatch.setitem(sys.modules, "python_runner", python_runner)
    from app.tasks import python_sandbox_entry

    def fake_post(path, payload, timeout=20, max_response=6_000_000):
        assert path == "/run"
        assert len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= 24 * 1024 * 1024
        return python_sandbox_entry._run_python(
            source=payload["code"],
            input_text=payload.get("input", ""),
            task_files=payload.get("task_files", []),
        )

    monkeypatch.setenv("ENVIRONMENT", "testing")
    monkeypatch.setenv("PYTHON_TASK_SANDBOX_URL", "http://127.0.0.1:8777")
    monkeypatch.setenv("PYTHON_TASK_SANDBOX_TOKEN", "test-token")
    monkeypatch.setattr(python_sandbox_client, "_post", fake_post)

    # 1. Realistic EGE file sizes: 1KB .. 10MB (note exact 10,000,001 bytes from production 24.txt too!)
    sizes = [
        1024,
        32 * 1024,
        128 * 1024,
        256 * 1024,
        512 * 1024,
        545139,          # 532.4 KB (exact production 9.txt)
        1 * 1024 * 1024,
        2 * 1024 * 1024,
        5 * 1024 * 1024,
        10 * 1024 * 1024,
    ]
    for sz in sizes:
        head = f"HEAD_{sz}\n".encode("utf-8")
        raw = head + (b"ABCDEABCDE\n" * ((sz // 11) + 2))[: sz - len(head)]
        res = python_sandbox_client.run_python_code(
            "with open('sample.txt') as f:\n    first = f.readline().strip()\n    rest = len(f.read())\nprint(first, rest)\n",
            task_files=[("sample.txt", raw, True)],
            input_text="",
        )
        assert res["stderr"] == "", f"Failed at size {sz}: {res['stderr']}"
        assert res["stdout"].startswith(f"HEAD_{sz} "), f"Bad stdout at size {sz}: {res['stdout']}"

    # 2. Oversized legacy file (> 10 MB) MUST NOT be promised in UI or silently dropped on run!
    fx = _create_homework_fixture(app, role_users, tmp_path)
    oversized_path = tmp_path / "uploads" / "huge_27.txt"
    oversized_path.parent.mkdir(parents=True, exist_ok=True)
    oversized_path.write_bytes(b"1\n" * (5_500_000))  # 11 MB > 10 MB limit
    monkeypatch.setattr("app.workspace.routes.storage.local_upload_dir", str(tmp_path / "uploads"))
    with app.app_context():
        wf_huge = StudentWorkspaceFile(
            user_id=fx["student_user_id"],
            task_id=fx["t1_id"],
            context_type=f"submission_task_{fx['at1_id']}",
            context_id=fx["submission_id"],
            original_filename="huge_27.txt",
            current_filename="huge_27.txt",
            storage_path="huge_27.txt",
            file_size=oversized_path.stat().st_size,
            mime_type="text/plain",
            is_from_task=False,
        )
        db.session.add(wf_huge)
        db.session.commit()

    login_as(client, fx["student_user_id"], "student")
    list_json = client.get(
        f"/workspace/files?task_id={fx['t1_id']}&context_type=submission_task_{fx['at1_id']}&context_id={fx['submission_id']}"
    ).get_json()
    huge_meta = next(f for f in list_json["files"] if f["current_filename"] == "huge_27.txt")
    assert huge_meta["python_available"] is False
    assert "10 МБ" in (huge_meta["python_unavailable_reason"] or "")

    with app.app_context():
        t_files, excluded = _collect_sandbox_files(
            task_id=fx["t1_id"],
            user_id=fx["student_user_id"],
            context_type="submission_task",
            context_id=fx["submission_id"],
            assignment_task_id=fx["at1_id"],
            submission_id=fx["submission_id"],
            include_readonly_meta=True,
            return_diagnostics=True,
        )
        assert not any(fname == "huge_27.txt" for fname, _bytes, _ro in t_files)
        assert any(e["name"] == "huge_27.txt" and e["code"] == "file_too_large" for e in excluded)

    run_oversized = client.post(
        "/task-workspace/api/run",
        json={
            "context_type": "submission_task",
            "context_id": fx["submission_id"],
            "assignment_task_id": fx["at1_id"],
            "code": "open('huge_27.txt').read()",
        },
    ).get_json()
    assert "FileNotFoundError" in run_oversized["stderr"]
    assert any(e["name"] == "huge_27.txt" for e in run_oversized["excluded_files"])
    assert "huge_27.txt" in run_oversized["stderr_explained"]


def test_large_output_head_tail_truncation_and_turtle_empty_suppressed(app, client, role_users, monkeypatch, tmp_path):
    """Large stdout keeps head + tail within 65_536 chars and never emits empty turtle boxes."""
    import sys
    import types

    monkeypatch.setenv("BOOSTUDY_ALLOW_UNISOLATED_PYTHON_RUNNER", "1")
    monkeypatch.setenv("ENVIRONMENT", "testing")
    from app.sandbox.python_runner import run_python_sandbox_detailed
    if "docker" not in sys.modules:
        fake_docker = types.ModuleType("docker")
        fake_errors = types.ModuleType("docker.errors")
        fake_errors.APIError = Exception
        fake_errors.ImageNotFound = Exception
        fake_types = types.ModuleType("docker.types")
        fake_types.LogConfig = dict
        monkeypatch.setitem(sys.modules, "docker", fake_docker)
        monkeypatch.setitem(sys.modules, "docker.errors", fake_errors)
        monkeypatch.setitem(sys.modules, "docker.types", fake_types)
    from app.tasks.python_sandbox_service import _parse_container_result, RESULT_BEGIN_MARKER, RESULT_END_MARKER
    import json

    # 1. Print 28,000 lines (~650 KB) + final line after loop -> computation completes & preserves start/end
    res_big = run_python_sandbox_detailed(
        "total = 0\n"
        "for i in range(28000):\n"
        "    total += i\n"
        "    print(f'row_{i}: val={i * 2}')\n"
        "print('DONE_COMPUTING', total)\n"
    )
    assert res_big["stderr"] == ""
    assert res_big["turtle_b64"] is None
    assert len(res_big["stdout"]) <= 65_536
    assert "row_0: val=0" in res_big["stdout"]
    assert "вывод сокращён" in res_big["stdout"]
    assert "row_27999: val=55998" in res_big["stdout"]
    assert "DONE_COMPUTING 391986000" in res_big["stdout"]

    # 2. Single giant line without newlines also truncates cleanly keeping start & end
    res_one = run_python_sandbox_detailed("print('HEAD_' + ('M' * 120000) + '_TAIL')")
    assert res_one["stderr"] == ""
    assert len(res_one["stdout"]) <= 65_536
    assert res_one["stdout"].startswith("HEAD_")
    assert res_one["stdout"].endswith("_TAIL")

    # 3. Framed container log reconstruction handles Docker 16KB log line splitting cleanly
    payload_str = json.dumps({"success": True, "stdout": res_big["stdout"], "stderr": "", "turtle_b64": None, "created_files": []}, ensure_ascii=False)
    split_chunks = [payload_str[i:i + 8192] for i in range(0, len(payload_str), 8192)]
    framed_logs = (RESULT_BEGIN_MARKER + "\n" + "\n".join(split_chunks) + "\n" + RESULT_END_MARKER + "\n").encode("utf-8")
    parsed = _parse_container_result(framed_logs)
    assert parsed["success"] is True
    assert parsed["stdout"] == res_big["stdout"]

    # 4. Normal print & unused turtle do NOT produce empty SVG box; real turtle drawing DOES
    res_plain = run_python_sandbox_detailed("import math\nprint(int(math.sqrt(144)), itertools.product([1], [2]))")
    assert res_plain["stderr"] == ""
    assert res_plain["stdout"].startswith("12 ")
    assert res_plain["turtle_b64"] is None

    res_turtle_empty = run_python_sandbox_detailed("import turtle\nprint('no_draw')")
    assert res_turtle_empty["turtle_b64"] is None

    res_turtle_draw = run_python_sandbox_detailed("import turtle\nturtle.forward(40)")
    assert res_turtle_draw["turtle_b64"] is not None
    import base64
    assert b"<line" in base64.b64decode(res_turtle_draw["turtle_b64"])

    # 5. API endpoint under real student login handles >16KB & lazy stdlib without error
    fx = _create_homework_fixture(app, role_users, tmp_path)
    login_as(client, fx["student_user_id"], "student")
    run_api = client.post(
        "/task-workspace/api/run",
        json={
            "context_type": "submission_task",
            "context_id": fx["submission_id"],
            "assignment_task_id": fx["at1_id"],
            "code": "for i in range(4000): print(i, 'item')\nprint('END_MARKER')",
        },
    ).get_json()
    assert run_api["success"] is True
    assert run_api["stderr"] == ""
    assert "turtle_image_b64" not in run_api
    assert "0 item" in run_api["stdout"]
    assert "END_MARKER" in run_api["stdout"]
