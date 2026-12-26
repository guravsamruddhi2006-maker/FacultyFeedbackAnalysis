-- Enforce case-insensitive uniqueness of student USNs at the database layer.
--
-- The primary key on students(student_id) is case-sensitive, so rows such as
-- 4UB26CS001 and 4ub26cs001 could previously coexist. Application input is
-- normalised to uppercase, but direct SQL or older clients could bypass that.
-- This migration adds an additive expression unique index on UPPER(student_id).
-- Existing legacy/pseudonymised rows (for example ANONLEGACY001) are preserved;
-- the broad format check is intentionally unchanged so older rows stay valid.
-- Fails loudly if case-variant duplicate groups already exist; it never deletes
-- or rewrites student rows.
BEGIN;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version     VARCHAR(80) PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

DO $$
DECLARE
    duplicate_groups INTEGER;
BEGIN
    SELECT COUNT(*) INTO duplicate_groups
    FROM (
        SELECT UPPER(student_id) AS normalized_usn
        FROM students
        GROUP BY UPPER(student_id)
        HAVING COUNT(*) > 1
    ) duplicates;

    IF duplicate_groups > 0 THEN
        RAISE EXCEPTION
            'Cannot add case-insensitive student USN uniqueness: % duplicate USN groups exist. Resolve them before retrying.',
            duplicate_groups;
    END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS uq_students_usn_upper
    ON students (UPPER(student_id));

INSERT INTO schema_migrations (version)
VALUES ('014_student_usn_upper_unique')
ON CONFLICT (version) DO NOTHING;

COMMIT;
