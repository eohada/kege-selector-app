\set ON_ERROR_STOP on
\if :{?expected_dba}
\else
DO $missing$ BEGIN RAISE EXCEPTION 'Verified Sandbox DBA is required'; END $missing$;
\endif
\if :{?runtime_role}
\else
DO $missing$ BEGIN RAISE EXCEPTION 'Verified Sandbox runtime role is required'; END $missing$;
\endif

BEGIN;
SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '30s';
SET LOCAL search_path = pg_catalog, public;
SELECT set_config('oristera.expected_dba', :'expected_dba', true) AS expected_dba \gset
SELECT set_config('oristera.runtime_role', :'runtime_role', true) AS runtime_role \gset

DO $guard$
BEGIN
    IF current_database() <> 'boostudy_sandbox' OR pg_is_in_recovery()
       OR current_user <> session_user OR current_user <> current_setting('oristera.expected_dba')
       OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = current_user AND rolsuper) THEN
        RAISE EXCEPTION 'Use the verified Sandbox DBA connection';
    END IF;
    IF (SELECT count(*) = 1 AND min(version_num) = 'f7b8c9d0e1f2'
        FROM public.alembic_version) IS NOT TRUE THEN
        RAISE EXCEPTION 'Sandbox migration history differs from the reviewed revision';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_roles r WHERE r.rolname = current_setting('oristera.runtime_role')
          AND r.rolcanlogin AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls)
          AND has_database_privilege(r.oid, 'boostudy_sandbox', 'CONNECT')
          AND NOT has_database_privilege(r.oid, 'boostudy_prod', 'CONNECT')
          AND NOT has_database_privilege(r.oid, 'boostudy_admin', 'CONNECT')
    ) THEN
        RAISE EXCEPTION 'The runtime role is not isolated to Sandbox';
    END IF;
    IF to_regclass('public."TelegramDeliveries"') IS NULL OR EXISTS (
        SELECT 1 FROM (VALUES
            ('Users', 'session_version'), ('Users', 'must_change_password'),
            ('Students', 'last_completed_week'), ('Students', 'streak_weeks'),
            ('Students', 'streak_weeks_frozen'), ('Students', 'study_time_seconds'),
            ('Lessons', 'teacher_id'), ('Lessons', 'subject'), ('Lessons', 'learning_trajectory_id'),
            ('Lessons', 'course_order_index'), ('Lessons', 'lesson_format'), ('Lessons', 'studio_scenario'),
            ('Lessons', 'balance_deducted'), ('Lessons', 'recurring_slot_id'), ('Lessons', 'recurrence_key'),
            ('Lessons', 'is_rescheduled'), ('Lessons', 'slot_origin_date'),
            ('Submissions', 'results_published_at')
        ) expected(table_name, column_name)
        LEFT JOIN pg_attribute a ON a.attrelid = to_regclass(format('public.%I', expected.table_name))
          AND a.attname = expected.column_name AND a.attnum > 0 AND NOT a.attisdropped
        WHERE a.attname IS NOT NULL
    ) THEN
        RAISE EXCEPTION 'The reviewed Sandbox column gap has changed; inspect before applying';
    END IF;
END
$guard$;

ALTER TABLE public."Users"
    ADD COLUMN session_version integer NOT NULL DEFAULT 0,
    ADD COLUMN must_change_password boolean NOT NULL DEFAULT false;
ALTER TABLE public."Students"
    ADD COLUMN last_completed_week varchar(20),
    ADD COLUMN streak_weeks integer NOT NULL DEFAULT 0,
    ADD COLUMN streak_weeks_frozen boolean NOT NULL DEFAULT false,
    ADD COLUMN study_time_seconds integer NOT NULL DEFAULT 0;
ALTER TABLE public."Lessons"
    ADD COLUMN teacher_id integer REFERENCES public."Users"(id) ON DELETE SET NULL,
    ADD COLUMN subject varchar(100),
    ADD COLUMN learning_trajectory_id integer REFERENCES public."Courses"(course_id),
    ADD COLUMN course_order_index integer NOT NULL DEFAULT 0,
    ADD COLUMN lesson_format varchar(60),
    ADD COLUMN studio_scenario text,
    ADD COLUMN balance_deducted boolean NOT NULL DEFAULT false,
    ADD COLUMN recurring_slot_id integer REFERENCES public."RecurringLessonSlots"(slot_id) ON DELETE SET NULL,
    ADD COLUMN recurrence_key varchar(64),
    ADD COLUMN is_rescheduled boolean NOT NULL DEFAULT false,
    ADD COLUMN slot_origin_date date;
ALTER TABLE public."Submissions" ADD COLUMN results_published_at timestamptz;

CREATE INDEX "ix_Lessons_teacher_id" ON public."Lessons" (teacher_id);
CREATE INDEX "ix_Lessons_subject" ON public."Lessons" (subject);
CREATE INDEX "ix_Lessons_learning_trajectory_id" ON public."Lessons" (learning_trajectory_id);
CREATE INDEX "ix_Lessons_course_order_index" ON public."Lessons" (course_order_index);
CREATE INDEX "ix_Lessons_recurring_slot_id" ON public."Lessons" (recurring_slot_id);
CREATE UNIQUE INDEX "ix_Lessons_recurrence_key" ON public."Lessons" (recurrence_key);
CREATE INDEX "ix_Lessons_slot_origin_date" ON public."Lessons" (slot_origin_date);
COMMIT;
