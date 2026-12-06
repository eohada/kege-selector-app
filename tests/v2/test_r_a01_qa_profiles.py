from __future__ import annotations

import stat
import uuid

import pytest

from core.db_models import (
    Lesson,
    LessonTask,
    Student,
    Tasks,
    TeacherStudent,
    User,
    UserProfile,
    db,
)
from scripts.r_a01_qa_profiles import (
    _require_production_operator,
    provision_qa_pair,
    read_private_credentials,
    revoke_qa_pair,
)


def test_qa_pair_is_private_nonprivileged_and_revocable(app, tmp_path):
    run_id = uuid.uuid4().hex
    credential_dir = tmp_path / "qa-credentials"

    with app.app_context():
        pair = provision_qa_pair(run_id, credential_dir)
        credentials = read_private_credentials(run_id, credential_dir)

        teacher = db.session.get(User, pair.teacher_id)
        student_user = db.session.get(User, pair.student_user_id)
        student = db.session.get(Student, pair.student_profile_id)
        lesson = db.session.get(Lesson, pair.lesson_id)
        task = db.session.get(Tasks, pair.task_id)
        assignment = db.session.get(LessonTask, pair.lesson_task_id)
        teacher_profile = UserProfile.query.filter_by(user_id=teacher.id).one()
        student_user_profile = UserProfile.query.filter_by(user_id=student_user.id).one()

        assert teacher.role == "teacher" and student_user.role == "student"
        assert teacher.is_active is True and student_user.is_active is True
        assert teacher.email is None and student_user.email is None
        assert teacher.telegram_id is None and teacher.telegram_chat_id is None
        assert student_user.telegram_id is None and student_user.telegram_chat_id is None
        assert teacher_profile.telegram_chat_id is None
        assert student_user_profile.telegram_chat_id is None
        assert teacher_profile.telegram_notifications_enabled is False
        assert student_user_profile.telegram_notifications_enabled is False
        assert student.email is None and student.phone is None
        assert student.mentor_id == teacher.id
        assert TeacherStudent.query.filter_by(
            teacher_id=teacher.id, student_id=student_user.id, status="active"
        ).count() == 1
        assert lesson.topic == f"R-A01 QA {run_id}"
        assert lesson.status == "planned"
        assert "Synthetic lesson" in lesson.content
        assert task.source_key == f"r-a01-qa:{run_id}"
        assert task.created_by_id == teacher.id and task.is_active is True
        assert assignment.lesson_id == lesson.lesson_id
        assert assignment.task_id == task.task_id
        assert assignment.is_visible_to_student is True
        assert teacher.check_password(credentials["teacher"]["password"]) is True
        assert student_user.check_password(credentials["student"]["password"]) is True
        assert len(credentials["teacher"]["password"]) >= 40
        assert len(credentials["student"]["password"]) >= 40
        assert stat.S_IMODE(pair.credential_file.stat().st_mode) == 0o600
        assert set(pair.public_summary("provisioned")).isdisjoint(
            {"password", "teacher_password", "student_password"}
        )

        old_teacher_password = credentials["teacher"]["password"]
        old_student_password = credentials["student"]["password"]
        result = revoke_qa_pair(run_id, credential_dir)

        db.session.expire_all()
        teacher = db.session.get(User, pair.teacher_id)
        student_user = db.session.get(User, pair.student_user_id)
        lesson = db.session.get(Lesson, pair.lesson_id)
        task = db.session.get(Tasks, pair.task_id)
        assignment = db.session.get(LessonTask, pair.lesson_task_id)
        assert result["run_id"] == run_id
        assert teacher.is_active is False and student_user.is_active is False
        assert teacher.session_version == 1 and student_user.session_version == 1
        assert teacher.check_password(old_teacher_password) is False
        assert student_user.check_password(old_student_password) is False
        assert lesson.status == "cancelled"
        assert task.is_active is False
        assert assignment.is_visible_to_student is False
        assert assignment.status == "cancelled"
        assert not pair.credential_file.exists()


def test_qa_cleanup_refuses_unknown_run_without_touching_data(app):
    with app.app_context(), pytest.raises(ValueError):
        revoke_qa_pair(uuid.uuid4().hex)


def test_production_provisioning_requires_explicit_confirmation():
    with pytest.raises(PermissionError):
        _require_production_operator(False)
