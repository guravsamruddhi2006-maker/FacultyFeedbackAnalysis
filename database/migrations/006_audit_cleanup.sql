-- Monthly audit-log retention.
--
-- Adds a metadata table that records one row per cleaned calendar month. It is
-- separate from audit_logs so the cleanup record survives the rows it deletes.
-- The unique period_key makes the job idempotent and safe against duplicate
-- scheduler deliveries.
--
-- This migration is additive and idempotent. It never drops or truncates a
-- table, column or row, and it never touches audit_logs data.
BEGIN;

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
VALUES ('006_audit_cleanup')
ON CONFLICT (version) DO NOTHING;

COMMIT;
