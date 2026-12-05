"""Read-only ownership checks for the local Pocket OS QA lesson fixture."""


class FixtureOwnershipError(RuntimeError):
    pass


def verify_fixture_ownership(
    *,
    lesson,
    teacher_user,
    student_user,
    student_profile,
    expected_teacher_username: str,
    expected_student_username: str,
) -> None:
    """Require the exact synthetic teacher/student pair to own the lesson."""
    if not lesson or not teacher_user or not student_user or not student_profile:
        raise FixtureOwnershipError('Configured QA lesson and both synthetic profiles must exist.')
    if teacher_user.username != expected_teacher_username or student_user.username != expected_student_username:
        raise FixtureOwnershipError('Configured QA usernames do not match the database records.')
    if (teacher_user.role or '').strip().lower() not in {'teacher', 'tutor'}:
        raise FixtureOwnershipError('Configured QA teacher account has the wrong role.')
    if (student_user.role or '').strip().lower() != 'student':
        raise FixtureOwnershipError('Configured QA student account has the wrong role.')
    if not teacher_user.is_active or not student_user.is_active or not student_profile.is_active:
        raise FixtureOwnershipError('Configured QA accounts and student profile must be active.')
    if student_profile.user_id != student_user.id or lesson.student_id != student_profile.student_id:
        raise FixtureOwnershipError('Configured QA lesson is not assigned to the synthetic student.')
    if lesson.teacher_id != teacher_user.id or student_profile.mentor_id != teacher_user.id:
        raise FixtureOwnershipError('Configured QA lesson is not assigned to the synthetic teacher.')
