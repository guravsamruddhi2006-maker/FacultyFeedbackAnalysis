-- Section A/B support.
--
-- A section belongs to each faculty/subject/academic-year/semester assignment
-- (and to the matching student roster), never to a faculty account. Existing
-- rows stay NULL until an administrator verifies and assigns the correct
-- section; NULL is never treated as section A.
--
-- This migration is additive and idempotent. It never drops or truncates a
-- table or row. It replaces the old scope unique constraints with section-aware
-- versions so the same faculty member can teach the same subject to A and B,
-- and so rosters and reports are section-specific.
BEGIN;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version     VARCHAR(80) PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

ALTER TABLE students
    ADD COLUMN IF NOT EXISTS section VARCHAR(1);

ALTER TABLE course_offerings
    ADD COLUMN IF NOT EXISTS section VARCHAR(1);

ALTER TABLE faculty_subject_selections
    ADD COLUMN IF NOT EXISTS section VARCHAR(1);

ALTER TABLE student_enrollments
    ADD COLUMN IF NOT EXISTS section VARCHAR(1);

ALTER TABLE faculty_performance_reports
    ADD COLUMN IF NOT EXISTS section VARCHAR(1);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'students_section_check'
    ) THEN
        ALTER TABLE students
            ADD CONSTRAINT students_section_check
            CHECK (section IS NULL OR section IN ('A', 'B'));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'course_offerings_section_check'
    ) THEN
        ALTER TABLE course_offerings
            ADD CONSTRAINT course_offerings_section_check
            CHECK (section IS NULL OR section IN ('A', 'B'));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'faculty_subject_selections_section_check'
    ) THEN
        ALTER TABLE faculty_subject_selections
            ADD CONSTRAINT faculty_subject_selections_section_check
            CHECK (section IS NULL OR section IN ('A', 'B'));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'student_enrollments_section_check'
    ) THEN
        ALTER TABLE student_enrollments
            ADD CONSTRAINT student_enrollments_section_check
            CHECK (section IS NULL OR section IN ('A', 'B'));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'faculty_performance_reports_section_check'
    ) THEN
        ALTER TABLE faculty_performance_reports
            ADD CONSTRAINT faculty_performance_reports_section_check
            CHECK (section IS NULL OR section IN ('A', 'B'));
    END IF;
END $$;

-- Widen each uniqueness key with the section. NULL means "legacy, not verified
-- yet"; COALESCE(section, '') keeps the key unique for those rows too, so a
-- repeated insert cannot create a duplicate while an administrator backfills.
ALTER TABLE course_offerings
    DROP CONSTRAINT IF EXISTS course_offerings_unique_assignment;
ALTER TABLE faculty_subject_selections
    DROP CONSTRAINT IF EXISTS faculty_subject_selections_unique;
ALTER TABLE student_enrollments
    DROP CONSTRAINT IF EXISTS student_enrollments_unique;
ALTER TABLE faculty_performance_reports
    DROP CONSTRAINT IF EXISTS faculty_performance_reports_unique;

CREATE UNIQUE INDEX IF NOT EXISTS uq_course_offerings_section
    ON course_offerings (academic_year, semester_number, subject_code, faculty_id, COALESCE(section, ''));
CREATE UNIQUE INDEX IF NOT EXISTS uq_faculty_selections_section
    ON faculty_subject_selections (faculty_id, subject_code, academic_year, semester_number, COALESCE(section, ''));
CREATE UNIQUE INDEX IF NOT EXISTS uq_student_enrollments_section
    ON student_enrollments (student_id, subject_code, academic_year, semester_number, COALESCE(section, ''));
CREATE UNIQUE INDEX IF NOT EXISTS uq_faculty_performance_reports_section
    ON faculty_performance_reports (faculty_id, academic_year, semester_number, COALESCE(section, ''));

CREATE INDEX IF NOT EXISTS idx_faculty_selections_section
    ON faculty_subject_selections(section);
CREATE INDEX IF NOT EXISTS idx_course_offerings_section
    ON course_offerings(section);
CREATE INDEX IF NOT EXISTS idx_student_enrollments_section
    ON student_enrollments(section);
CREATE INDEX IF NOT EXISTS idx_student_enrollments_scope_section
    ON student_enrollments(subject_code, academic_year, semester_number, section);

INSERT INTO schema_migrations (version)
VALUES ('008_sections')
ON CONFLICT (version) DO NOTHING;

COMMIT;
