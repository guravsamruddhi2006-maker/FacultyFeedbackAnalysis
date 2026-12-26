-- Anonymous historical completion totals for permanently deleted students.
--
-- Phase 2 deletion removes student rows and roster rows while preserving
-- historical feedback. Without an archive, past completion eligible/submitted
-- counts and percentages would change after a student is deleted. This table
-- stores only aggregate counts per faculty member and subject/year/semester/
-- section scope and has no student identifier or foreign key to students.
--
-- Additive, safe and idempotent. It never modifies or deletes existing rows.
BEGIN;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version     VARCHAR(80) PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS completion_history (
    history_id                  BIGSERIAL PRIMARY KEY,
    faculty_id                  INTEGER NOT NULL REFERENCES faculty(faculty_id) ON UPDATE CASCADE ON DELETE CASCADE,
    subject_code                VARCHAR(20) NOT NULL REFERENCES subjects(subject_code) ON UPDATE CASCADE ON DELETE RESTRICT,
    academic_year               VARCHAR(9) NOT NULL REFERENCES academic_years(academic_year) ON UPDATE CASCADE ON DELETE RESTRICT,
    semester_number             INTEGER NOT NULL REFERENCES semesters(semester_number) ON UPDATE CASCADE ON DELETE RESTRICT,
    section                     VARCHAR(1),
    archived_eligible_count     INTEGER NOT NULL DEFAULT 0,
    archived_submitted_count    INTEGER NOT NULL DEFAULT 0,
    created_at                  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at                  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT completion_history_section_check CHECK (section IS NULL OR section IN ('A', 'B')),
    CONSTRAINT completion_history_counts_check
        CHECK (archived_eligible_count >= 0
               AND archived_submitted_count >= 0
               AND archived_submitted_count <= archived_eligible_count)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_completion_history_scope
    ON completion_history (
        faculty_id, subject_code, academic_year, semester_number, COALESCE(section, ''));
CREATE INDEX IF NOT EXISTS idx_completion_history_faculty
    ON completion_history(faculty_id);

INSERT INTO schema_migrations (version)
VALUES ('012_completion_history')
ON CONFLICT (version) DO NOTHING;

COMMIT;
