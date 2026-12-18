-- Step 6: Rollback EGE-2027 numbering shift in Profile Math (course_id = 3)
-- Uses single-pass CASE mapping for task_id < 12500 (preserves reclassified manual tasks >= 12529).
-- Step 2 runs BEFORE Step 3 so econ tasks moved from #0 -> #16 are NOT shifted down to #15.
-- Zero DELETE statements.

BEGIN;

-- 1. Isolate 2 experimental demo-2027 tasks (11508 in #6, 11509 in #13)
UPDATE "Tasks"
SET is_active = FALSE, ingest_status = 'demo_2027_exp'
WHERE course_id = 3
  AND task_id IN (11508, 11509);

-- 2. Single-pass remap of shifted EGE-2027 numbers (task_id < 12500, excluding demo 11508/11509)
UPDATE "Tasks"
SET task_number = CASE
    WHEN task_number = 7 THEN 6      -- Простейшие уравнения
    WHEN task_number = 8 THEN 7      -- Вычисления и преобразования
    WHEN task_number = 9 AND content_html ~* '(на рисунке изображ|прямая.*параллельн|касательн)' THEN 8   -- Производная и касательная (график)
    WHEN task_number = 9 THEN 12     -- Наибольшее/наименьшее значение функции (исследование с производной)
    WHEN task_number = 10 THEN 9     -- Прикладные задачи с формулами
    WHEN task_number = 11 THEN 10    -- Текстовые задачи
    WHEN task_number = 12 THEN 11    -- Графики функций
    WHEN task_number = 14 THEN 13    -- Уравнения (часть 2)
    WHEN task_number = 15 THEN 14    -- Стереометрия (часть 2)
    WHEN task_number = 16 THEN 15    -- Неравенства (часть 2)
    WHEN task_number = 17 THEN 16    -- Экономическая / финансовая задача
    WHEN task_number = 18 THEN 17    -- Планиметрия (часть 2)
    WHEN task_number = 19 THEN 18    -- Параметр (часть 2)
    WHEN task_number = 20 THEN 19    -- Теория чисел (часть 2)
    ELSE task_number
END
WHERE course_id = 3
  AND task_id < 12500
  AND task_id NOT IN (11508, 11509)
  AND task_number IN (7, 8, 9, 10, 11, 12, 14, 15, 16, 17, 18, 19, 20);

-- 3. Split old #0 (88 inactive tasks): econ -> #16 (still inactive), rest -> needs_reclass
UPDATE "Tasks"
SET task_number = 16
WHERE course_id = 3
  AND task_number = 0
  AND task_id < 12500
  AND content_html ~* '(кредит|вклад|долг|завод|акци|платеж|платёж|руб|тыс\.|млн|процент|прибыл)';

UPDATE "Tasks"
SET ingest_status = 'needs_reclass', is_active = FALSE
WHERE course_id = 3
  AND task_number = 0
  AND task_id < 12500;

-- 4. Deactivate empty duplicate ExamCourse id = 9 (ege-profile-math-2027)
UPDATE "ExamCourses"
SET is_active = FALSE
WHERE id = 9 AND slug = 'ege-profile-math-2027';

COMMIT;
