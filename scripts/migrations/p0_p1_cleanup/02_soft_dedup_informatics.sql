-- Step 4: Safe soft deduplication in course_id = 1 (active tasks only)
-- Preserves unique 19-21 triplets (shared site_task_id / question text)
-- and tasks with distinct attached_files (e.g. #18, #22).
-- Zero DELETE statements. Logs canonical mapping to tasks_dedup_log_p0p1_20261219.

BEGIN;

CREATE TABLE IF NOT EXISTS tasks_dedup_log_p0p1_20261219 (
    duplicate_task_id integer PRIMARY KEY,
    canonical_task_id integer NOT NULL,
    dedup_key text NOT NULL,
    key_value text NOT NULL,
    logged_at timestamp without time zone NOT NULL DEFAULT NOW()
);

-- 0. Deactivate empty placeholders "(заполните текст задания)"
UPDATE "Tasks"
SET is_active = FALSE, ingest_status = 'needs_reclass'
WHERE course_id = 1
  AND is_active IS TRUE
  AND content_html ILIKE '%заполните текст задания%';

-- Helper reference counts across 8 core tables
CREATE TEMP TABLE _task_refs ON COMMIT DROP AS
SELECT task_id, sum(cnt)::bigint AS ref_count
FROM (
    SELECT task_id, count(*) AS cnt FROM "AssignmentTasks" WHERE task_id IS NOT NULL GROUP BY task_id
    UNION ALL SELECT task_id, count(*) FROM "LessonTasks" WHERE task_id IS NOT NULL GROUP BY task_id
    UNION ALL SELECT task_id, count(*) FROM "StudentTaskSeen" WHERE task_id IS NOT NULL GROUP BY task_id
    UNION ALL SELECT task_id, count(*) FROM "TaskSolutions" WHERE task_id IS NOT NULL GROUP BY task_id
    UNION ALL SELECT task_id, count(*) FROM "TemplateTasks" WHERE task_id IS NOT NULL GROUP BY task_id
    UNION ALL SELECT task_fk AS task_id, count(*) FROM "UsageHistory" WHERE task_fk IS NOT NULL GROUP BY task_fk
    UNION ALL SELECT task_id, count(*) FROM "TaskCodeTestSuites" WHERE task_id IS NOT NULL GROUP BY task_id
    UNION ALL SELECT task_id, count(*) FROM "TaskReviews" WHERE task_id IS NOT NULL GROUP BY task_id
) u
GROUP BY task_id;

-- Pass 1: (task_number, site_task_id)
WITH ranked AS (
    SELECT
        t.task_id,
        t.task_number::text || ':' || t.site_task_id AS key_val,
        first_value(t.task_id) OVER (
            PARTITION BY t.task_number, t.site_task_id
            ORDER BY
                COALESCE(r.ref_count, 0) DESC,
                (CASE WHEN t.answer IS NOT NULL AND btrim(t.answer) <> '' THEN 1 ELSE 0 END) DESC,
                (CASE WHEN t.ingest_status = 'ready' THEN 1 ELSE 0 END) DESC,
                t.task_id ASC
        ) AS canonical_id,
        row_number() OVER (
            PARTITION BY t.task_number, t.site_task_id
            ORDER BY
                COALESCE(r.ref_count, 0) DESC,
                (CASE WHEN t.answer IS NOT NULL AND btrim(t.answer) <> '' THEN 1 ELSE 0 END) DESC,
                (CASE WHEN t.ingest_status = 'ready' THEN 1 ELSE 0 END) DESC,
                t.task_id ASC
        ) AS rn
    FROM "Tasks" t
    LEFT JOIN _task_refs r ON r.task_id = t.task_id
    WHERE t.course_id = 1
      AND t.is_active IS TRUE
      AND t.site_task_id IS NOT NULL
      AND btrim(t.site_task_id) <> ''
),
dups AS (SELECT task_id, canonical_id, key_val FROM ranked WHERE rn > 1),
logged AS (
    INSERT INTO tasks_dedup_log_p0p1_20261219 (duplicate_task_id, canonical_task_id, dedup_key, key_value)
    SELECT task_id, canonical_id, 'task_number+site_task_id', key_val
    FROM dups
    ON CONFLICT (duplicate_task_id) DO NOTHING
    RETURNING duplicate_task_id
)
UPDATE "Tasks" t
SET is_active = FALSE, ingest_status = 'duplicate'
FROM logged l
WHERE t.task_id = l.duplicate_task_id;

-- Pass 2: (task_number, content_fingerprint, task_group_id, attached_files, site_task_id)
WITH ranked AS (
    SELECT
        t.task_id,
        t.task_number::text || ':' || t.content_fingerprint AS key_val,
        first_value(t.task_id) OVER (
            PARTITION BY t.task_number, t.content_fingerprint, COALESCE(t.task_group_id, ''), COALESCE(t.attached_files, ''), COALESCE(t.site_task_id, '')
            ORDER BY
                COALESCE(r.ref_count, 0) DESC,
                (CASE WHEN t.answer IS NOT NULL AND btrim(t.answer) <> '' THEN 1 ELSE 0 END) DESC,
                (CASE WHEN t.ingest_status = 'ready' THEN 1 ELSE 0 END) DESC,
                t.task_id ASC
        ) AS canonical_id,
        row_number() OVER (
            PARTITION BY t.task_number, t.content_fingerprint, COALESCE(t.task_group_id, ''), COALESCE(t.attached_files, ''), COALESCE(t.site_task_id, '')
            ORDER BY
                COALESCE(r.ref_count, 0) DESC,
                (CASE WHEN t.answer IS NOT NULL AND btrim(t.answer) <> '' THEN 1 ELSE 0 END) DESC,
                (CASE WHEN t.ingest_status = 'ready' THEN 1 ELSE 0 END) DESC,
                t.task_id ASC
        ) AS rn
    FROM "Tasks" t
    LEFT JOIN _task_refs r ON r.task_id = t.task_id
    WHERE t.course_id = 1
      AND t.is_active IS TRUE
      AND t.content_fingerprint IS NOT NULL
      AND btrim(t.content_fingerprint) <> ''
),
dups AS (SELECT task_id, canonical_id, key_val FROM ranked WHERE rn > 1),
logged AS (
    INSERT INTO tasks_dedup_log_p0p1_20261219 (duplicate_task_id, canonical_task_id, dedup_key, key_value)
    SELECT task_id, canonical_id, 'content_fingerprint_safe', key_val
    FROM dups
    ON CONFLICT (duplicate_task_id) DO NOTHING
    RETURNING duplicate_task_id
)
UPDATE "Tasks" t
SET is_active = FALSE, ingest_status = 'duplicate'
FROM logged l
WHERE t.task_id = l.duplicate_task_id;

-- Pass 3: (task_number, md5(btrim(content_html)), task_group_id, attached_files, site_task_id)
WITH ranked AS (
    SELECT
        t.task_id,
        t.task_number::text || ':' || md5(btrim(t.content_html)) AS key_val,
        first_value(t.task_id) OVER (
            PARTITION BY t.task_number, md5(btrim(t.content_html)), COALESCE(t.task_group_id, ''), COALESCE(t.attached_files, ''), COALESCE(t.site_task_id, '')
            ORDER BY
                COALESCE(r.ref_count, 0) DESC,
                (CASE WHEN t.answer IS NOT NULL AND btrim(t.answer) <> '' THEN 1 ELSE 0 END) DESC,
                (CASE WHEN t.ingest_status = 'ready' THEN 1 ELSE 0 END) DESC,
                t.task_id ASC
        ) AS canonical_id,
        row_number() OVER (
            PARTITION BY t.task_number, md5(btrim(t.content_html)), COALESCE(t.task_group_id, ''), COALESCE(t.attached_files, ''), COALESCE(t.site_task_id, '')
            ORDER BY
                COALESCE(r.ref_count, 0) DESC,
                (CASE WHEN t.answer IS NOT NULL AND btrim(t.answer) <> '' THEN 1 ELSE 0 END) DESC,
                (CASE WHEN t.ingest_status = 'ready' THEN 1 ELSE 0 END) DESC,
                t.task_id ASC
        ) AS rn
    FROM "Tasks" t
    LEFT JOIN _task_refs r ON r.task_id = t.task_id
    WHERE t.course_id = 1
      AND t.is_active IS TRUE
),
dups AS (SELECT task_id, canonical_id, key_val FROM ranked WHERE rn > 1),
logged AS (
    INSERT INTO tasks_dedup_log_p0p1_20261219 (duplicate_task_id, canonical_task_id, dedup_key, key_value)
    SELECT task_id, canonical_id, 'md5_content_html_safe', key_val
    FROM dups
    ON CONFLICT (duplicate_task_id) DO NOTHING
    RETURNING duplicate_task_id
)
UPDATE "Tasks" t
SET is_active = FALSE, ingest_status = 'duplicate'
FROM logged l
WHERE t.task_id = l.duplicate_task_id;

COMMIT;
