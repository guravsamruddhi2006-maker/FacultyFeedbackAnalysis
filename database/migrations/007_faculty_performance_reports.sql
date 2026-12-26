-- End-of-semester individual faculty performance reports.
--
-- One row per faculty, academic year and semester. The report body is stored as
-- an immutable JSON snapshot so a report already sent to a faculty member never
-- changes afterwards. A row is only created when an administrator generates the
-- report; "pending" simply means no row exists yet.
--
-- This migration is additive and idempotent. It never drops or truncates a
-- table, column or row, and it never changes existing feedback or analytics.
BEGIN;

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
VALUES ('007_faculty_performance_reports')
ON CONFLICT (version) DO NOTHING;

COMMIT;
