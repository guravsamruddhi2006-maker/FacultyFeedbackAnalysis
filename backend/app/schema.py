"""Idempotent runtime schema upgrade and data correction.

Production database credentials are managed by the hosting platform, so the
additive migrations in ``database/migrations`` are also applied here on the
first database-backed request of each process.

Guarantees:

* only creates missing tables, columns and indexes,
* never drops or truncates a table, column or row,
* never assigns subjects to faculty automatically,
* deactivates the rows that the earlier migration backfilled from existing
  course offerings, while keeping those offerings and their feedback intact,
* adds the reversible student archive flag without changing existing accounts,
* records applied corrections in ``schema_migrations`` so each correction runs
  at most once,
* takes a transaction-scoped advisory lock so concurrent cold starts cannot
  race each other.
"""

from __future__ import annotations

import logging

import psycopg

from app.db import connect


logger = logging.getLogger("facultyinsight.schema")

_schema_ready = False

_REQUIRED_TABLES = ("faculty_subject_selections", "subject_requests")

_BACKFILL_CORRECTION = "003_deactivate_backfilled_selections"

_STUDENT_ACTIVE_SUPPORT = "004_student_archive_support"

_ENROLLMENT_SUPPORT = "004_student_enrollment_roster"

_PASSWORD_RECOVERY_SUPPORT = "005_password_recovery"

_AUDIT_CLEANUP_SUPPORT = "006_audit_cleanup"

_PERFORMANCE_REPORTS_SUPPORT = "007_faculty_performance_reports"

_SECTIONS_SUPPORT = "008_sections"

_DATA_LIFECYCLE_SUPPORT = "009_data_lifecycle"

_PERMANENT_DELETION_SUPPORT = "010_permanent_deletion"

_OWNERSHIP_CONSTRAINTS_SUPPORT = "011_ownership_constraints"

_COMPLETION_HISTORY_SUPPORT = "012_completion_history"

_COMPLETION_HISTORY_FORMER_SUPPORT = "013_completion_history_former_faculty"

_STUDENT_USN_UNIQUE_SUPPORT = "014_student_usn_upper_unique"

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS faculty_subject_selections (
    selection_id    SERIAL PRIMARY KEY,
    faculty_id      INTEGER NOT NULL REFERENCES faculty(faculty_id) ON UPDATE CASCADE ON DELETE CASCADE,
    subject_code    VARCHAR(20) NOT NULL REFERENCES subjects(subject_code) ON UPDATE CASCADE ON DELETE RESTRICT,
    academic_year   VARCHAR(9) NOT NULL REFERENCES academic_years(academic_year) ON UPDATE CASCADE ON DELETE RESTRICT,
    semester_number INTEGER NOT NULL REFERENCES semesters(semester_number) ON UPDATE CASCADE ON DELETE RESTRICT,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    origin          VARCHAR(20) NOT NULL DEFAULT 'faculty',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMPTZ,
    CONSTRAINT faculty_subject_selections_unique UNIQUE (faculty_id, subject_code, academic_year, semester_number)
);

CREATE TABLE IF NOT EXISTS subject_requests (
    request_id      SERIAL PRIMARY KEY,
    faculty_id      INTEGER NOT NULL REFERENCES faculty(faculty_id) ON UPDATE CASCADE ON DELETE CASCADE,
    subject_code    VARCHAR(20) NOT NULL,
    subject_name    VARCHAR(180) NOT NULL,
    semester_number INTEGER NOT NULL REFERENCES semesters(semester_number) ON UPDATE CASCADE ON DELETE RESTRICT,
    status          VARCHAR(20) NOT NULL DEFAULT 'pending',
    admin_note      VARCHAR(500),
    reviewed_by     INTEGER REFERENCES admins(admin_id) ON UPDATE CASCADE ON DELETE SET NULL,
    reviewed_at     TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT subject_requests_status_check CHECK (status IN ('pending', 'approved', 'rejected')),
    CONSTRAINT subject_requests_code_format_check CHECK (length(trim(subject_code)) >= 2),
    CONSTRAINT subject_requests_name_check CHECK (length(trim(subject_name)) >= 3)
);

CREATE TABLE IF NOT EXISTS schema_migrations (
    version     VARCHAR(80) PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_faculty_selections_faculty
    ON faculty_subject_selections(faculty_id, is_active);
CREATE INDEX IF NOT EXISTS idx_faculty_selections_scope
    ON faculty_subject_selections(academic_year, semester_number, subject_code, is_active);
CREATE UNIQUE INDEX IF NOT EXISTS idx_subject_requests_pending_code
    ON subject_requests(subject_code) WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS idx_subject_requests_faculty
    ON subject_requests(faculty_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_subject_requests_status
    ON subject_requests(status, created_at DESC);
"""

# The earlier migration inserted one selection per existing course offering.
# Those rows share the migration transaction timestamp, were never edited by a
# faculty member (updated_at IS NULL) and point at an offering created before
# the selection. An explicit faculty selection creates or reuses its offering in
# the same transaction, so its timestamps match. This identifies the automatic
# backfill without touching any genuine selection.
_CORRECTION_SQL = f"""
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     VARCHAR(80) PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

ALTER TABLE faculty_subject_selections
    ADD COLUMN IF NOT EXISTS origin VARCHAR(20) NOT NULL DEFAULT 'faculty';

-- Reference data the dropdowns must always offer, even with no offerings.
INSERT INTO academic_years (academic_year)
VALUES ('2026-27'), ('2027-28')
ON CONFLICT (academic_year) DO NOTHING;

INSERT INTO semesters (semester_number)
VALUES (1), (2), (3), (4), (5), (6), (7), (8)
ON CONFLICT (semester_number) DO NOTHING;

UPDATE faculty_subject_selections fss
SET origin = 'backfill',
    is_active = FALSE,
    updated_at = CURRENT_TIMESTAMP
WHERE fss.origin = 'faculty'
  AND fss.is_active = TRUE
  AND fss.updated_at IS NULL
  AND fss.created_at = (SELECT MIN(created_at) FROM faculty_subject_selections)
  AND EXISTS (
      SELECT 1
      FROM course_offerings co
      WHERE co.faculty_id = fss.faculty_id
        AND co.subject_code = fss.subject_code
        AND co.academic_year = fss.academic_year
        AND co.semester_number = fss.semester_number
        AND co.created_at < fss.created_at
  );

INSERT INTO schema_migrations (version)
VALUES ('{_BACKFILL_CORRECTION}')
ON CONFLICT (version) DO NOTHING;
"""

# Reversible archive support for student accounts. The flag is additive and
# defaults to TRUE, so existing students keep working until an administrator
# explicitly archives them.
_STUDENT_ACTIVE_SQL = f"""
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     VARCHAR(80) PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

ALTER TABLE students
    ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;

CREATE INDEX IF NOT EXISTS idx_students_active ON students(is_active);

INSERT INTO schema_migrations (version)
VALUES ('{_STUDENT_ACTIVE_SUPPORT}')
ON CONFLICT (version) DO NOTHING;
"""


# Verified class rosters used by the faculty completion tracker. Only rows an
# administrator explicitly adds count as eligible students; the tracker never
# treats every registered student as enrolled.
_ENROLLMENT_SQL = f"""
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     VARCHAR(80) PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS student_enrollments (
    enrollment_id   SERIAL PRIMARY KEY,
    student_id      VARCHAR(50) NOT NULL REFERENCES students(student_id) ON UPDATE CASCADE ON DELETE CASCADE,
    subject_code    VARCHAR(20) NOT NULL REFERENCES subjects(subject_code) ON UPDATE CASCADE ON DELETE RESTRICT,
    academic_year   VARCHAR(9) NOT NULL REFERENCES academic_years(academic_year) ON UPDATE CASCADE ON DELETE RESTRICT,
    semester_number INTEGER NOT NULL REFERENCES semesters(semester_number) ON UPDATE CASCADE ON DELETE RESTRICT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT student_enrollments_unique UNIQUE (student_id, subject_code, academic_year, semester_number)
);

CREATE INDEX IF NOT EXISTS idx_student_enrollments_scope
    ON student_enrollments(subject_code, academic_year, semester_number);
CREATE INDEX IF NOT EXISTS idx_student_enrollments_student
    ON student_enrollments(student_id);

INSERT INTO schema_migrations (version)
VALUES ('{_ENROLLMENT_SUPPORT}')
ON CONFLICT (version) DO NOTHING;
"""


# Password recovery: one optional student contact address plus a single-use,
# hashed reset-token table. The token row references exactly one account, so a
# token cannot be replayed against a different role. Nothing here touches an
# existing password or any other row.
_PASSWORD_RECOVERY_SQL = f"""
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     VARCHAR(80) PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

ALTER TABLE students
    ADD COLUMN IF NOT EXISTS recovery_email VARCHAR(160);

CREATE UNIQUE INDEX IF NOT EXISTS idx_students_recovery_email
    ON students(recovery_email) WHERE recovery_email IS NOT NULL;

CREATE TABLE IF NOT EXISTS password_reset_tokens (
    token_id        SERIAL PRIMARY KEY,
    student_id      VARCHAR(50) REFERENCES students(student_id) ON UPDATE CASCADE ON DELETE CASCADE,
    faculty_id      INTEGER REFERENCES faculty(faculty_id) ON UPDATE CASCADE ON DELETE CASCADE,
    admin_id        INTEGER REFERENCES admins(admin_id) ON UPDATE CASCADE ON DELETE CASCADE,
    token_hash      CHAR(64) NOT NULL UNIQUE,
    expires_at      TIMESTAMPTZ NOT NULL,
    used_at         TIMESTAMPTZ,
    request_ip      VARCHAR(64),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT password_reset_tokens_one_owner CHECK (
        (student_id IS NOT NULL)::int
        + (faculty_id IS NOT NULL)::int
        + (admin_id IS NOT NULL)::int = 1
    )
);

CREATE INDEX IF NOT EXISTS idx_password_reset_student
    ON password_reset_tokens(student_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_password_reset_faculty
    ON password_reset_tokens(faculty_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_password_reset_admin
    ON password_reset_tokens(admin_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_password_reset_expiry
    ON password_reset_tokens(expires_at);

INSERT INTO schema_migrations (version)
VALUES ('{_PASSWORD_RECOVERY_SUPPORT}')
ON CONFLICT (version) DO NOTHING;
"""


# Monthly audit-log retention. The metadata table is separate from audit_logs
# so the cleanup record survives the rows it deletes. A unique period key makes
# the job idempotent; the row is updated in place on a retry.
_AUDIT_CLEANUP_SQL = f"""
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     VARCHAR(80) PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS audit_cleanup_runs (
    run_id          BIGSERIAL PRIMARY KEY,
    period_key      VARCHAR(7) NOT NULL UNIQUE,
    period_start    TIMESTAMPTZ NOT NULL,
    period_end      TIMESTAMPTZ NOT NULL,
    status          VARCHAR(16) NOT NULL DEFAULT 'running',
    deleted_count   INTEGER NOT NULL DEFAULT 0,
    triggered_by    VARCHAR(32) NOT NULL DEFAULT 'cron',
    started_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at     TIMESTAMPTZ,
    error_message   TEXT,
    CONSTRAINT audit_cleanup_runs_status_check
        CHECK (status IN ('running', 'succeeded', 'failed'))
);

CREATE INDEX IF NOT EXISTS idx_audit_cleanup_finished
    ON audit_cleanup_runs(finished_at DESC);

INSERT INTO schema_migrations (version)
VALUES ('{_AUDIT_CLEANUP_SUPPORT}')
ON CONFLICT (version) DO NOTHING;
"""


# End-of-semester individual faculty performance reports. The snapshot keeps the
# delivered document stable; one row per faculty/scope makes status easy to
# compute and prevents duplicate reports.
_PERFORMANCE_REPORTS_SQL = f"""
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     VARCHAR(80) PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS faculty_performance_reports (
    report_id       BIGSERIAL PRIMARY KEY,
    faculty_id      INTEGER NOT NULL REFERENCES faculty(faculty_id) ON UPDATE CASCADE ON DELETE CASCADE,
    academic_year   VARCHAR(9) NOT NULL REFERENCES academic_years(academic_year) ON UPDATE CASCADE ON DELETE RESTRICT,
    semester_number INTEGER NOT NULL REFERENCES semesters(semester_number) ON UPDATE CASCADE ON DELETE RESTRICT,
    status          VARCHAR(16) NOT NULL DEFAULT 'generated',
    snapshot        JSONB NOT NULL,
    generated_by    INTEGER REFERENCES admins(admin_id) ON UPDATE CASCADE ON DELETE SET NULL,
    generated_at    TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    sent_by         INTEGER REFERENCES admins(admin_id) ON UPDATE CASCADE ON DELETE SET NULL,
    sent_at         TIMESTAMPTZ,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT faculty_performance_reports_unique
        UNIQUE (faculty_id, academic_year, semester_number),
    CONSTRAINT faculty_performance_reports_status_check
        CHECK (status IN ('generated', 'sent')),
    CONSTRAINT faculty_performance_reports_sent_check
        CHECK (status <> 'sent' OR sent_at IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_fpr_scope
    ON faculty_performance_reports(academic_year, semester_number, status);
CREATE INDEX IF NOT EXISTS idx_fpr_faculty
    ON faculty_performance_reports(faculty_id, sent_at DESC);

INSERT INTO schema_migrations (version)
VALUES ('{_PERFORMANCE_REPORTS_SUPPORT}')
ON CONFLICT (version) DO NOTHING;
"""


# Section A/B support. Columns stay nullable so legacy rows keep working until
# an administrator verifies them; NULL is never converted to section A. The old
# scope unique constraints are widened with the section so a faculty member can
# teach the same subject to both sections.
_SECTIONS_SQL = f"""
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
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'students_section_check') THEN
        ALTER TABLE students
            ADD CONSTRAINT students_section_check
            CHECK (section IS NULL OR section IN ('A', 'B'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'course_offerings_section_check') THEN
        ALTER TABLE course_offerings
            ADD CONSTRAINT course_offerings_section_check
            CHECK (section IS NULL OR section IN ('A', 'B'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'faculty_subject_selections_section_check') THEN
        ALTER TABLE faculty_subject_selections
            ADD CONSTRAINT faculty_subject_selections_section_check
            CHECK (section IS NULL OR section IN ('A', 'B'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'student_enrollments_section_check') THEN
        ALTER TABLE student_enrollments
            ADD CONSTRAINT student_enrollments_section_check
            CHECK (section IS NULL OR section IN ('A', 'B'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'faculty_performance_reports_section_check') THEN
        ALTER TABLE faculty_performance_reports
            ADD CONSTRAINT faculty_performance_reports_section_check
            CHECK (section IS NULL OR section IN ('A', 'B'));
    END IF;
END $$;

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
VALUES ('{_SECTIONS_SUPPORT}')
ON CONFLICT (version) DO NOTHING;
"""


# Administrator data lifecycle. Graduation/departure are explicit confirmations.
# Phase 1 de-identification used these markers and kept a pseudonymised row; they
# remain additive history so legacy rows are still readable and guarded.
# The columns are nullable and no existing row is modified here.
_DATA_LIFECYCLE_SQL = f"""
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
VALUES ('{_DATA_LIFECYCLE_SUPPORT}')
ON CONFLICT (version) DO NOTHING;
"""


# Permanent deletion support. Phase 2 removes personal account rows entirely and
# keeps historical feedback/offerings/reports under an identity-independent
# schema with stable former_faculty labels. Every change is additive/idempotent.
_PERMANENT_DELETION_SQL = f"""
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

ALTER TABLE feedback
    ALTER COLUMN student_id DROP NOT NULL;
ALTER TABLE feedback
    DROP CONSTRAINT IF EXISTS feedback_student_id_fkey;
ALTER TABLE feedback
    ADD CONSTRAINT feedback_student_id_fkey
    FOREIGN KEY (student_id) REFERENCES students(student_id)
    ON UPDATE CASCADE ON DELETE SET NULL;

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
VALUES ('{_PERMANENT_DELETION_SUPPORT}')
ON CONFLICT (version) DO NOTHING;
"""


# Offerings and reports must have exactly one owner: either the live faculty
# account or the stable non-identifying former_faculty label. This also makes a
# direct SQL faculty delete fail instead of silently stranding historical rows
# through the ON DELETE SET NULL foreign keys. Additive and idempotent; fails
# loudly if pre-existing rows are invalid rather than altering data.
_OWNERSHIP_CONSTRAINTS_SQL = f"""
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
            'Cannot add exactly-one-owner constraints: % course_offerings and % faculty_performance_reports rows have an invalid owner.',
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
VALUES ('{_OWNERSHIP_CONSTRAINTS_SUPPORT}')
ON CONFLICT (version) DO NOTHING;
"""


# Anonymous completion totals preserved across permanent student deletion.
# Only aggregate eligible/submitted counts are stored; no student identity is
# retained. Additive and idempotent.
_COMPLETION_HISTORY_SQL = f"""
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
VALUES ('{_COMPLETION_HISTORY_SUPPORT}')
ON CONFLICT (version) DO NOTHING;
"""


# Preserve completion_history aggregates when a faculty member is permanently
# deleted by re-pointing rows at a stable former_faculty label. Additive and
# idempotent; see database/migrations/013_completion_history_former_faculty.sql.
_COMPLETION_HISTORY_FORMER_SQL = f"""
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
VALUES ('{_COMPLETION_HISTORY_FORMER_SUPPORT}')
ON CONFLICT (version) DO NOTHING;
"""


# Case-insensitive student USN uniqueness. The primary key is case-sensitive,
# so this additive expression index prevents case-variant duplicates at the
# database layer. Existing legacy rows are preserved and the broad format check
# is left unchanged; pre-existing duplicate groups fail loudly for an operator.
_STUDENT_USN_UNIQUE_SQL = f"""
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
VALUES ('{_STUDENT_USN_UNIQUE_SUPPORT}')
ON CONFLICT (version) DO NOTHING;
"""


def _tables_present(conn: psycopg.Connection) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT to_regclass(%s) AS selections, to_regclass(%s) AS requests",
            (f"public.{_REQUIRED_TABLES[0]}", f"public.{_REQUIRED_TABLES[1]}"),
        )
        row = cur.fetchone()
    return bool(row and row["selections"] and row["requests"])


def _migration_applied(conn: psycopg.Connection, version: str) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.schema_migrations') AS table")
        if cur.fetchone()["table"] is None:
            return False
        cur.execute("SELECT 1 FROM schema_migrations WHERE version = %s", (version,))
        return cur.fetchone() is not None


def _correction_applied(conn: psycopg.Connection) -> bool:
    return _migration_applied(conn, _BACKFILL_CORRECTION)


def ensure_runtime_schema() -> None:
    """Create missing objects and apply the one-time backfill correction.

    Failures are logged and swallowed: preview deployments without a database
    must keep working, and the API already reports a 503 for real outages. The
    next request retries because the ready flag is only set on success.
    """

    global _schema_ready
    if _schema_ready:
        return
    try:
        conn = connect()
    except psycopg.OperationalError:
        logger.warning("Skipping schema check: database is unavailable.")
        return
    try:
        if not _tables_present(conn):
            conn.rollback()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(hashtext('facultyinsight_schema_002'))")
                    cur.execute(_SCHEMA_SQL)
            conn.commit()
            logger.info("Created the faculty self-selection tables.")

        if not _correction_applied(conn):
            conn.rollback()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(hashtext('facultyinsight_schema_003'))")
                    cur.execute(_CORRECTION_SQL)
            conn.commit()
            logger.info("Deactivated automatically backfilled faculty selections.")

        if not _migration_applied(conn, _STUDENT_ACTIVE_SUPPORT):
            conn.rollback()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(hashtext('facultyinsight_schema_004'))")
                    cur.execute(_STUDENT_ACTIVE_SQL)
            conn.commit()
            logger.info("Added the reversible student archive flag.")

        if not _migration_applied(conn, _ENROLLMENT_SUPPORT):
            conn.rollback()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(hashtext('facultyinsight_schema_005'))")
                    cur.execute(_ENROLLMENT_SQL)
            conn.commit()
            logger.info("Created the verified class roster table.")

        if not _migration_applied(conn, _PASSWORD_RECOVERY_SUPPORT):
            conn.rollback()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(hashtext('facultyinsight_schema_006'))")
                    cur.execute(_PASSWORD_RECOVERY_SQL)
            conn.commit()
            logger.info("Added the password recovery tables.")

        if not _migration_applied(conn, _AUDIT_CLEANUP_SUPPORT):
            conn.rollback()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(hashtext('facultyinsight_schema_007'))")
                    cur.execute(_AUDIT_CLEANUP_SQL)
            conn.commit()
            logger.info("Added the audit log cleanup metadata table.")

        if not _migration_applied(conn, _PERFORMANCE_REPORTS_SUPPORT):
            conn.rollback()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(hashtext('facultyinsight_schema_008'))")
                    cur.execute(_PERFORMANCE_REPORTS_SQL)
            conn.commit()
            logger.info("Added the faculty performance report table.")

        if not _migration_applied(conn, _SECTIONS_SUPPORT):
            conn.rollback()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(hashtext('facultyinsight_schema_009'))")
                    cur.execute(_SECTIONS_SQL)
            conn.commit()
            logger.info("Added section A/B support to students, assignments and rosters.")

        if not _migration_applied(conn, _DATA_LIFECYCLE_SUPPORT):
            conn.rollback()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(hashtext('facultyinsight_schema_010'))")
                    cur.execute(_DATA_LIFECYCLE_SQL)
            conn.commit()
            logger.info("Added administrator data lifecycle markers.")

        if not _migration_applied(conn, _PERMANENT_DELETION_SUPPORT):
            conn.rollback()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(hashtext('facultyinsight_schema_011'))")
                    cur.execute(_PERMANENT_DELETION_SQL)
            conn.commit()
            logger.info("Added permanent deletion and former faculty history support.")

        if not _migration_applied(conn, _OWNERSHIP_CONSTRAINTS_SUPPORT):
            conn.rollback()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(hashtext('facultyinsight_schema_012'))")
                    cur.execute(_OWNERSHIP_CONSTRAINTS_SQL)
            conn.commit()
            logger.info("Added exactly-one-owner constraints for offerings and reports.")

        if not _migration_applied(conn, _COMPLETION_HISTORY_SUPPORT):
            conn.rollback()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(hashtext('facultyinsight_schema_013'))")
                    cur.execute(_COMPLETION_HISTORY_SQL)
            conn.commit()
            logger.info("Added anonymous completion history for permanent student deletion.")

        if not _migration_applied(conn, _COMPLETION_HISTORY_FORMER_SUPPORT):
            conn.rollback()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(hashtext('facultyinsight_schema_014'))")
                    cur.execute(_COMPLETION_HISTORY_FORMER_SQL)
            conn.commit()
            logger.info("Preserved completion history across permanent faculty deletion.")

        if not _migration_applied(conn, _STUDENT_USN_UNIQUE_SUPPORT):
            conn.rollback()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(hashtext('facultyinsight_schema_015'))")
                    cur.execute(_STUDENT_USN_UNIQUE_SQL)
            conn.commit()
            logger.info("Added case-insensitive uniqueness for student USNs.")

        _schema_ready = True
    except psycopg.Error:
        logger.exception("Could not apply the faculty self-selection schema upgrade.")
    finally:
        conn.close()
