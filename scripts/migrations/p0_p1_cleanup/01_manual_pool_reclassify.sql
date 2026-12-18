-- Step 3: Reclassify misassigned manual pool (task_id 12510..12594) from course_id = 1 (EGE Informatics)
-- Keeps valid Informatics variant 12653..12679 in course_id = 1.
-- Zero DELETE statements.

BEGIN;

-- 1. Pure Python / Programming exercises -> course_id = 6 (Программирование)
UPDATE "Tasks"
SET course_id = 6
WHERE course_id = 1
  AND task_id BETWEEN 12510 AND 12528;

UPDATE "Tasks"
SET course_id = 6
WHERE course_id = 1
  AND task_id BETWEEN 12539 AND 12543;

-- 2. Math: Geometry (planimetry) -> course_id = 3, task_number = 1
UPDATE "Tasks"
SET course_id = 3, task_number = 1
WHERE course_id = 1
  AND task_id BETWEEN 12529 AND 12534;

-- 3. Math: Stereometry (prism) -> course_id = 3, task_number = 3
UPDATE "Tasks"
SET course_id = 3, task_number = 3
WHERE course_id = 1
  AND task_id = 12535;

-- 4. Math: Vectors -> course_id = 3, task_number = 2
UPDATE "Tasks"
SET course_id = 3, task_number = 2
WHERE course_id = 1
  AND (task_id = 12536 OR task_id BETWEEN 12544 AND 12553);

-- 5. Math: Simple probability -> course_id = 3, task_number = 4
UPDATE "Tasks"
SET course_id = 3, task_number = 4
WHERE course_id = 1
  AND task_id = 12554;

-- 6. Math: Compound probability -> course_id = 3, task_number = 5
UPDATE "Tasks"
SET course_id = 3, task_number = 5
WHERE course_id = 1
  AND (task_id = 12537 OR task_id BETWEEN 12555 AND 12558);

-- 7. Math: Expected value (non-standard for current EGE) -> course_id = 3, inactive
UPDATE "Tasks"
SET course_id = 3, is_active = FALSE, ingest_status = 'needs_reclass'
WHERE course_id = 1
  AND task_id = 12538;

-- 8. Math: Basic equations -> course_id = 3, task_number = 6
UPDATE "Tasks"
SET course_id = 3, task_number = 6
WHERE course_id = 1
  AND task_id BETWEEN 12559 AND 12564;

-- 9. Math: Trig drill / construction exercises (not exact EGE task format) -> course_id = 3, inactive
UPDATE "Tasks"
SET course_id = 3, is_active = FALSE, ingest_status = 'needs_reclass'
WHERE course_id = 1
  AND (
    task_id BETWEEN 12565 AND 12577
    OR task_id BETWEEN 12583 AND 12584
  );

-- 10. Math: Trig expression evaluation -> course_id = 3, task_number = 7
UPDATE "Tasks"
SET course_id = 3, task_number = 7
WHERE course_id = 1
  AND (
    task_id BETWEEN 12578 AND 12582
    OR task_id BETWEEN 12585 AND 12587
  );

-- 11. Math: Trig equations (part 2) -> course_id = 3, task_number = 13
UPDATE "Tasks"
SET course_id = 3, task_number = 13
WHERE course_id = 1
  AND task_id BETWEEN 12588 AND 12594;

COMMIT;
