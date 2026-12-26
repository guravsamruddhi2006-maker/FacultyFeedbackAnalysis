-- Preserve historical completion aggregates when a faculty member is
-- permanently deleted.
--
-- Migration 012 made completion_history cascade with faculty deletion, so
-- deleting a former faculty member also destroyed the anonymous completion
-- totals archived for that faculty member's offerings. Historical completion
-- percentages therefore reverted or disappeared once the faculty account was
-- cleaned up.
--
-- This migration follows the same exactly-one-owner pattern used for
-- course_offerings and faculty_performance_reports: completion_history rows
-- belong either to a live faculty account (faculty_id) or to a stable,
-- non-identifying former-faculty label (former_faculty_id), never both and
-- never neither. Permanent faculty deletion re-points rows to the allocated
-- former label before the faculty row is removed. The faculty_id foreign key
-- becomes ON DELETE SET NULL so a direct SQL `DELETE FROM faculty` fails the
-- owner check and rolls back instead of silently discarding history.
--
-- No student identifier is added: the table still stores only aggregate
-- eligible/submitted counts scoped by subject, academic year, semester and
-- section.
--
-- Additive, safe and idempotent: it adds a column/index/constraint, relaxes
-- NOT NULL, and replaces the faculty foreign key definition. It never deletes
-- or rewrites completion counts. Existing rows all have a live faculty owner,
-- so they satisfy the new check; if an invalid row is present the migration
-- fails loudly rather than repairing data silently.
BEGIN;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version     VARCHAR(80) PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

ALTER TABLE completion_history
    ADD COLUMN IF NOT EXISTS former_faculty_id INTEGER
    REFERENCES former_faculty(former_faculty_id)
    ON UPDATE CASCADE ON DELETE CASCADE;

ALTER TABLE completion_history
    ALTER COLUMN faculty_id DROP NOT NULL;

-- Replace the cascading faculty FK with ON DELETE SET NULL so the
-- exactly-one-owner check turns a direct SQL faculty delete into a visible
-- failure instead of a silent cascade.  The retirement path re-points rows to
-- former_faculty_id first.
DO $$
DECLARE
    fk_name TEXT;
BEGIN
    SELECT conname INTO fk_name
    FROM pg_constraint
    WHERE conrelid = 'completion_history'::regclass
      AND contype = 'f'
      AND conkey = ARRAY[
          (SELECT attnum
           FROM pg_attribute
           WHERE attrelid = 'completion_history'::regclass
             AND attname = 'faculty_id')
      ];

    IF fk_name IS NOT NULL THEN
        EXECUTE format(
            'ALTER TABLE completion_history DROP CONSTRAINT %I', fk_name
        );
    END IF;

    ALTER TABLE completion_history
        ADD CONSTRAINT completion_history_faculty_id_fkey
        FOREIGN KEY (faculty_id) REFERENCES faculty(faculty_id)
        ON UPDATE CASCADE ON DELETE SET NULL;
END $$;

-- Former-faculty scopes need their own partial unique index because a plain
-- UNIQUE index treats NULL faculty_id values as distinct.
CREATE UNIQUE INDEX IF NOT EXISTS uq_completion_history_former_scope
    ON completion_history (
        former_faculty_id, subject_code, academic_year, semester_number,
        COALESCE(section, ''))
    WHERE former_faculty_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_completion_history_former_faculty
    ON completion_history(former_faculty_id);

DO $$
DECLARE
    bad_rows INTEGER;
BEGIN
    SELECT COUNT(*) INTO bad_rows
    FROM completion_history
    WHERE (faculty_id IS NULL) = (former_faculty_id IS NULL);

    IF bad_rows > 0 THEN
        RAISE EXCEPTION
            'Cannot add completion_history one-owner constraint: % rows have an invalid owner. Resolve these rows before retrying.',
            bad_rows;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'completion_history_one_owner_check'
          AND conrelid = 'completion_history'::regclass
    ) THEN
        ALTER TABLE completion_history
            ADD CONSTRAINT completion_history_one_owner_check
            CHECK ((faculty_id IS NOT NULL) <> (former_faculty_id IS NOT NULL));
    END IF;
END $$;

INSERT INTO schema_migrations (version)
VALUES ('013_completion_history_former_faculty')
ON CONFLICT (version) DO NOTHING;

COMMIT;
