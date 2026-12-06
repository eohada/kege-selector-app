import pytest

from app.runtime_state import _migration_heads_are_ready


def test_current_migration_head_is_ready():
    assert _migration_heads_are_ready({'current-head'}, {'current-head'})


@pytest.mark.parametrize(
    'revision',
    [
        'timespace_personal_calendar_20261125',
        'timespace_reminder_engine_20261125',
        'time_engine_recurring_fold_20261126',
    ],
)
def test_previous_slot_accepts_additive_timespace_heads(revision):
    assert _migration_heads_are_ready({revision}, {'admin_support_head'})


def test_unknown_forward_migration_head_is_not_ready():
    assert not _migration_heads_are_ready({'unknown-head'}, {'admin_support_head'})


def test_multiple_applied_heads_are_not_implicitly_accepted():
    assert not _migration_heads_are_ready(
        {'timespace_personal_calendar_20261125', 'unknown-head'},
        {'admin_support_head'},
    )


def test_empty_migration_state_is_not_ready():
    assert not _migration_heads_are_ready(set(), {'admin_support_head'})
