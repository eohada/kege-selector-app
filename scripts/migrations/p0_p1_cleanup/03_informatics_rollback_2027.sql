-- Step 5: Rollback EGE-2027 numbering shift in Informatics (course_id = 1)
-- ORDER MATTERS: #13 -> #23 FIRST, then #10 -> #13, then restore retired_2027 in #10, then #0 -> source_task_number.
-- Zero DELETE statements.

BEGIN;

-- 1. Move Executor tasks (old #23) from task_number = 13 to task_number = 23.
-- Keep task_id = 12665 (valid manual IP-address task) in #13.
UPDATE "Tasks"
SET task_number = 23
WHERE course_id = 1
  AND task_number = 13
  AND task_id <> 12665;

-- 2. Move IP-address tasks (actual #13) from task_number = 10 to task_number = 13.
-- Exclude retired_2027 (classic #10 word search) and task_id = 12662 (valid manual #10).
UPDATE "Tasks"
SET task_number = 13
WHERE course_id = 1
  AND task_number = 10
  AND ingest_status <> 'retired_2027'
  AND task_id <> 12662;

-- 3. Restore classic #10 word search tasks from retired_2027 -> active / ready.
-- Safety: do not touch tasks already marked duplicate in tasks_dedup_log_p0p1_20261219.
UPDATE "Tasks" t
SET is_active = TRUE, ingest_status = 'ready'
WHERE t.course_id = 1
  AND t.task_number = 10
  AND t.ingest_status = 'retired_2027'
  AND NOT EXISTS (
      SELECT 1 FROM tasks_dedup_log_p0p1_20261219 d WHERE d.duplicate_task_id = t.task_id
  );

-- 4. Map OpenFIPI task_number = 0 -> source_task_number (keep is_active / ingest_status intact).
UPDATE "Tasks"
SET task_number = source_task_number
WHERE course_id = 1
  AND task_number = 0
  AND source_task_number BETWEEN 1 AND 27;

COMMIT;
