-- Secure password recovery for students, faculty and administrators.
--
-- Adds one optional contact address for students (they sign in with a USN, not
-- an email) and a single-use, hashed reset-token table. The token row points at
-- exactly one account through a real foreign key, so a token can never be
-- replayed against a different role or account.
--
-- This migration is additive and idempotent. It never drops or truncates a
-- table, column or row, and it never reads or rewrites an existing password.
BEGIN;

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

CREATE TABLE IF NOT EXISTS schema_migrations (
    version     VARCHAR(80) PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

INSERT INTO schema_migrations (version)
VALUES ('005_password_recovery')
ON CONFLICT (version) DO NOTHING;

COMMIT;
