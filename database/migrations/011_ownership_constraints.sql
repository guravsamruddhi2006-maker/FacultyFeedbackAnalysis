-- Exactly-one-owner constraints for historical offerings and reports.
--
-- Offerings and stored performance reports must always be owned either by a
-- live faculty account (faculty_id) or by a non-identifying historical label
-- (former_faculty_id) -- never both and never neither. Together with the
-- existing ON DELETE SET NULL foreign keys, this also prevents a direct SQL
-- `DELETE FROM faculty` from silently stranding offerings or reports (or
-- leaving an unsanitized snapshot attached to an ownerless report): the
-- referential update would violate the check and roll back the delete.
--
-- Additive, safe and idempotent: it adds constraints only and never modifies or
-- deletes existing rows. If a legacy database already has ownerless or
-- double-owned rows, the migration fails loudly instead of silently accepting
-- invalid data; an operator must resolve those rows explicitly first.
BEGIN;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version     VARCHAR(80) PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

DO $$
DECLARE
    bad_offerings INTEGER;
    bad_reports   INTEGER;
BEGIN
    SELECT COUNT(*) INTO bad_offerings
    FROM course_offerings
    WHERE (faculty_id IS NULL) = (former_faculty_id IS NULL);

    SELECT COUNT(*) INTO bad_reports
    FROM faculty_performance_reports
    WHERE (faculty_id IS NULL) = (former_faculty_id IS NULL);

    IF bad_offerings > 0 OR bad_reports > 0 THEN
        RAISE EXCEPTION
            'Cannot add exactly-one-owner constraints: % course_offerings and % faculty_performance_reports rows have an invalid owner. Resolve these rows before retrying.',
            bad_offerings, bad_reports;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'course_offerings_one_owner_check'
          AND conrelid = 'course_offerings'::regclass
    ) THEN
        ALTER TABLE course_offerings
            ADD CONSTRAINT course_offerings_one_owner_check
            CHECK ((faculty_id IS NOT NULL) <> (former_faculty_id IS NOT NULL));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'faculty_performance_reports_one_owner_check'
          AND conrelid = 'faculty_performance_reports'::regclass
    ) THEN
        ALTER TABLE faculty_performance_reports
            ADD CONSTRAINT faculty_performance_reports_one_owner_check
            CHECK ((faculty_id IS NOT NULL) <> (former_faculty_id IS NOT NULL));
    END IF;
END $$;

INSERT INTO schema_migrations (version)
VALUES ('011_ownership_constraints')
ON CONFLICT (version) DO NOTHING;

COMMIT;
