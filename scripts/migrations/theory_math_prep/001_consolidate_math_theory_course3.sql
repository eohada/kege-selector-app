-- Stage 0: Consolidate EGE Profile Math theory into ExamCourses.id = 3 (ege_math_profile)
-- Safe, idempotent migration. No DELETE from "Tasks", no DROP TABLE.
-- Prerequisites: create the 5 backup tables before running:
--   theory_groups_backup_pre_math_theory_20261219
--   theory_blocks_backup_pre_math_theory_20261219
--   student_theory_state_backup_pre_math_theory_20261219
--   student_theory_access_backup_pre_math_theory_20261219
--   student_course_enrollments_backup_pre_math_theory_20261219

BEGIN;

-- 0. Sanity checks
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM "ExamCourses" WHERE id = 3 AND slug = 'ege_math_profile' AND is_active = TRUE) THEN
        RAISE EXCEPTION 'Target course ExamCourses.id=3 (ege_math_profile, active) not found';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM "ExamCourses" WHERE id = 9 AND slug = 'ege-profile-math-2027') THEN
        RAISE EXCEPTION 'Source course ExamCourses.id=9 (ege-profile-math-2027) not found';
    END IF;
END $$;

-- 1. Move empty placeholder group id=6 ("Общая группа") in course_id=3 to position=99 if it has no blocks
UPDATE "TheoryGroups"
SET position = 99, updated_at = NOW()
WHERE id = 6
  AND course_id = 3
  AND position <> 99
  AND NOT EXISTS (SELECT 1 FROM "TheoryBlocks" WHERE group_id = 6);

-- 2. Move group id=18 ("Математический фундамент") from course_id=9 to course_id=3 (position=1)
UPDATE "TheoryGroups"
SET course_id = 3,
    position = 1,
    updated_at = NOW()
WHERE id = 18
  AND course_id = 9;

-- 3. Move 12 foundation TheoryBlocks (id 90..101) from course_id=9 to course_id=3
--    Shift task_number from 1..12 -> 101..112 to free 1..19 for EGE exam tasks.
--    Keep group_id=18, position=1..12, <!--status:published-->, and SVG paths intact.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM "TheoryBlocks"
        WHERE course_id = 3 AND task_number BETWEEN 101 AND 112
          AND id NOT BETWEEN 90 AND 101
    ) THEN
        RAISE EXCEPTION 'Collision detected: unrelated TheoryBlocks already occupy task_number 101..112 in course_id=3';
    END IF;
END $$;

UPDATE "TheoryBlocks"
SET course_id = 3,
    task_number = task_number + 100,
    updated_at = NOW()
WHERE id BETWEEN 90 AND 101
  AND course_id = 9
  AND task_number BETWEEN 1 AND 12;

-- 4. Migrate StudentCourseEnrollments from course_id=9 to course_id=3 (no duplicates)
INSERT INTO "StudentCourseEnrollments" (student_id, course_id, is_active, enrolled_at)
SELECT student_id, 3, is_active, enrolled_at
FROM "StudentCourseEnrollments"
WHERE course_id = 9
ON CONFLICT (student_id, course_id) DO NOTHING;

DELETE FROM "StudentCourseEnrollments"
WHERE course_id = 9
  AND EXISTS (
      SELECT 1 FROM "StudentCourseEnrollments" existing
      WHERE existing.student_id = "StudentCourseEnrollments".student_id
        AND existing.course_id = 3
  );

-- 5. Migrate StudentTheoryState from course_id=9 to course_id=3 and task_number + 100
UPDATE "StudentTheoryState"
SET course_id = 3,
    task_number = task_number + 100,
    updated_at = NOW()
WHERE course_id = 9
  AND task_number BETWEEN 1 AND 12
  AND NOT EXISTS (
      SELECT 1 FROM "StudentTheoryState" existing
      WHERE existing.student_id = "StudentTheoryState".student_id
        AND existing.course_id = 3
        AND existing.task_number = "StudentTheoryState".task_number + 100
  );

-- Ensure legacy course id=9 remains inactive archive
UPDATE "ExamCourses"
SET is_active = FALSE
WHERE id = 9 AND is_active = TRUE;

-- 6. Create/ensure the 8 canonical TheoryGroups in course_id=3
INSERT INTO "TheoryGroups" (course_id, name, description, position, created_at, updated_at)
SELECT 3, v.name, v.description, v.position, NOW(), NOW()
FROM (VALUES
    (2, 'Тригонометрия с нуля и уравнения', 'Базовые тригонометрические понятия, тригонометрическая окружность, вычисления и уравнения (модули 201, 6, 7, 13).'),
    (3, 'Текстовые и прикладные задачи', 'Прикладные формульные задачи и текстовые сюжетные задачи (модули 9, 10).'),
    (4, 'Теория вероятностей', 'Классическая и сложная вероятность, теоремы сложения и умножения (модули 4, 5).'),
    (5, 'Функции, графики и производная', 'Исследование функций, графики, геометрический и физический смысл производной, экстремумы (модули 202, 8, 11, 12).'),
    (6, 'Геометрия первой части и векторы', 'Базовые факты планиметрии и стереометрии, векторы и координаты (модули 203, 1, 2, 3).'),
    (7, 'Вторая часть: неравенства, экономика и геометрия', 'Показательные/логарифмические/рациональные неравенства, финансовая математика, развёрнутая стереометрия и планиметрия (модули 15, 16, 14, 17).'),
    (8, 'Задачи высокого уровня: параметры и теория чисел', 'Инструменты исследования параметров, олимпиадная арифметика и теория чисел (модули 204, 18, 19).')
) AS v(position, name, description)
ON CONFLICT (course_id, name) DO UPDATE
SET position = EXCLUDED.position,
    description = EXCLUDED.description,
    updated_at = NOW();

-- 7. Fix StudentTheoryAccess unique constraint to match ORM model:
--    UNIQUE (student_id, course_id, task_number)
UPDATE "StudentTheoryAccess"
SET course_id = 1
WHERE course_id IS NULL;

DO $$
DECLARE
    current_def text;
BEGIN
    SELECT pg_get_constraintdef(oid)
      INTO current_def
      FROM pg_constraint
     WHERE conrelid = '"StudentTheoryAccess"'::regclass
       AND conname = 'uq_student_theory_access';

    IF current_def IS DISTINCT FROM 'UNIQUE (student_id, course_id, task_number)' THEN
        IF EXISTS (
            SELECT 1 FROM "StudentTheoryAccess"
            GROUP BY student_id, course_id, task_number
            HAVING count(*) > 1
        ) THEN
            RAISE EXCEPTION 'Cannot replace uq_student_theory_access: duplicates found on (student_id, course_id, task_number)';
        END IF;
        ALTER TABLE "StudentTheoryAccess" DROP CONSTRAINT IF EXISTS uq_student_theory_access;
        ALTER TABLE "StudentTheoryAccess"
            ADD CONSTRAINT uq_student_theory_access UNIQUE (student_id, course_id, task_number);
    END IF;
END $$;

COMMIT;
