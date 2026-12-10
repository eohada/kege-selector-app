"""Background persistence for the lesson whiteboard snapshot."""

from celery_app import celery


@celery.task(
    bind=True,
    max_retries=5,
    default_retry_delay=5,
    name="app.tasks.whiteboard_persistence.persist_cached_board_snapshot_task",
)
def persist_cached_board_snapshot_task(self, lesson_id: int, target_revision: int) -> bool:
    from app.lessons.lesson_socket import _get_db_board_revision, _persist_cached_board_strokes

    _persist_cached_board_strokes(
        int(lesson_id),
        minimum_revision=int(target_revision),
    )
    persisted_revision = _get_db_board_revision(int(lesson_id))
    if persisted_revision < int(target_revision):
        raise self.retry(
            exc=RuntimeError(
                f"Whiteboard revision {target_revision} was not persisted; current={persisted_revision}"
            )
        )
    return True
