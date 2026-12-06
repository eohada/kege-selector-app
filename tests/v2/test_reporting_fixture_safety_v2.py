import importlib.util
import json
import sys
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_script(module_name: str, relative_path: str):
    script_path = REPO_ROOT / relative_path
    spec = importlib.util.spec_from_file_location(module_name, script_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def test_prototype_stubs_preserve_existing_files_and_are_repeatable(tmp_path, monkeypatch, capsys):
    stubs = _load_script("create_prototype_stubs_fixture", "scripts/create_prototype_stubs.py")
    monkeypatch.setattr(stubs, "PROTOTYPES_DIR", str(tmp_path))

    protected = tmp_path / "task_01" / "easy" / "task_01_easy.json"
    protected.parent.mkdir(parents=True)
    protected.write_text('{"fixture":"keep"}', encoding="utf-8")

    stubs.main()
    assert json.loads(protected.read_text(encoding="utf-8")) == {"fixture": "keep"}
    assert len(list(tmp_path.glob("task_*/**/*.json"))) == 81

    stubs.main()
    assert json.loads(protected.read_text(encoding="utf-8")) == {"fixture": "keep"}
    assert len(list(tmp_path.glob("task_*/**/*.json"))) == 81
    assert "сохранено без изменений: 81" in capsys.readouterr().out


@pytest.fixture
def oge_fixture(tmp_path, monkeypatch):
    oge = _load_script("generate_oge_tasks_fixture", "scripts/generate_oge_tasks.py")
    data_file = tmp_path / "tasks.json"
    existing = [{
        "task_number": 1,
        "content_html": "<p>task 1</p>",
        "answer": "1",
        "difficulty_level": "easy",
        "site_id": "100001",
    }]
    data_file.write_text(json.dumps(existing), encoding="utf-8")
    monkeypatch.setattr(oge, "DATA_FILE", str(data_file))
    for task_number in range(1, 17):
        def generate(count=200, number=task_number):
            return [{
                "task_number": number,
                "content_html": f"<p>task {number}</p>",
                "answer": str(number),
                "difficulty_level": "easy",
            }]
        monkeypatch.setattr(oge, f"gen_task{task_number}", generate)
    return oge, data_file, existing


def test_oge_generator_dry_run_does_not_change_fixture(oge_fixture, monkeypatch, capsys):
    oge, data_file, existing = oge_fixture
    monkeypatch.setattr(sys, "argv", ["generate_oge_tasks.py"])

    oge.main()

    assert json.loads(data_file.read_text(encoding="utf-8")) == existing
    assert "dry-run: no files changed" in capsys.readouterr().out


def test_oge_generator_allocates_unique_ids_and_keeps_backup(oge_fixture, monkeypatch):
    oge, data_file, existing = oge_fixture
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("BOOSTUDY_ALLOW_MUTATING_SCRIPTS", "1")
    monkeypatch.setattr(sys, "argv", [
        "generate_oge_tasks.py", "--apply", "--confirm-file", str(data_file.resolve()),
    ])

    oge.main()

    result = json.loads(data_file.read_text(encoding="utf-8"))
    site_ids = [str(task["site_id"]) for task in result]
    assert len(result) == 16
    assert len(site_ids) == len(set(site_ids))
    assert site_ids[0] == "100001"
    assert site_ids[1:] == [str(value) for value in range(100002, 100017)]
    backups = list(data_file.parent.glob("tasks.json.*.bak"))
    assert len(backups) == 1
    assert json.loads(backups[0].read_text(encoding="utf-8")) == existing


def test_oge_generator_apply_requires_exact_target_confirmation(oge_fixture, monkeypatch):
    oge, data_file, existing = oge_fixture
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("BOOSTUDY_ALLOW_MUTATING_SCRIPTS", "1")
    monkeypatch.setattr(sys, "argv", ["generate_oge_tasks.py", "--apply", "--confirm-file", "wrong.json"])

    with pytest.raises(SystemExit) as exc_info:
        oge.main()

    assert exc_info.value.code == 2
    assert json.loads(data_file.read_text(encoding="utf-8")) == existing


class _QueryField:
    def __ge__(self, other):
        return True

    def __lt__(self, other):
        return True

    def __le__(self, other):
        return True

    def __and__(self, other):
        return True

    def __or__(self, other):
        return True


def _install_delete_fixture(monkeypatch):
    delete_script = _load_script("delete_wrong_lessons_fixture", "scripts/delete_wrong_lessons.py")
    lessons = [
        SimpleNamespace(lesson_id=101, lesson_date=datetime(2024, 3, 10), student_id=11),
        SimpleNamespace(lesson_id=102, lesson_date=datetime(2024, 4, 12), student_id=12),
    ]
    query = SimpleNamespace(
        filter=lambda *conditions: query,
        order_by=lambda *columns: query,
        all=lambda: lessons,
    )

    class FixtureLesson:
        lesson_id = _QueryField()
        lesson_date = _QueryField()
        __table__ = SimpleNamespace(columns=[
            SimpleNamespace(name="lesson_id"),
            SimpleNamespace(name="lesson_date"),
            SimpleNamespace(name="student_id"),
        ])

    FixtureLesson.query = query

    class FixtureSession:
        def __init__(self):
            self.deleted = []
            self.commits = 0
            self.rollbacks = 0

        def delete(self, lesson):
            self.deleted.append(lesson)

        def commit(self):
            self.commits += 1

        def rollback(self):
            self.rollbacks += 1

    session = FixtureSession()
    app = SimpleNamespace(
        config={"SQLALCHEMY_DATABASE_URI": "sqlite:////tmp/fixture_test.db"},
        app_context=lambda: nullcontext(),
    )
    monkeypatch.setattr(delete_script, "create_app", lambda: app)
    monkeypatch.setattr(delete_script, "Lesson", FixtureLesson)
    monkeypatch.setattr(delete_script, "db", SimpleNamespace(session=session))
    monkeypatch.setattr(delete_script, "require_disposable_database", lambda *args, **kwargs: "fixture-test-db")
    return delete_script, lessons, session


def test_wrong_lesson_deletion_dry_run_and_exact_apply(monkeypatch, capsys):
    delete_script, lessons, session = _install_delete_fixture(monkeypatch)

    assert delete_script.delete_wrong_lessons() == 0
    assert session.deleted == []
    assert session.commits == 0
    assert "dry-run: no lessons changed" in capsys.readouterr().out

    assert delete_script.delete_wrong_lessons(
        apply=True,
        lesson_ids=[102],
        confirm_target="fixture-test-db",
        confirm_ids="102",
    ) == 0

    assert session.deleted == [lessons[1]]
    assert session.commits == 1
    assert session.rollbacks == 0
    output = capsys.readouterr().out
    snapshot_path = Path(output.split("Recovery snapshot: ", 1)[1].strip())
    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    assert [entry["lesson_id"] for entry in snapshot] == [102]


def test_wrong_lesson_deletion_rejects_ids_outside_exact_confirmation(monkeypatch):
    delete_script, _, session = _install_delete_fixture(monkeypatch)

    result = delete_script.delete_wrong_lessons(
        apply=True,
        lesson_ids=[101],
        confirm_target="fixture-test-db",
        confirm_ids="102",
    )

    assert result == 2
    assert session.deleted == []
    assert session.commits == 0


def test_reference_import_fails_closed_without_source_ownership_column(monkeypatch):
    import core.db_models
    from app.utils import reference_import

    class SchemaWithoutOwnership:
        pass

    monkeypatch.setattr(core.db_models, "Tasks", SchemaWithoutOwnership)
    monkeypatch.setattr(reference_import, "get_node_code_by_task_number", lambda task_number: None)

    with pytest.raises(RuntimeError, match="source_prototype ownership column"):
        reference_import.run_import(
            {"task_number": 19, "prototype": {"text": "fixture"}},
            "task_19/easy/fixture.json",
            dry_run=True,
            db=object(),
            subject=SimpleNamespace(id=1),
        )


def test_reference_import_writes_only_to_exact_source_owner(monkeypatch):
    import core.db_models
    from app.utils import reference_import

    class FixtureTask:
        source_prototype = object()

        def __init__(self, **values):
            self.values = values

    class FixtureQuery:
        def filter_by(self, **filters):
            self.filters = filters
            return self

        def first(self):
            return None

    query = FixtureQuery()
    FixtureTask.query = query
    added = []
    db = SimpleNamespace(session=SimpleNamespace(add=added.append))
    monkeypatch.setattr(core.db_models, "Tasks", FixtureTask)
    monkeypatch.setattr(reference_import, "get_node_code_by_task_number", lambda task_number: None)

    created, updated = reference_import.run_import(
        {"task_number": 19, "topic_code": "", "prototype": {"text": "fixture"}, "answer": "42"},
        "task_19/easy/fixture.json",
        dry_run=False,
        db=db,
        subject=SimpleNamespace(id=1),
    )

    assert (created, updated) == (1, 0)
    assert query.filters == {"task_number": 19, "source_prototype": "task_19/easy/fixture.json"}
    assert len(added) == 1
    assert added[0].values["source_prototype"] == "task_19/easy/fixture.json"


def test_demo_user_pool_dry_run_does_not_enter_database_context(monkeypatch, capsys):
    cleanup = _load_script("cleanup_users_fixture", "scripts/cleanup_users.py")
    context_entries = []
    app = SimpleNamespace(
        config={"SQLALCHEMY_DATABASE_URI": "sqlite:////tmp/fixture_test.db"},
        app_context=lambda: context_entries.append("entered") or nullcontext(),
    )
    monkeypatch.setattr(cleanup, "create_app", lambda: app)
    monkeypatch.setattr(cleanup, "require_disposable_database", lambda *args, **kwargs: "fixture-test-db")
    monkeypatch.setenv("ENVIRONMENT", "local")

    assert cleanup.cleanup_and_seed_user_pool() == 0

    assert context_entries == []
    assert "Dry run: would prepare 16 disposable accounts" in capsys.readouterr().out


def test_demo_user_pool_apply_requires_separate_opt_in(monkeypatch):
    cleanup = _load_script("cleanup_users_apply_fixture", "scripts/cleanup_users.py")
    context_entries = []
    app = SimpleNamespace(
        config={"SQLALCHEMY_DATABASE_URI": "sqlite:////tmp/fixture_test.db"},
        app_context=lambda: context_entries.append("entered") or nullcontext(),
    )
    monkeypatch.setattr(cleanup, "create_app", lambda: app)
    monkeypatch.setattr(cleanup, "require_disposable_database", lambda *args, **kwargs: "fixture-test-db")
    monkeypatch.setenv("ENVIRONMENT", "local")
    monkeypatch.delenv("BOOSTUDY_ENABLE_DEMO_USER_POOL", raising=False)

    with pytest.raises(RuntimeError, match="BOOSTUDY_ENABLE_DEMO_USER_POOL"):
        cleanup.cleanup_and_seed_user_pool(apply=True, confirm_target="fixture-test-db")

    assert context_entries == []


def test_bot_v3_seed_creates_repeatable_qa_users_with_generated_ids(monkeypatch):
    seed = _load_script(
        "seed_bot_v3_acceptance_fixture",
        "scripts/seed_telegram_v3_acceptance_data.py",
    )
    users_by_name = {}
    next_id = [4100]

    class FixtureQuery:
        def filter_by(self, **filters):
            self.filters = filters
            return self

        def first(self):
            return users_by_name.get(self.filters["username"])

    class FixtureUser:
        query = FixtureQuery()

        def __init__(self, **values):
            self.__dict__.update(values)
            self.id = None
            self.password_hash = None

        def set_password(self, value):
            self.password_hash = f"hashed:{value}"

    class FixtureSession:
        def add(self, user):
            users_by_name[user.username] = user

        def flush(self):
            for user in users_by_name.values():
                if user.id is None:
                    next_id[0] += 1
                    user.id = next_id[0]

    monkeypatch.setattr(seed, "User", FixtureUser)
    monkeypatch.setattr(seed, "db", SimpleNamespace(session=FixtureSession()))

    creator = seed._ensure_qa_user("qa_bot_v3_creator", "teacher")
    repeated = seed._ensure_qa_user("qa_bot_v3_creator", "teacher")

    assert creator.id == 4101
    assert repeated is creator
    assert creator.id not in {1, 4, 29}
    assert creator.is_qa_pool and creator.is_demo_user and creator.must_change_password
    assert creator.password_hash and creator.password_hash.startswith("hashed:")


def test_bot_v3_seed_clears_external_telegram_destination(monkeypatch):
    seed = _load_script(
        "seed_bot_v3_profile_fixture",
        "scripts/seed_telegram_v3_acceptance_data.py",
    )

    class FixtureProfile:
        class Query:
            def filter_by(self, **filters):
                return self

            def first(self):
                return None

        query = Query()

        def __init__(self, **values):
            self.__dict__.update(values)

    added = []
    monkeypatch.setattr(seed, "UserProfile", FixtureProfile)
    monkeypatch.setattr(seed, "db", SimpleNamespace(session=SimpleNamespace(add=added.append)))
    new_user = SimpleNamespace(id=4101, profile=None)

    profile = seed._ensure_local_qa_profile(new_user)

    assert profile.telegram_chat_id is None
    assert profile.timezone == "Europe/Moscow"
    assert added == [profile]

    existing_profile = FixtureProfile(
        user_id=4101,
        telegram_chat_id=123456789,
        timezone="America/New_York",
    )
    existing_user = SimpleNamespace(id=4101, profile=existing_profile)
    assert seed._ensure_local_qa_profile(existing_user) is existing_profile
    assert existing_profile.telegram_chat_id is None
    assert existing_profile.timezone == "Europe/Moscow"


def test_disposable_database_gate_accepts_exact_allowlisted_target(tmp_path, monkeypatch):
    gate = _load_script("safety_gate_exact_fixture", "scripts/safety_gate.py")
    database_file = tmp_path / "boostudy_fixture_test.db"
    database_url = f"sqlite:///{database_file}"
    identity = gate.database_identity(database_url)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("BOOSTUDY_MUTATING_DATABASE_ALLOWLIST", identity)
    monkeypatch.setenv("BOOSTUDY_ALLOW_MUTATING_SCRIPTS", "1")

    assert gate.require_disposable_database(
        database_url,
        script_name="fixture-test.py",
        apply=True,
        confirm_target=identity,
    ) == identity


def test_disposable_database_gate_rejects_production_markers_and_wrong_confirmation(tmp_path, monkeypatch):
    gate = _load_script("safety_gate_reject_fixture", "scripts/safety_gate.py")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("BOOSTUDY_ALLOW_MUTATING_SCRIPTS", "1")

    production_file = tmp_path / "boostudy_prod_test.db"
    production_url = f"sqlite:///{production_file}"
    production_identity = gate.database_identity(production_url)
    monkeypatch.setenv("BOOSTUDY_MUTATING_DATABASE_ALLOWLIST", production_identity)
    with pytest.raises(RuntimeError, match="production-like database target"):
        gate.require_disposable_database(
            production_url,
            script_name="fixture-test.py",
            apply=True,
            confirm_target=production_identity,
        )

    test_file = tmp_path / "boostudy_fixture_test.db"
    test_url = f"sqlite:///{test_file}"
    test_identity = gate.database_identity(test_url)
    monkeypatch.setenv("BOOSTUDY_MUTATING_DATABASE_ALLOWLIST", test_identity)
    with pytest.raises(RuntimeError, match="exact database identity"):
        gate.require_disposable_database(
            test_url,
            script_name="fixture-test.py",
            apply=True,
            confirm_target="wrong-target",
        )


def test_atomic_file_write_keeps_backup_on_success_and_failure(tmp_path, monkeypatch):
    gate = _load_script("safety_gate_atomic_fixture", "scripts/safety_gate.py")
    target = tmp_path / "curriculum.json"
    target.write_text('{"version":1}', encoding="utf-8")

    backup = gate.atomic_write_with_backup(target, '{"version":2}')

    assert target.read_text(encoding="utf-8") == '{"version":2}'
    assert backup.read_text(encoding="utf-8") == '{"version":1}'

    target.write_text('{"version":3}', encoding="utf-8")

    def fail_replace(source, destination):
        raise OSError("fixture replace failure")

    monkeypatch.setattr(gate.os, "replace", fail_replace)
    with pytest.raises(OSError, match="fixture replace failure"):
        gate.atomic_write_with_backup(target, '{"version":4}')

    backups = list(tmp_path.glob("curriculum.json.*.bak"))
    assert target.read_text(encoding="utf-8") == '{"version":3}'
    assert len(backups) == 2
    assert any(path.read_text(encoding="utf-8") == '{"version":3}' for path in backups)
    assert not list(tmp_path.glob(".curriculum.json.*"))


class _AttachmentField(_QueryField):
    def isnot(self, value):
        return True

    def asc(self):
        return self


class _AttachmentQuery:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, *conditions):
        return self

    def order_by(self, *columns):
        return self

    def limit(self, count):
        return self

    def all(self):
        return self.rows


def _configure_attachment_downloader(monkeypatch, tmp_path, task, *, fail_commit=False):
    import app as app_package
    import app.models as app_models

    script = _load_script(
        f"download_attachments_fixture_{id(task)}",
        "scripts/download_all_task_attachments.py",
    )
    monkeypatch.syspath_prepend(str(REPO_ROOT / "scripts"))
    attachment_root = tmp_path / "attachments"
    attachment_root.mkdir()
    app = SimpleNamespace(
        config={
            "SQLALCHEMY_DATABASE_URI": "sqlite:////tmp/boostudy_fixture_test.db",
            "TASK_ATTACHMENTS_ROOT": str(attachment_root),
        },
        root_path=str(tmp_path),
        app_context=lambda: nullcontext(),
    )

    class FixtureTasks:
        attached_files = _AttachmentField()
        task_id = _AttachmentField()

    FixtureTasks.query = _AttachmentQuery([task])

    class FixtureSession:
        def __init__(self):
            self.commits = 0
            self.rollbacks = 0
            self.original_attached_files = task.attached_files

        def commit(self):
            self.commits += 1
            if fail_commit:
                raise RuntimeError("fixture database failure")

        def rollback(self):
            self.rollbacks += 1
            task.attached_files = self.original_attached_files

    session = FixtureSession()
    gate = _load_script(
        f"attachment_safety_gate_fixture_{id(task)}",
        "scripts/safety_gate.py",
    )
    monkeypatch.setattr(gate, "require_disposable_database", lambda *args, **kwargs: "fixture-target")
    monkeypatch.setattr(app_package, "create_app", lambda: app)
    monkeypatch.setattr(app_models, "Tasks", FixtureTasks)
    monkeypatch.setattr(app_models, "db", SimpleNamespace(session=session))
    monkeypatch.setitem(sys.modules, "safety_gate", gate)
    monkeypatch.setattr(sys, "argv", [
        "download_all_task_attachments.py", "--apply", "--confirm-target", "fixture-target",
    ])
    return script, attachment_root, session


def test_attachment_download_removes_partial_file_on_stream_failure(tmp_path, monkeypatch):
    task = SimpleNamespace(
        task_id=10,
        attached_files=json.dumps([{"url": "https://kompege.ru/files/task.pdf", "name": "task.pdf"}]),
    )
    script, attachment_root, session = _configure_attachment_downloader(monkeypatch, tmp_path, task)

    class BrokenResponse:
        def raise_for_status(self):
            return None

        def iter_content(self, chunk_size):
            yield b"partial"
            raise OSError("fixture stream interrupted")

    monkeypatch.setattr(script.requests, "get", lambda *args, **kwargs: BrokenResponse())
    monkeypatch.setattr(script.time, "sleep", lambda seconds: None)

    assert script.main() == 0

    assert session.commits == 0
    assert session.rollbacks == 0
    assert not list(attachment_root.rglob("*.*"))
    assert json.loads(task.attached_files) == [{"url": "https://kompege.ru/files/task.pdf", "name": "task.pdf"}]


def test_attachment_download_removes_new_file_when_database_commit_fails(tmp_path, monkeypatch):
    task = SimpleNamespace(
        task_id=10,
        attached_files=json.dumps([{"url": "https://kompege.ru/files/task.pdf", "name": "task.pdf"}]),
    )
    script, attachment_root, session = _configure_attachment_downloader(
        monkeypatch, tmp_path, task, fail_commit=True,
    )

    class GoodResponse:
        def raise_for_status(self):
            return None

        def iter_content(self, chunk_size):
            yield b"fixture attachment"

    monkeypatch.setattr(script.requests, "get", lambda *args, **kwargs: GoodResponse())
    monkeypatch.setattr(script.time, "sleep", lambda seconds: None)

    assert script.main() == 0

    assert session.commits == 1
    assert session.rollbacks == 1
    assert not list(attachment_root.rglob("*.*"))
    assert json.loads(task.attached_files) == [{"url": "https://kompege.ru/files/task.pdf", "name": "task.pdf"}]


def test_attachment_download_defaults_to_read_only_dry_run(tmp_path, monkeypatch, capsys):
    import app as app_package
    import app.models as app_models

    script = _load_script("download_attachments_dry_run_fixture", "scripts/download_all_task_attachments.py")
    monkeypatch.syspath_prepend(str(REPO_ROOT / "scripts"))
    attachment_root = tmp_path / "attachments"
    attachment_root.mkdir()
    task = SimpleNamespace(
        task_id=10,
        attached_files=json.dumps([{"url": "https://kompege.ru/files/task.pdf", "name": "task.pdf"}]),
    )

    class FixtureTasks:
        attached_files = _AttachmentField()
        task_id = _AttachmentField()

    FixtureTasks.query = _AttachmentQuery([task])
    session = SimpleNamespace(commits=0, commit=lambda: setattr(session, "commits", session.commits + 1))
    app = SimpleNamespace(
        config={
            "SQLALCHEMY_DATABASE_URI": "sqlite:////tmp/boostudy_fixture_test.db",
            "TASK_ATTACHMENTS_ROOT": str(attachment_root),
        },
        root_path=str(tmp_path),
        app_context=lambda: nullcontext(),
    )
    gate = _load_script("attachment_safety_gate_dry_fixture", "scripts/safety_gate.py")
    monkeypatch.setattr(gate, "require_disposable_database", lambda *args, **kwargs: "fixture-target")
    monkeypatch.setattr(app_package, "create_app", lambda: app)
    monkeypatch.setattr(app_models, "Tasks", FixtureTasks)
    monkeypatch.setattr(app_models, "db", SimpleNamespace(session=session))
    monkeypatch.setitem(sys.modules, "safety_gate", gate)
    monkeypatch.setattr(sys, "argv", ["download_all_task_attachments.py"])
    monkeypatch.setattr(script.requests, "get", lambda *args, **kwargs: pytest.fail("dry-run made an HTTP request"))

    assert script.main() == 0

    assert session.commits == 0
    assert list(attachment_root.iterdir()) == []
    assert "dry-run: файлы и БД не изменены" in capsys.readouterr().out


class _AnswerField(_QueryField):
    def __eq__(self, other):
        return self

    def in_(self, values):
        return self


class _AnswerQuery:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, *conditions):
        return self

    def order_by(self, *columns):
        return self

    def limit(self, count):
        return self

    def all(self):
        return self.rows


def _configure_answer_extractor(monkeypatch, task, *, apply=False, refresh_answer=None):
    script = _load_script(
        f"extract_answers_fixture_{id(task)}_{apply}_{refresh_answer}",
        "scripts/extract_answers.py",
    )

    class FixtureTasks:
        task_id = _AnswerField()
        answer = _AnswerField()

    class FixtureSession:
        def __init__(self):
            self.commits = 0
            self.rollbacks = 0

        def query(self, field):
            return _AnswerQuery([(task.task_id,)])

        def get(self, model, task_id):
            return task if task_id == task.task_id else None

        def refresh(self, refreshed_task):
            if refresh_answer is not None:
                refreshed_task.answer = refresh_answer

        def commit(self):
            self.commits += 1

        def rollback(self):
            self.rollbacks += 1

    session = FixtureSession()
    fake_app = SimpleNamespace(
        config={"SQLALCHEMY_DATABASE_URI": "sqlite:////tmp/boostudy_fixture_test.db"},
        app_context=lambda: nullcontext(),
    )
    playwright = SimpleNamespace(chromium=SimpleNamespace(
        launch=lambda **kwargs: SimpleNamespace(
            new_context=lambda **context_kwargs: SimpleNamespace(new_page=lambda: object()),
            close=lambda: None,
        ),
    ))

    class FixtureStealth:
        def use_sync(self, manager):
            return nullcontext(playwright)

    gate = _load_script(
        f"extract_safety_gate_fixture_{id(task)}_{apply}_{refresh_answer}",
        "scripts/safety_gate.py",
    )
    monkeypatch.setattr(gate, "require_disposable_database", lambda *args, **kwargs: "fixture-target")
    monkeypatch.setitem(sys.modules, "safety_gate", gate)
    monkeypatch.setattr(script, "create_app", lambda: fake_app)
    monkeypatch.setattr(script, "db", SimpleNamespace(session=session))
    monkeypatch.setattr(script, "Tasks", FixtureTasks)
    monkeypatch.setattr(script, "Stealth", FixtureStealth)
    monkeypatch.setattr(script, "sync_playwright", lambda: object())
    monkeypatch.setattr(script, "extract_answer_from_page", lambda page, url: "42")
    monkeypatch.setattr(script, "moscow_now", lambda: datetime(2026, 12, 5, 12, 0, 0))
    monkeypatch.setattr(script.time, "sleep", lambda seconds: None)
    return script, session


def test_answer_extraction_dry_run_does_not_write_answer(monkeypatch):
    task = SimpleNamespace(
        task_id=21,
        answer=None,
        source_url="https://kompege.ru/task/21",
        site_task_id=21,
        last_scraped=None,
    )
    script, session = _configure_answer_extractor(monkeypatch, task)

    script.main(apply=False, limit=1, task_ids=[21])

    assert task.answer is None
    assert task.last_scraped is None
    assert session.commits == 0
    assert session.rollbacks == 0


def test_answer_extraction_apply_writes_only_when_answer_is_still_empty(monkeypatch):
    task = SimpleNamespace(
        task_id=21,
        answer="",
        source_url="https://kompege.ru/task/21",
        site_task_id=21,
        last_scraped=None,
    )
    script, session = _configure_answer_extractor(monkeypatch, task)

    script.main(apply=True, limit=1, task_ids=[21], confirm_target="fixture-target")

    assert task.answer == "42"
    assert task.last_scraped == datetime(2026, 12, 5, 12, 0, 0)
    assert session.commits == 1
    assert session.rollbacks == 0


def test_answer_extraction_preserves_answer_written_before_refresh(monkeypatch):
    task = SimpleNamespace(
        task_id=21,
        answer="",
        source_url="https://kompege.ru/task/21",
        site_task_id=21,
        last_scraped=None,
    )
    script, session = _configure_answer_extractor(monkeypatch, task, apply=True, refresh_answer="already filled")

    script.main(apply=True, limit=1, task_ids=[21], confirm_target="fixture-target")

    assert task.answer == "already filled"
    assert task.last_scraped is None
    assert session.commits == 0


def _configure_telegram_demo(monkeypatch, *, fail_body=False):
    script = _load_script(
        f"telegram_demo_fixture_{fail_body}_{id(monkeypatch)}",
        "scripts/demo_telegram_next_2_1.py",
    )
    delivery_mode = [False]
    mode_changes = []
    app = SimpleNamespace(app_context=lambda: nullcontext())
    monkeypatch.setenv("BOOSTUDY_TELEGRAM_DEMO_ALLOWED_CHAT_ID", "99001")
    monkeypatch.setenv("BOOSTUDY_TELEGRAM_DEMO_ALLOWED_USER_ID", "99002")
    monkeypatch.setattr(script, "create_app", lambda: app)
    monkeypatch.setattr(script, "is_live_delivery_active", lambda: delivery_mode[0])

    def set_delivery_mode(enabled):
        delivery_mode[0] = enabled
        mode_changes.append(enabled)

    def demo_body():
        if fail_body:
            raise RuntimeError("fixture send failure")

    monkeypatch.setattr(script, "set_live_delivery_active", set_delivery_mode)
    monkeypatch.setattr(script, "_run_demo_body", demo_body)
    return script, delivery_mode, mode_changes


def test_telegram_demo_requires_exact_allowlisted_synthetic_target(monkeypatch):
    script, _, mode_changes = _configure_telegram_demo(monkeypatch)

    with pytest.raises(RuntimeError, match="explicit environment allowlist"):
        script.run_demo(99001, 99003)

    assert mode_changes == []


def test_telegram_demo_restores_delivery_mode_after_exception(monkeypatch):
    script, delivery_mode, mode_changes = _configure_telegram_demo(monkeypatch, fail_body=True)

    with pytest.raises(RuntimeError, match="fixture send failure"):
        script.run_demo(99001, 99002)

    assert mode_changes == [True, False]
    assert delivery_mode == [False]


def test_telegram_demo_restores_previously_enabled_delivery_mode(monkeypatch):
    script, delivery_mode, mode_changes = _configure_telegram_demo(monkeypatch)
    delivery_mode[0] = True

    script.run_demo(99001, 99002)

    assert mode_changes == [True, True]
    assert delivery_mode == [True]


class _SequenceSQL:
    def __init__(self, statement):
        self.statement = statement

    def format(self, *values):
        return self.statement.format(*values)

    def __str__(self):
        return self.statement


class _SequenceIdentifier:
    def __init__(self, *values):
        self.values = values

    def __str__(self):
        return ".".join(f'"{value}"' for value in self.values)


class _SequenceCursor:
    def __init__(self, connection):
        self.connection = connection
        self.pending_row = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def execute(self, query, params=None):
        statement = str(query)
        self.connection.statements.append((statement, params))
        if "information_schema.tables" in statement:
            table_name = params[0]
            self.pending_row = (table_name,) if table_name in self.connection.existing_tables else None
        elif statement.startswith("SELECT MAX("):
            self.pending_row = (self.connection.max_id,)
        elif "pg_get_serial_sequence" in statement:
            sequence_name = None if self.connection.missing_sequence else "public.Tasks_task_id_seq"
            self.pending_row = (sequence_name,)
        elif "setval(" in statement:
            self.pending_row = (params[1],)
        else:
            self.pending_row = None

    def fetchone(self):
        row, self.pending_row = self.pending_row, None
        return row


class _SequenceConnection:
    def __init__(self, *, existing_tables=("Tasks",), max_id=7, missing_sequence=False):
        self.existing_tables = set(existing_tables)
        self.max_id = max_id
        self.missing_sequence = missing_sequence
        self.autocommit = None
        self.statements = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = False
        self.cursor_instance = _SequenceCursor(self)

    def cursor(self):
        return self.cursor_instance

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


def _configure_sequence_repair(monkeypatch, *, missing_sequence=False):
    monkeypatch.syspath_prepend(str(REPO_ROOT / "scripts"))
    gate = _load_script(f"sequence_gate_fixture_{missing_sequence}_{id(monkeypatch)}", "scripts/safety_gate.py")
    monkeypatch.setitem(sys.modules, "safety_gate", gate)
    script = _load_script(f"sequence_repair_fixture_{missing_sequence}_{id(monkeypatch)}", "scripts/fix_sequences.py")
    connection = _SequenceConnection(missing_sequence=missing_sequence)
    connect_args = []
    monkeypatch.setattr(script.sql, "SQL", _SequenceSQL)
    monkeypatch.setattr(script.sql, "Identifier", _SequenceIdentifier)
    monkeypatch.setattr(
        script.psycopg2,
        "connect",
        lambda database_url, options: connect_args.append((database_url, options)) or connection,
    )
    database_url = "postgresql://127.0.0.1:5432/boostudy_fixture_test"
    monkeypatch.setenv("DATABASE_URL", database_url)
    return script, gate, connection, connect_args, database_url


def test_sequence_repair_dry_run_uses_read_only_connection(monkeypatch, capsys):
    script, _, connection, connect_args, _ = _configure_sequence_repair(monkeypatch)

    assert script.fix_sequences() == 0

    assert connect_args[0][1] == "-c default_transaction_read_only=on"
    assert connection.autocommit is False
    assert connection.commits == 0
    assert connection.rollbacks == 0
    assert not any("setval(" in statement for statement, _ in connection.statements)
    assert not any("LOCK TABLE" in statement or "pg_advisory_xact_lock" in statement for statement, _ in connection.statements)
    assert connection.closed
    assert "max=7, next=8" in capsys.readouterr().out


def test_sequence_repair_apply_uses_exact_target_lock_and_commit(monkeypatch):
    script, gate, connection, connect_args, database_url = _configure_sequence_repair(monkeypatch)
    identity = gate.database_identity(database_url)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("BOOSTUDY_MUTATING_DATABASE_ALLOWLIST", identity)
    monkeypatch.setenv("BOOSTUDY_CONFIRM_MUTATING_DATABASE", identity)
    monkeypatch.setenv("BOOSTUDY_ALLOW_MUTATING_SCRIPTS", "1")

    assert script.fix_sequences(apply=True, confirm_target=identity) == 0

    statements = [statement for statement, _ in connection.statements]
    assert connect_args[0][1] == ""
    assert any("pg_advisory_xact_lock" in statement for statement in statements)
    assert any("LOCK TABLE" in statement for statement in statements)
    assert any("setval(" in statement for statement in statements)
    assert connection.commits == 1
    assert connection.rollbacks == 0
    assert connection.closed


def test_sequence_repair_rolls_back_when_sequence_is_missing(monkeypatch):
    script, gate, connection, _, database_url = _configure_sequence_repair(
        monkeypatch, missing_sequence=True,
    )
    identity = gate.database_identity(database_url)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("BOOSTUDY_MUTATING_DATABASE_ALLOWLIST", identity)
    monkeypatch.setenv("BOOSTUDY_CONFIRM_MUTATING_DATABASE", identity)
    monkeypatch.setenv("BOOSTUDY_ALLOW_MUTATING_SCRIPTS", "1")

    assert script.fix_sequences(apply=True, confirm_target=identity) == 1

    assert connection.commits == 0
    assert connection.rollbacks == 1
    assert connection.closed


def _configure_duplicate_lesson_cleanup(monkeypatch, lessons, *, fail_commit=False):
    monkeypatch.syspath_prepend(str(REPO_ROOT / "scripts"))
    gate = _load_script(f"duplicate_lesson_gate_fixture_{id(lessons)}", "scripts/safety_gate.py")
    monkeypatch.setattr(gate, "require_disposable_database", lambda *args, **kwargs: "fixture-target")
    monkeypatch.setitem(sys.modules, "safety_gate", gate)
    script = _load_script(f"duplicate_lesson_cleanup_fixture_{id(lessons)}", "scripts/find_duplicate_lessons.py")

    class FixtureLesson:
        student_id = _QueryField()
        lesson_date = _QueryField()
        __table__ = SimpleNamespace(columns=[
            SimpleNamespace(name="lesson_id"),
            SimpleNamespace(name="student_id"),
            SimpleNamespace(name="lesson_date"),
            SimpleNamespace(name="topic"),
            SimpleNamespace(name="status"),
            SimpleNamespace(name="notes"),
            SimpleNamespace(name="homework"),
            SimpleNamespace(name="homework_status"),
            SimpleNamespace(name="homework_result_percent"),
        ])

    FixtureLesson.query = _AttachmentQuery(lessons)

    class FixtureStudent:
        query = SimpleNamespace(get=lambda student_id: SimpleNamespace(name="QA student"))

    class FixtureSession:
        def __init__(self):
            self.deleted = []
            self.commits = 0
            self.rollbacks = 0

        def delete(self, lesson):
            self.deleted.append(lesson)

        def commit(self):
            self.commits += 1
            if fail_commit:
                raise RuntimeError("fixture deletion failure")

        def rollback(self):
            self.rollbacks += 1

    session = FixtureSession()
    app = SimpleNamespace(
        config={"SQLALCHEMY_DATABASE_URI": "sqlite:////tmp/boostudy_fixture_test.db"},
        app_context=lambda: nullcontext(),
    )
    monkeypatch.setattr(script, "create_app", lambda: app)
    monkeypatch.setattr(script, "Lesson", FixtureLesson)
    monkeypatch.setattr(script, "Student", FixtureStudent)
    monkeypatch.setattr(script, "db", SimpleNamespace(session=session))
    return script, session


def _duplicate_lesson(lesson_id, lesson_date, *, status, topic="Graph Search"):
    return SimpleNamespace(
        lesson_id=lesson_id,
        student_id=77,
        lesson_date=lesson_date,
        topic=topic,
        status=status,
        notes="",
        homework="",
        homework_status="not_assigned",
        homework_result_percent=None,
    )


def test_duplicate_lesson_preview_uses_exact_timestamp_and_does_not_delete(monkeypatch, capsys):
    exact_time = datetime(2026, 12, 4, 10, 0, 0)
    lessons = [
        _duplicate_lesson(1, exact_time, status="planned", topic="Graph   Search"),
        _duplicate_lesson(2, exact_time, status="completed", topic="graph search"),
        _duplicate_lesson(3, datetime(2026, 12, 4, 10, 0, 30), status="completed"),
    ]
    script, session = _configure_duplicate_lesson_cleanup(monkeypatch, lessons)

    assert script.find_duplicate_lessons(dry_run=True) == 0

    output = capsys.readouterr().out
    assert "Найдено 1 групп дубликатов" in output
    assert "ID уроков: [1, 2]" in output
    assert "ID: 3 (оценка:" not in output
    assert session.deleted == []
    assert session.commits == 0


def test_duplicate_lesson_apply_requires_exact_candidate_ids_and_snapshot(tmp_path, monkeypatch, capsys):
    exact_time = datetime(2026, 12, 4, 10, 0, 0)
    lessons = [
        _duplicate_lesson(1, exact_time, status="planned"),
        _duplicate_lesson(2, exact_time, status="completed"),
        _duplicate_lesson(3, datetime(2026, 12, 4, 10, 0, 30), status="completed"),
    ]
    script, session = _configure_duplicate_lesson_cleanup(monkeypatch, lessons)
    monkeypatch.setattr(script.tempfile, "tempdir", str(tmp_path))

    assert script.find_duplicate_lessons(
        dry_run=False,
        confirm_target="fixture-target",
        max_delete=1,
        lesson_ids=[1],
        confirm_ids="1",
    ) == 0

    assert session.deleted == [lessons[0]]
    assert session.commits == 1
    assert session.rollbacks == 0
    output = capsys.readouterr().out
    snapshot_path = Path(output.split("Recovery snapshot: ", 1)[1].strip())
    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    assert [entry["lesson_id"] for entry in snapshot] == [1]
    assert snapshot_path.parent == tmp_path


def test_duplicate_lesson_apply_rejects_non_candidate_or_wrong_confirmation(monkeypatch):
    exact_time = datetime(2026, 12, 4, 10, 0, 0)
    lessons = [
        _duplicate_lesson(1, exact_time, status="planned"),
        _duplicate_lesson(2, exact_time, status="completed"),
        _duplicate_lesson(3, datetime(2026, 12, 4, 10, 0, 30), status="completed"),
    ]
    script, session = _configure_duplicate_lesson_cleanup(monkeypatch, lessons)

    result = script.find_duplicate_lessons(
        dry_run=False,
        confirm_target="fixture-target",
        max_delete=1,
        lesson_ids=[3],
        confirm_ids="3",
    )

    assert result == 2
    assert session.deleted == []
    assert session.commits == 0


def test_duplicate_lesson_commit_failure_rolls_back_and_keeps_snapshot(tmp_path, monkeypatch, capsys):
    exact_time = datetime(2026, 12, 4, 10, 0, 0)
    lessons = [
        _duplicate_lesson(1, exact_time, status="planned"),
        _duplicate_lesson(2, exact_time, status="completed"),
    ]
    script, session = _configure_duplicate_lesson_cleanup(monkeypatch, lessons, fail_commit=True)
    monkeypatch.setattr(script.tempfile, "tempdir", str(tmp_path))

    result = script.find_duplicate_lessons(
        dry_run=False,
        confirm_target="fixture-target",
        max_delete=1,
        lesson_ids=[1],
        confirm_ids="1",
    )

    assert result == 1
    assert session.deleted == [lessons[0]]
    assert session.commits == 1
    assert session.rollbacks == 1
    output = capsys.readouterr().err
    snapshot_path = Path(output.split("recovery snapshot retained at ", 1)[1].strip().rstrip("."))
    assert snapshot_path.is_file()
    assert [entry["lesson_id"] for entry in json.loads(snapshot_path.read_text(encoding="utf-8"))] == [1]
