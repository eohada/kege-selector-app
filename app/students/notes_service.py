"""Shared storage and revision checks for the student profile's notes."""
import hashlib
import hmac


class NotesConflict(ValueError):
    pass


def notes_version(value):
    return hashlib.sha256((value or '').encode('utf-8')).hexdigest()


def write_student_notes(student, value, *, expected_version=None):
    if expected_version is not None and not hmac.compare_digest(notes_version(student.notes), expected_version):
        raise NotesConflict('notes_changed')
    student.notes = value
    return notes_version(value)
