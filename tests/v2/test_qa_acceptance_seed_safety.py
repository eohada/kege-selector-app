from __future__ import annotations

import json
import secrets
import stat
from types import SimpleNamespace

import pytest

from app.models import User, db
from app.qa.acceptance_seed import QASeedSafetyError, QACredentials, assert_qa_namespace_is_safe
from scripts.manage_qa_accounts import _assert_database_target, _write_credentials_file


def test_reserved_non_qa_identity_is_not_taken_over(app):
    with app.app_context():
        db.session.add(User(
            username="qa_accept_teacher",
            email="qa.accept.teacher@qa.example.invalid",
            role="tutor",
            is_qa_pool=False,
            is_demo_user=False,
        ))
        db.session.commit()

        with pytest.raises(QASeedSafetyError, match="expected QA markers"):
            assert_qa_namespace_is_safe()


def test_production_database_must_match_explicit_postgresql_target():
    app_stub = SimpleNamespace(config={
        "ENVIRONMENT": "production",
        "SQLALCHEMY_DATABASE_URI": "postgresql://localhost/boostudy_prod",
    })

    with pytest.raises(RuntimeError, match="does not match"):
        _assert_database_target(app_stub, "production", "db", "boostudy_prod")


def test_credentials_file_and_directory_are_private(tmp_path):
    target = tmp_path / "private" / "credentials.json"
    creds = QACredentials(
        "qa_accept_teacher", secrets.token_urlsafe(24),
        "qa_accept_student", secrets.token_urlsafe(24),
        secrets.token_urlsafe(24),
    )

    _write_credentials_file(str(target), creds)

    assert stat.S_IMODE(target.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["teacher"]["username"] == "qa_accept_teacher"
    assert payload["student"]["username"] == "qa_accept_student"
