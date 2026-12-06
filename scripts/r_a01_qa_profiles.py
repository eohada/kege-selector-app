#!/usr/bin/env python3
"""Provision and revoke isolated production QA identities without outbound contacts."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shlex
import stat
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from core.db_models import (
    Lesson,
    LessonTask,
    Student,
    Tasks,
    TeacherProfile,
    TeacherStudent,
    User,
    UserProfile,
    db,
)


RUN_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")
CREDENTIAL_DIR = Path("/dev/shm/boostudy-r-a01-qa")
QA_SOURCE = "r-a01-qa"
QA_TIMEZONE = "Asia/Tomsk"


@dataclass(frozen=True)
class ProvisionedPair:
    run_id: str
    teacher_username: str
    student_username: str
    teacher_id: int
    student_user_id: int
    student_profile_id: int
    lesson_id: int
    task_id: int
    lesson_task_id: int
    credential_file: Path

    def public_summary(self, status: str) -> dict[str, Any]:
        return {
            "status": status,
            "run_id": self.run_id,
            "teacher_username": self.teacher_username,
            "teacher_id": self.teacher_id,
            "student_username": self.student_username,
            "student_user_id": self.student_user_id,
            "student_profile_id": self.student_profile_id,
            "lesson_id": self.lesson_id,
            "task_id": self.task_id,
            "lesson_task_id": self.lesson_task_id,
            "credential_file": str(self.credential_file),
        }


def _validated_run_id(run_id: str) -> str:
    normalized = str(run_id).replace("-", "").lower()
    if not RUN_ID_PATTERN.fullmatch(normalized):
        raise ValueError("run_id must be a UUID")
    return normalized


def _credential_path(credentials_dir: Path, run_id: str) -> Path:
    return credentials_dir / f"{_validated_run_id(run_id)}.json"


def _prepare_private_directory(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
        raise PermissionError("credential directory is not an owned directory")
    if stat.S_IMODE(info.st_mode) != 0o700:
        os.chmod(path, 0o700)
    if stat.S_IMODE(path.stat().st_mode) != 0o700:
        raise PermissionError("credential directory permissions are not private")


def _write_private_credentials(path: Path, payload: dict[str, Any]) -> None:
    _prepare_private_directory(path.parent)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    flags |= getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(path, 0o600)
    except Exception:
        try:
            os.close(descriptor)
        except OSError:
            pass
        path.unlink(missing_ok=True)
        raise


def read_private_credentials(run_id: str, credentials_dir: Path = CREDENTIAL_DIR) -> dict[str, Any]:
    path = _credential_path(credentials_dir, run_id)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
        raise PermissionError("credential file is not an owned regular file")
    if stat.S_IMODE(info.st_mode) != 0o600:
        raise PermissionError("credential file permissions are not private")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("run_id") != _validated_run_id(run_id):
        raise ValueError("credential file run_id does not match")
    return payload


def _remove_private_credentials(path: Path) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
        raise PermissionError("refusing to remove an unowned credential file")
    path.unlink()


def provision_qa_pair(
    run_id: str | None = None,
    credentials_dir: Path = CREDENTIAL_DIR,
) -> ProvisionedPair:
    run_id = _validated_run_id(run_id or uuid.uuid4().hex)
    teacher_username = f"rqa_t_{run_id}"
    student_username = f"rqa_s_{run_id}"
    credential_file = _credential_path(credentials_dir, run_id)
    if credential_file.exists() or credential_file.is_symlink():
        raise FileExistsError("credentials already exist for this QA run")

    marker = f"{QA_SOURCE}:{run_id}"
    teacher_password = secrets.token_urlsafe(36)
    student_password = secrets.token_urlsafe(36)
    now = datetime.now(timezone.utc)
    prompt = "Напишите программу на Python, которая выводит число 42."

    db.session.rollback()
    try:
        with db.session.begin():
            if User.query.filter(User.username.in_((teacher_username, student_username))).first():
                raise ValueError("QA usernames already exist; refusing to reuse identities")

            teacher = User(
                username=teacher_username,
                email=None,
                role="teacher",
                is_active=True,
                must_change_password=False,
                session_version=0,
                timezone_mode="manual",
                timezone_iana=QA_TIMEZONE,
                about_me=f"{marker}: synthetic teacher",
                telegram_id=None,
                telegram_chat_id=None,
            )
            teacher.set_password(teacher_password)
            student_user = User(
                username=student_username,
                email=None,
                role="student",
                is_active=True,
                must_change_password=False,
                session_version=0,
                timezone_mode="manual",
                timezone_iana=QA_TIMEZONE,
                about_me=f"{marker}: synthetic student",
                telegram_id=None,
                telegram_chat_id=None,
            )
            student_user.set_password(student_password)
            db.session.add_all((teacher, student_user))
            db.session.flush()

            teacher_profile = UserProfile(
                user_id=teacher.id,
                timezone=QA_TIMEZONE,
                telegram_chat_id=None,
                telegram_notifications_enabled=False,
                internal_notes=marker,
            )
            student_profile_user = UserProfile(
                user_id=student_user.id,
                timezone=QA_TIMEZONE,
                telegram_chat_id=None,
                telegram_notifications_enabled=False,
                internal_notes=marker,
            )
            teacher_profile_record = TeacherProfile(
                user_id=teacher.id,
                bio=marker,
                specialization="Python QA",
            )
            student_profile = Student(
                user_id=student_user.id,
                name=f"Synthetic QA {run_id[:8]}",
                mentor_id=teacher.id,
                phone=None,
                email=None,
                telegram=None,
                telegram_username=None,
                discord_id=None,
                lessons_balance=0,
                notes=marker,
            )
            db.session.add_all(
                (teacher_profile, student_profile_user, teacher_profile_record, student_profile)
            )
            db.session.flush()

            relation = TeacherStudent(
                teacher_id=teacher.id,
                student_id=student_user.id,
                status="active",
            )
            lesson = Lesson(
                student_id=student_profile.student_id,
                teacher_id=teacher.id,
                subject="Python",
                lesson_date=now + timedelta(days=1),
                duration=30,
                status="planned",
                lesson_type="regular",
                topic=f"R-A01 QA {run_id}",
                content=(
                    f"Synthetic lesson {marker}. Practice only; no real student data.\n\n"
                    "Run the supplied Python task and verify its output."
                ),
                homework="Print the value 42 using Python.",
                homework_status="assigned",
                materials=[],
            )
            db.session.add_all((relation, lesson))
            db.session.flush()

            task_number = 900_000 + (int(run_id[:8], 16) % 100_000)
            task = Tasks(
                course_id=None,
                bank_category="practice",
                task_number=task_number,
                source_name="R-A01 synthetic QA",
                source_key=f"{QA_SOURCE}:{run_id}",
                content_fingerprint=hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                prototype_status="unreviewed",
                ingest_status="ready",
                content_html=f"<p data-qa-run=\"{run_id}\">{prompt}</p>",
                answer="42",
                created_by_id=teacher.id,
                bank_origin="manual",
                starter_code="print(40 + 2)",
                answer_spec={"type": "code", "prompt": prompt, "language": "python"},
                is_active=True,
                max_score=1,
            )
            db.session.add(task)
            db.session.flush()

            lesson_task = LessonTask(
                lesson_id=lesson.lesson_id,
                task_id=task.task_id,
                assignment_type="homework",
                is_visible_to_student=True,
                is_answer_visible_to_student=False,
                status="pending",
                notes=marker,
            )
            db.session.add(lesson_task)
            db.session.flush()

            credential_payload = {
                "schema_version": 1,
                "run_id": run_id,
                "teacher": {
                    "username": teacher_username,
                    "password": teacher_password,
                    "user_id": teacher.id,
                },
                "student": {
                    "username": student_username,
                    "password": student_password,
                    "user_id": student_user.id,
                },
                "student_profile_id": student_profile.student_id,
                "lesson_id": lesson.lesson_id,
                "task_id": task.task_id,
                "lesson_task_id": lesson_task.lesson_task_id,
            }
            _write_private_credentials(credential_file, credential_payload)

        return ProvisionedPair(
            run_id=run_id,
            teacher_username=teacher_username,
            student_username=student_username,
            teacher_id=teacher.id,
            student_user_id=student_user.id,
            student_profile_id=student_profile.student_id,
            lesson_id=lesson.lesson_id,
            task_id=task.task_id,
            lesson_task_id=lesson_task.lesson_task_id,
            credential_file=credential_file,
        )
    except Exception:
        db.session.rollback()
        _remove_private_credentials(credential_file)
        raise


def revoke_qa_pair(run_id: str, credentials_dir: Path = CREDENTIAL_DIR) -> dict[str, int | str]:
    run_id = _validated_run_id(run_id)
    teacher_username = f"rqa_t_{run_id}"
    student_username = f"rqa_s_{run_id}"
    marker = f"{QA_SOURCE}:{run_id}"

    db.session.rollback()
    with db.session.begin():
        teacher = User.query.filter_by(username=teacher_username).with_for_update().one_or_none()
        student_user = User.query.filter_by(username=student_username).with_for_update().one_or_none()
        if not teacher or not student_user:
            raise ValueError("QA identities were not both found; refusing cleanup")
        if teacher.role != "teacher" or student_user.role != "student":
            raise ValueError("QA identity roles do not match; refusing cleanup")
        if teacher.about_me != f"{marker}: synthetic teacher" or student_user.about_me != f"{marker}: synthetic student":
            raise ValueError("QA ownership marker does not match; refusing cleanup")
        if any(
            user.email is not None or user.telegram_id is not None or user.telegram_chat_id is not None
            for user in (teacher, student_user)
        ):
            raise ValueError("QA identity has an external contact; refusing cleanup")

        teacher_profile = UserProfile.query.filter_by(user_id=teacher.id).with_for_update().one_or_none()
        student_user_profile = UserProfile.query.filter_by(user_id=student_user.id).with_for_update().one_or_none()
        teacher_role_profile = TeacherProfile.query.filter_by(user_id=teacher.id).with_for_update().one_or_none()
        student_profile = Student.query.filter_by(user_id=student_user.id).with_for_update().one_or_none()
        if (
            not teacher_profile
            or not student_user_profile
            or not teacher_role_profile
            or not student_profile
            or teacher_profile.internal_notes != marker
            or student_user_profile.internal_notes != marker
            or teacher_role_profile.bio != marker
            or student_profile.notes != marker
            or student_profile.mentor_id != teacher.id
        ):
            raise ValueError("QA profile ownership could not be proven; refusing cleanup")
        if any(
            profile.telegram_chat_id is not None
            or profile.phone is not None
            or profile.telegram_notifications_enabled is not False
            for profile in (teacher_profile, student_user_profile)
        ) or student_profile.email is not None or student_profile.phone is not None:
            raise ValueError("QA profile has an external contact; refusing cleanup")

        relation = TeacherStudent.query.filter_by(
            teacher_id=teacher.id,
            student_id=student_user.id,
        ).with_for_update().one_or_none()
        if not relation:
            raise ValueError("QA relationship is missing; refusing cleanup")

        lessons = Lesson.query.filter_by(
            teacher_id=teacher.id,
            student_id=student_profile.student_id,
            topic=f"R-A01 QA {run_id}",
        ).with_for_update().all()
        if len(lessons) != 1:
            raise ValueError("expected exactly one owned QA lesson; refusing cleanup")
        lesson = lessons[0]
        tasks = Tasks.query.filter_by(
            created_by_id=teacher.id,
            source_key=f"{QA_SOURCE}:{run_id}",
        ).with_for_update().all()
        if len(tasks) != 1:
            raise ValueError("expected exactly one owned QA task; refusing cleanup")
        task = tasks[0]

        lesson_tasks = LessonTask.query.filter_by(
            lesson_id=lesson.lesson_id,
            task_id=task.task_id,
        ).with_for_update().all()
        if len(lesson_tasks) != 1:
            raise ValueError("expected exactly one QA assignment; refusing cleanup")

        relation.status = "inactive"
        lesson.status = "cancelled"
        task.is_active = False
        for assignment in lesson_tasks:
            assignment.is_visible_to_student = False
            assignment.status = "cancelled"

        for user, profile in ((teacher, teacher_profile), (student_user, student_user_profile)):
            user.is_active = False
            user.session_version = int(user.session_version or 0) + 1
            user.must_change_password = True
            user.set_password(secrets.token_urlsafe(48))
            user.email = None
            user.telegram_id = None
            user.telegram_chat_id = None
            profile.telegram_chat_id = None
            profile.telegram_notifications_enabled = False

    credential_file = _credential_path(credentials_dir, run_id)
    _remove_private_credentials(credential_file)
    return {
        "run_id": run_id,
        "teacher_id": teacher.id,
        "student_user_id": student_user.id,
        "lesson_id": lesson.lesson_id,
        "task_id": task.task_id,
    }


def _is_tmpfs_shm() -> bool:
    try:
        for line in Path("/proc/mounts").read_text(encoding="utf-8").splitlines():
            parts = shlex.split(line)
            if len(parts) >= 3 and parts[1] == "/dev/shm" and parts[2] == "tmpfs":
                return True
    except OSError:
        return False
    return False


def _require_production_operator(confirmed: bool) -> None:
    if not confirmed:
        raise PermissionError("explicit production confirmation is required")
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        raise PermissionError("only root on the production server may run this command")
    if os.environ.get("ENVIRONMENT", "").strip().lower() != "production":
        raise PermissionError("ENVIRONMENT must be production")
    if os.environ.get("FLASK_ENV", "").strip().lower() != "production":
        raise PermissionError("FLASK_ENV must be production")
    if os.environ.get("APP_URL", "").strip().rstrip("/") != "https://boostudy.ru":
        raise PermissionError("APP_URL does not identify BooStudy production")
    if not _is_tmpfs_shm():
        raise PermissionError("/dev/shm is not a verified tmpfs for ephemeral credentials")


def _create_production_app():
    os.environ["AUTO_DB_SCHEMA_SYNC"] = "0"
    os.environ["DISABLE_BACKGROUND_WORKERS"] = "1"
    os.environ["BOOSTUDY_BACKGROUND_WORKERS_ENABLED"] = "0"
    from app import create_app

    app = create_app()
    from sqlalchemy.engine import make_url

    url = make_url(app.config.get("SQLALCHEMY_DATABASE_URI", ""))
    if url.get_backend_name() not in {"postgresql", "postgres"}:
        raise RuntimeError("QA provisioning requires the production PostgreSQL database")
    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    provision_parser = subparsers.add_parser("provision", help="create one isolated synthetic pair")
    provision_parser.add_argument("--confirm-production", action="store_true")
    provision_parser.add_argument("--run-id", help="optional UUID; generated when omitted")
    revoke_parser = subparsers.add_parser("revoke", help="disable the pair and cancel its owned QA lesson")
    revoke_parser.add_argument("--confirm-production", action="store_true")
    revoke_parser.add_argument("--run-id", required=True)
    args = parser.parse_args(argv)

    try:
        _require_production_operator(args.confirm_production)
        app = _create_production_app()
        with app.app_context():
            if args.command == "provision":
                pair = provision_qa_pair(args.run_id)
                print(json.dumps(pair.public_summary("provisioned"), sort_keys=True))
            else:
                summary = revoke_qa_pair(args.run_id)
                print(json.dumps({"status": "revoked", **summary}, sort_keys=True))
        return 0
    except Exception as exc:
        # Do not include database exception text or any credential-bearing context.
        print(f"R-A01 QA operation failed ({type(exc).__name__}); details omitted.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
