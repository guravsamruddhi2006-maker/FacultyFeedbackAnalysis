-- Administrator data lifecycle: graduation/departure confirmation and
-- de-identification timestamps.
--
-- Graduation and departure are explicit administrator decisions. They are never
-- inferred from a semester number or from the fact that a roster exists, and
-- only an administrator action sets the timestamps below.
--
-- De-identification itself is performed by the application in one transaction:
-- personal fields are replaced with neutral placeholders, credentials and reset
-- tokens are destroyed, and the account keeps an opaque identifier so the
-- existing feedback, answers, rosters and analytics stay linked and readable.
-- These columns only record when each step happened; no existing row is
-- changed by this migration.
--
-- Additive and idempotent: it never drops or truncates a table, column or row.
BEGIN;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version     VARCHAR(80) PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

ALTER TABLE students
    ADD COLUMN IF NOT EXISTS graduated_at TIMESTAMPTZ;
ALTER TABLE students
    ADD COLUMN IF NOT EXISTS deidentified_at TIMESTAMPTZ;

ALTER TABLE faculty
    ADD COLUMN IF NOT EXISTS departed_at TIMESTAMPTZ;
ALTER TABLE faculty
    ADD COLUMN IF NOT EXISTS deidentified_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_students_graduated
    ON students(graduated_at) WHERE graduated_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_students_deidentified
    ON students(deidentified_at) WHERE deidentified_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_faculty_departed
    ON faculty(departed_at) WHERE departed_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_faculty_deidentified
    ON faculty(deidentified_at) WHERE deidentified_at IS NOT NULL;

INSERT INTO schema_migrations (version)
VALUES ('009_data_lifecycle')
ON CONFLICT (version) DO NOTHING;

COMMIT;
