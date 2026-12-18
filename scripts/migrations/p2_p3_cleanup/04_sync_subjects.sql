-- Step 6: Synchronize subjects with active ExamCourses for multi-subject scaling.
-- Preserves existing subjects (kege, oge, informatics, qa-inf) and avoids year-specific slugs.
-- Idempotent via ON CONFLICT (slug) DO NOTHING.

BEGIN;

INSERT INTO subjects (slug, name, created_at)
VALUES
    ('ege_math_profile', 'Математика (ЕГЭ профиль)', NOW()),
    ('ege_math_base',    'Математика (ЕГЭ база)',    NOW()),
    ('oge_math',         'Математика (ОГЭ)',         NOW()),
    ('programming',      'Программирование',         NOW())
ON CONFLICT (slug) DO NOTHING;

COMMIT;
