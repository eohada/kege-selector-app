from __future__ import annotations

import ast
from pathlib import Path

import pytest

from scripts.runtime_task_contract import (
    ContractError,
    _literal_payload_shape,
    _parse_signature,
    _producers,
    _task_definitions,
    check_bidirectional_compatibility,
    check_compatibility,
)


def test_signature_parser_checks_positional_and_keyword_payload_shapes():
    signature = _parse_signature("(lesson_id, target_revision, *, force=False)")

    signature.bind(11, "rev-a")
    signature.bind(11, "rev-a", force=True)
    with pytest.raises(TypeError):
        signature.bind(11)
    with pytest.raises(TypeError):
        signature.bind(11, "rev-a", unknown=True)


def test_payload_shape_reads_names_without_evaluating_values():
    delay = ast.parse("task.delay(lesson_id, revision, force=True)").body[0].value
    async_call = ast.parse(
        "task.apply_async(args=[lesson_id, revision], kwargs={'force': True}, retry=False)"
    ).body[0].value

    assert _literal_payload_shape(delay, "delay") == (2, ("force",))
    assert _literal_payload_shape(async_call, "apply_async") == (2, ("force",))


def test_producer_extraction_resolves_task_alias_and_rejects_bad_shape(tmp_path: Path):
    task_dir = tmp_path / "app" / "tasks"
    task_dir.mkdir(parents=True)
    (tmp_path / "celery_app.py").write_text(
        "CELERY_TASK_MODULES = ['app.tasks.board']\n",
        encoding="utf-8",
    )
    (tmp_path / "app" / "routes.py").write_text(
        "from app.tasks.board import persist_snapshot as board_task\n"
        "def enqueue(lesson_id, revision):\n"
        "    board_task.delay(lesson_id, revision)\n",
        encoding="utf-8",
    )
    (task_dir / "board.py").write_text(
        "@celery.task(name='app.tasks.board.persist_cached_board_snapshot_task')\n"
        "def persist_snapshot(lesson_id, target_revision):\n"
        "    return None\n",
        encoding="utf-8",
    )
    signatures, task_symbols = _task_definitions(tmp_path)

    producers = _producers(tmp_path, signatures, task_symbols)
    assert producers == [{
        "task": "app.tasks.board.persist_cached_board_snapshot_task",
        "method": "delay",
        "positional_count": 2,
        "keyword_names": [],
        "bound_parameters": ["lesson_id", "target_revision"],
        "source": "app/routes.py:3",
    }]

    (tmp_path / "app" / "routes.py").write_text(
        "from app.tasks.board import persist_snapshot as board_task\n"
        "board_task.delay(lesson_id)\n",
        encoding="utf-8",
    )
    with pytest.raises(ContractError, match="payload shape is incompatible"):
        _producers(tmp_path, signatures, task_symbols)


def test_candidate_worker_must_accept_web_and_beat_payloads():
    producer = {
        "schema_version": 1,
        "web_producers": [{
            "task": "app.tasks.board.persist_snapshot",
            "positional_count": 2,
            "keyword_names": [],
            "bound_parameters": ["lesson_id", "target_revision"],
        }],
        "beat_producers": [],
    }
    worker = {
        "schema_version": 1,
        "tasks": {"app.tasks.board.persist_snapshot": "(lesson_id, target_revision)"},
    }

    check_compatibility(producer, worker)
    worker["tasks"]["app.tasks.board.persist_snapshot"] = "(lesson_id)"
    with pytest.raises(ContractError, match="payload contract differs"):
        check_compatibility(producer, worker)


def test_rollback_bundle_must_accept_new_release_payloads_too():
    active = {
        "schema_version": 1,
        "tasks": {"app.tasks.board.persist_snapshot": "(lesson_id)"},
        "web_producers": [{
            "task": "app.tasks.board.persist_snapshot",
            "positional_count": 1,
            "keyword_names": [],
            "bound_parameters": ["lesson_id"],
        }],
        "beat_producers": [],
    }
    candidate = {
        "schema_version": 1,
        "tasks": {"app.tasks.board.persist_snapshot": "(lesson_id, target_revision=None)"},
        "web_producers": [{
            "task": "app.tasks.board.persist_snapshot",
            "positional_count": 2,
            "keyword_names": [],
            "bound_parameters": ["lesson_id", "target_revision"],
        }],
        "beat_producers": [],
    }

    with pytest.raises(ContractError, match="payload contract differs"):
        check_bidirectional_compatibility(candidate, active)


def test_contract_digest_ignores_source_line_numbers(tmp_path: Path):
    (tmp_path / "celery_app.py").write_text(
        "CELERY_TASK_MODULES = ['app.tasks.board']\n",
        encoding="utf-8",
    )
    (tmp_path / "app" / "tasks").mkdir(parents=True)
    (tmp_path / "app" / "tasks" / "board.py").write_text(
        "@celery.task(name='app.tasks.board.persist_snapshot')\n"
        "def persist_snapshot(lesson_id):\n"
        "    return None\n",
        encoding="utf-8",
    )
    (tmp_path / "app" / "routes.py").write_text(
        "from app.tasks.board import persist_snapshot\n"
        "persist_snapshot.delay(lesson_id)\n",
        encoding="utf-8",
    )

    from scripts.runtime_task_contract import export_contract

    first = export_contract(tmp_path)
    (tmp_path / "app" / "routes.py").write_text(
        "from app.tasks.board import persist_snapshot\n\n"
        "persist_snapshot.delay(lesson_id)\n",
        encoding="utf-8",
    )
    second = export_contract(tmp_path)
    assert first["web_producers"] != second["web_producers"]
    assert first["contract_sha256"] == second["contract_sha256"]


def test_dynamic_task_payloads_fail_closed():
    call = ast.parse("task.apply_async(args=build_args())").body[0].value
    with pytest.raises(ContractError, match="dynamic Celery apply_async args"):
        _literal_payload_shape(call, "apply_async")
