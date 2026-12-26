-- Permanent deletion and identity-independent historical schema.
--
-- Phase 2 supersedes the Phase 1 de-identification approach. When a former
-- student or faculty member is permanently deleted in application code:
--
-- * student account rows, roster rows and reset tokens are removed and any
--   remaining reference is cleared (feedback.student_id becomes NULL),
-- * faculty account rows, selections, subject requests and reset tokens are
--   removed and offerings/reports are re-pointed at a stable, non-identifying
--   former_faculty label.
--
-- This migration only adds the minimal structural support. It is additive and
-- idempotent and never drops or truncates data rows.
BEGIN;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version     VARCHAR(80) PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS former_faculty (
    former_faculty_id SERIAL PRIMARY KEY,
    label             VARCHAR(80) NOT NULL UNIQUE,
    department_id     INTEGER REFERENCES departments(id) ON UPDATE CASCADE ON DELETE SET NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Offerings keep their subject/year/semester context after a faculty member is
-- deleted. faculty_id is cleared and former_faculty_id carries the stable label.
ALTER TABLE course_offerings
    ADD COLUMN IF NOT EXISTS former_faculty_id INTEGER
        REFERENCES former_faculty(former_faculty_id) ON UPDATE CASCADE ON DELETE SET NULL;
ALTER TABLE course_offerings
    ALTER COLUMN faculty_id DROP NOT NULL;
ALTER TABLE course_offerings
    DROP CONSTRAINT IF EXISTS course_offerings_faculty_id_fkey;
ALTER TABLE course_offerings
    ADD CONSTRAINT course_offerings_faculty_id_fkey
    FOREIGN KEY (faculty_id) REFERENCES faculty(faculty_id)
    ON UPDATE CASCADE ON DELETE SET NULL;

-- Feedback survives student deletion without any student identifier.
ALTER TABLE feedback
    ALTER COLUMN student_id DROP NOT NULL;
ALTER TABLE feedback
    DROP CONSTRAINT IF EXISTS feedback_student_id_fkey;
ALTER TABLE feedback
    ADD CONSTRAINT feedback_student_id_fkey
    FOREIGN KEY (student_id) REFERENCES students(student_id)
    ON UPDATE CASCADE ON DELETE SET NULL;

-- Stored performance reports survive faculty deletion under a former label.
ALTER TABLE faculty_performance_reports
    ADD COLUMN IF NOT EXISTS former_faculty_id INTEGER
        REFERENCES former_faculty(former_faculty_id) ON UPDATE CASCADE ON DELETE SET NULL;
ALTER TABLE faculty_performance_reports
    ALTER COLUMN faculty_id DROP NOT NULL;
ALTER TABLE faculty_performance_reports
    DROP CONSTRAINT IF EXISTS faculty_performance_reports_faculty_id_fkey;
ALTER TABLE faculty_performance_reports
    ADD CONSTRAINT faculty_performance_reports_faculty_id_fkey
    FOREIGN KEY (faculty_id) REFERENCES faculty(faculty_id)
    ON UPDATE CASCADE ON DELETE SET NULL;

-- Replace scope uniqueness so it distinguishes active and former faculty.
ALTER TABLE course_offerings
    DROP CONSTRAINT IF EXISTS course_offerings_unique_assignment;
DROP INDEX IF EXISTS uq_course_offerings_section;
CREATE UNIQUE INDEX IF NOT EXISTS uq_course_offerings_section
    ON course_offerings (academic_year, semester_number, subject_code,
        COALESCE('faculty:' || faculty_id::text, 'former:' || former_faculty_id::text, 'legacy'),
        COALESCE(section, ''));

ALTER TABLE faculty_performance_reports
    DROP CONSTRAINT IF EXISTS faculty_performance_reports_unique;
DROP INDEX IF EXISTS uq_faculty_performance_reports_section;
CREATE UNIQUE INDEX IF NOT EXISTS uq_faculty_performance_reports_section
    ON faculty_performance_reports (
        COALESCE('faculty:' || faculty_id::text, 'former:' || former_faculty_id::text, 'legacy'),
        academic_year, semester_number, COALESCE(section, ''));

CREATE INDEX IF NOT EXISTS idx_course_offerings_former_faculty
    ON course_offerings(former_faculty_id);
CREATE INDEX IF NOT EXISTS idx_fpr_former_faculty
    ON faculty_performance_reports(former_faculty_id);

INSERT INTO schema_migrations (version)
VALUES ('010_permanent_deletion')
ON CONFLICT (version) DO NOTHING;

COMMIT;
