"""Helpers for reading Flask-Login IDs from legacy and versioned sessions."""


def parse_login_session_user_id(value: object) -> int | None:
    """Return the numeric user ID from ``id`` or ``id:session_version``."""
    if value is None:
        return None

    user_id_text, separator, version_text = str(value).partition(":")
    if not user_id_text.isdecimal():
        return None
    if separator and not version_text.isdecimal():
        return None

    user_id = int(user_id_text)
    return user_id if user_id > 0 else None
