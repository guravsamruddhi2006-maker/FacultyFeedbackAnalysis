-- FacultyInsight - canonical PostgreSQL 18 schema
-- Safe to use as a Docker init script against an empty database.
BEGIN;

CREATE TABLE IF NOT EXISTS departments (
    id              SERIAL PRIMARY KEY,
    name            VARCHAR(120) NOT NULL UNIQUE,
    code            VARCHAR(10)  NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS semesters (
    semester_number INTEGER PRIMARY KEY,
    CONSTRAINT semesters_number_check CHECK (semester_number BETWEEN 1 AND 8)
);

CREATE TABLE IF NOT EXISTS academic_years (
    academic_year VARCHAR(9) PRIMARY KEY,
    CONSTRAINT academic_years_format_check CHECK (academic_year ~ '^[0-9]{4}-[0-9]{2}$')
);

CREATE TABLE IF NOT EXISTS subjects (
    subject_code    VARCHAR(20) PRIMARY KEY,
    subject_name    VARCHAR(180) NOT NULL,
    semester_number INTEGER NOT NULL REFERENCES semesters(semester_number) ON UPDATE CASCADE ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS faculty (
    faculty_id      SERIAL PRIMARY KEY,
    name            VARCHAR(120) NOT NULL,
    email           VARCHAR(160) NOT NULL UNIQUE,
    password_hash   VARCHAR(255) NOT NULL,
    department_id   INTEGER NOT NULL REFERENCES departments(id) ON UPDATE CASCADE ON DELETE RESTRICT,
    status          VARCHAR(20) NOT NULL DEFAULT 'pending',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- Administrator-confirmed departure marker. deidentified_at is a legacy
    -- Phase 1 column kept only so older rows remain readable. Active deletion
    -- removes the faculty row entirely.
    departed_at     TIMESTAMPTZ,
    deidentified_at TIMESTAMPTZ,
    CONSTRAINT faculty_status_check CHECK (status IN ('pending', 'approved', 'rejected', 'inactive'))
);

-- Stable, non-identifying historical faculty reference. When a faculty member
-- is permanently deleted, their offerings and stored performance reports keep
-- pointing at one of these rows so history remains readable without any link
-- to the deleted person. The label is the only public identifier.
CREATE TABLE IF NOT EXISTS former_faculty (
    former_faculty_id SERIAL PRIMARY KEY,
    label             VARCHAR(80) NOT NULL UNIQUE,
    department_id     INTEGER REFERENCES departments(id) ON UPDATE CASCADE ON DELETE SET NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS students (
    student_id      VARCHAR(50) PRIMARY KEY,
    name            VARCHAR(120) NOT NULL,
    department_id   INTEGER NOT NULL REFERENCES departments(id) ON UPDATE CASCADE ON DELETE RESTRICT,
    password_hash   VARCHAR(255) NOT NULL,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    -- Class section A or B. New registrations must provide one. Legacy rows may
    -- stay NULL until an administrator assigns the correct section. NULL is
    -- never silently treated as section A.
    section         VARCHAR(1),
    -- Optional contact address used only for password recovery. Students sign
    -- in with their USN, so this is never an authentication identifier.
    recovery_email  VARCHAR(160),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- Graduation is an explicit administrator confirmation, and it is never
    -- derived from a semester number or a roster. Phase 2 permanently deletes
    -- personal records. deidentified_at is a legacy Phase 1 marker kept only so
    -- older pseudonymised rows remain readable and guarded.
    graduated_at    TIMESTAMPTZ,
    deidentified_at TIMESTAMPTZ,
    CONSTRAINT students_usn_check CHECK (student_id ~ '^[A-Za-z0-9]{6,50}$'),
    CONSTRAINT students_section_check CHECK (section IS NULL OR section IN ('A', 'B'))
);

CREATE TABLE IF NOT EXISTS admins (
    admin_id        SERIAL PRIMARY KEY,
    name            VARCHAR(120) NOT NULL,
    email           VARCHAR(160) NOT NULL UNIQUE,
    password_hash   VARCHAR(255) NOT NULL,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS course_offerings (
    offering_id     SERIAL PRIMARY KEY,
    academic_year   VARCHAR(9) NOT NULL REFERENCES academic_years(academic_year) ON UPDATE CASCADE ON DELETE RESTRICT,
    semester_number INTEGER NOT NULL REFERENCES semesters(semester_number) ON UPDATE CASCADE ON DELETE RESTRICT,
    subject_code    VARCHAR(20) NOT NULL REFERENCES subjects(subject_code) ON UPDATE CASCADE ON DELETE RESTRICT,
    -- Exactly one of faculty_id or former_faculty_id is expected for an
    -- offering. faculty_id becomes NULL when the faculty member is deleted and
    -- the offering is re-pointed at a stable former_faculty label.
    faculty_id      INTEGER REFERENCES faculty(faculty_id) ON UPDATE CASCADE ON DELETE SET NULL,
    former_faculty_id INTEGER REFERENCES former_faculty(former_faculty_id) ON UPDATE CASCADE ON DELETE SET NULL,
    -- A section belongs to the faculty/subject/year/semester assignment, not to
    -- the faculty account. NULL represents a legacy assignment whose section an
    -- administrator still has to verify.
    section         VARCHAR(1),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT course_offerings_section_check CHECK (section IS NULL OR section IN ('A', 'B')),
    CONSTRAINT course_offerings_one_owner_check
        CHECK ((faculty_id IS NOT NULL) <> (former_faculty_id IS NOT NULL))
);

-- Faculty choose their own teaching subjects. An administrator never assigns a
-- faculty member here, and the catalog stays independent of this relationship.
CREATE TABLE IF NOT EXISTS faculty_subject_selections (
    selection_id    SERIAL PRIMARY KEY,
    faculty_id      INTEGER NOT NULL REFERENCES faculty(faculty_id) ON UPDATE CASCADE ON DELETE CASCADE,
    subject_code    VARCHAR(20) NOT NULL REFERENCES subjects(subject_code) ON UPDATE CASCADE ON DELETE RESTRICT,
    academic_year   VARCHAR(9) NOT NULL REFERENCES academic_years(academic_year) ON UPDATE CASCADE ON DELETE RESTRICT,
    semester_number INTEGER NOT NULL REFERENCES semesters(semester_number) ON UPDATE CASCADE ON DELETE RESTRICT,
    -- The same faculty member may teach the same subject to both sections, so
    -- the section is part of the assignment key.
    section         VARCHAR(1),
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    origin          VARCHAR(20) NOT NULL DEFAULT 'faculty',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMPTZ,
    CONSTRAINT faculty_subject_selections_section_check CHECK (section IS NULL OR section IN ('A', 'B'))
);

-- Administrator-maintained class roster. Completion tracking must never infer
-- eligibility from every registered student: only students an administrator has
-- verified as enrolled in this subject, academic year and semester count.
CREATE TABLE IF NOT EXISTS student_enrollments (
    enrollment_id   SERIAL PRIMARY KEY,
    student_id      VARCHAR(50) NOT NULL REFERENCES students(student_id) ON UPDATE CASCADE ON DELETE CASCADE,
    subject_code    VARCHAR(20) NOT NULL REFERENCES subjects(subject_code) ON UPDATE CASCADE ON DELETE RESTRICT,
    academic_year   VARCHAR(9) NOT NULL REFERENCES academic_years(academic_year) ON UPDATE CASCADE ON DELETE RESTRICT,
    semester_number INTEGER NOT NULL REFERENCES semesters(semester_number) ON UPDATE CASCADE ON DELETE RESTRICT,
    -- Rosters are section-specific. NULL keeps legacy rosters visible until an
    -- administrator confirms their section.
    section         VARCHAR(1),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT student_enrollments_section_check CHECK (section IS NULL OR section IN ('A', 'B'))
);

-- Anonymous historical completion totals preserved when a student account is
-- permanently deleted. Only aggregate counts are stored and there is no student
-- identifier or foreign key to students, so the archive cannot be linked back
-- to a person. One row per owner (live faculty member or stable former-faculty
-- label) and subject/year/semester/section (NULL section means the combined
-- "all sections" view). When the faculty member is permanently deleted the
-- rows are re-pointed to the allocated former_faculty label rather than being
-- cascaded away, so historical completion percentages remain intact without
-- retaining the deleted faculty identity.
CREATE TABLE IF NOT EXISTS completion_history (
    history_id                  BIGSERIAL PRIMARY KEY,
    faculty_id                  INTEGER REFERENCES faculty(faculty_id) ON UPDATE CASCADE ON DELETE SET NULL,
    subject_code                VARCHAR(20) NOT NULL REFERENCES subjects(subject_code) ON UPDATE CASCADE ON DELETE RESTRICT,
    academic_year               VARCHAR(9) NOT NULL REFERENCES academic_years(academic_year) ON UPDATE CASCADE ON DELETE RESTRICT,
    semester_number             INTEGER NOT NULL REFERENCES semesters(semester_number) ON UPDATE CASCADE ON DELETE RESTRICT,
    section                     VARCHAR(1),
    archived_eligible_count     INTEGER NOT NULL DEFAULT 0,
    archived_submitted_count    INTEGER NOT NULL DEFAULT 0,
    created_at                  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at                  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    former_faculty_id           INTEGER REFERENCES former_faculty(former_faculty_id) ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT completion_history_section_check CHECK (section IS NULL OR section IN ('A', 'B')),
    CONSTRAINT completion_history_counts_check
        CHECK (archived_eligible_count >= 0
               AND archived_submitted_count >= 0
               AND archived_submitted_count <= archived_eligible_count),
    CONSTRAINT completion_history_one_owner_check
        CHECK ((faculty_id IS NOT NULL) <> (former_faculty_id IS NOT NULL))
);

-- Faculty may request a subject that is missing from the official catalog.
-- A request only becomes a catalog subject after administrator approval.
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

CREATE TABLE IF NOT EXISTS feedback_questions (
    question_id     SERIAL PRIMARY KEY,
    question_text   VARCHAR(500) NOT NULL,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT feedback_questions_text_check CHECK (length(trim(question_text)) >= 5)
);

CREATE TABLE IF NOT EXISTS feedback_periods (
    academic_year   VARCHAR(9) NOT NULL REFERENCES academic_years(academic_year) ON UPDATE CASCADE ON DELETE CASCADE,
    semester_number INTEGER NOT NULL REFERENCES semesters(semester_number) ON UPDATE CASCADE ON DELETE RESTRICT,
    start_date      TIMESTAMPTZ NOT NULL,
    end_date        TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (academic_year, semester_number),
    CONSTRAINT feedback_period_dates_check CHECK (end_date > start_date)
);

CREATE TABLE IF NOT EXISTS feedback (
    feedback_id     SERIAL PRIMARY KEY,
    -- Identity-independent history: when a student is permanently deleted this
    -- becomes NULL, so the feedback row keeps only anonymous ratings, comment
    -- and the offering/subject/year/semester context. NULL values are distinct
    -- for the uniqueness constraint, so historical rows are never merged.
    student_id      VARCHAR(50) REFERENCES students(student_id) ON UPDATE CASCADE ON DELETE SET NULL,
    offering_id     INTEGER NOT NULL REFERENCES course_offerings(offering_id) ON UPDATE CASCADE ON DELETE CASCADE,
    submitted_at    TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMPTZ,
    comment         TEXT NOT NULL,
    CONSTRAINT feedback_comment_length_check CHECK (char_length(comment) BETWEEN 10 AND 1000),
    CONSTRAINT feedback_student_offering_unique UNIQUE (student_id, offering_id)
);

CREATE TABLE IF NOT EXISTS feedback_answer (
    answer_id       SERIAL PRIMARY KEY,
    feedback_id     INTEGER NOT NULL REFERENCES feedback(feedback_id) ON UPDATE CASCADE ON DELETE CASCADE,
    question_id     INTEGER NOT NULL REFERENCES feedback_questions(question_id) ON UPDATE CASCADE ON DELETE RESTRICT,
    rating          INTEGER NOT NULL,
    CONSTRAINT rating_range_check CHECK (rating BETWEEN 1 AND 5),
    CONSTRAINT feedback_answer_unique_question UNIQUE (feedback_id, question_id)
);

-- Single-use, hashed password-reset tokens. Exactly one owner column is set,
-- so a token is always bound to one role and one account. Deleting an account
-- cascades to its outstanding tokens.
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

CREATE TABLE IF NOT EXISTS audit_logs (
    log_id          BIGSERIAL PRIMARY KEY,
    actor_role      VARCHAR(20) NOT NULL,
    actor_id        VARCHAR(50) NOT NULL,
    action          VARCHAR(80) NOT NULL,
    entity_type     VARCHAR(80),
    entity_id       VARCHAR(80),
    details         JSONB NOT NULL DEFAULT '{}'::jsonb,
    ip_address      VARCHAR(64),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Monthly retention metadata. Kept separate from audit_logs so the cleanup
-- record survives the rows it deletes. A unique period key makes the job
-- idempotent and safe against duplicate scheduler deliveries.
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

-- End-of-semester individual faculty performance reports. A report is generated
-- from the same aggregated feedback that powers the faculty dashboard, then
-- stored as an immutable snapshot so the document the faculty member receives
-- never changes after it is sent. One row per faculty, academic year and
-- semester. "pending" is represented by the absence of a row.
CREATE TABLE IF NOT EXISTS faculty_performance_reports (
    report_id       BIGSERIAL PRIMARY KEY,
    -- A deleted faculty member's stored reports are preserved under a stable
    -- former_faculty label. faculty_id becomes NULL and the snapshot is scrubbed.
    faculty_id      INTEGER REFERENCES faculty(faculty_id) ON UPDATE CASCADE ON DELETE SET NULL,
    former_faculty_id INTEGER REFERENCES former_faculty(former_faculty_id) ON UPDATE CASCADE ON DELETE SET NULL,
    academic_year   VARCHAR(9) NOT NULL REFERENCES academic_years(academic_year) ON UPDATE CASCADE ON DELETE RESTRICT,
    semester_number INTEGER NOT NULL REFERENCES semesters(semester_number) ON UPDATE CASCADE ON DELETE RESTRICT,
    -- Reports are section-specific so the same faculty member can receive one
    -- report per section taught. NULL preserves legacy combined reports.
    section         VARCHAR(1),
    status          VARCHAR(16) NOT NULL DEFAULT 'generated',
    snapshot        JSONB NOT NULL,
    generated_by    INTEGER REFERENCES admins(admin_id) ON UPDATE CASCADE ON DELETE SET NULL,
    generated_at    TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    sent_by         INTEGER REFERENCES admins(admin_id) ON UPDATE CASCADE ON DELETE SET NULL,
    sent_at         TIMESTAMPTZ,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT faculty_performance_reports_section_check CHECK (section IS NULL OR section IN ('A', 'B')),
    CONSTRAINT faculty_performance_reports_status_check
        CHECK (status IN ('generated', 'sent')),
    CONSTRAINT faculty_performance_reports_sent_check
        CHECK (status <> 'sent' OR sent_at IS NOT NULL),
    CONSTRAINT faculty_performance_reports_one_owner_check
        CHECK ((faculty_id IS NOT NULL) <> (former_faculty_id IS NOT NULL))
);

CREATE INDEX IF NOT EXISTS idx_fpr_scope
    ON faculty_performance_reports(academic_year, semester_number, status);
CREATE INDEX IF NOT EXISTS idx_fpr_faculty
    ON faculty_performance_reports(faculty_id, sent_at DESC);

CREATE INDEX IF NOT EXISTS idx_faculty_status ON faculty(status);
CREATE INDEX IF NOT EXISTS idx_students_active ON students(is_active);
-- Student USNs are unique case-insensitively. The primary key remains exact;
-- this expression index blocks case-variant duplicates at the database layer.
CREATE UNIQUE INDEX IF NOT EXISTS uq_students_usn_upper ON students (UPPER(student_id));
CREATE INDEX IF NOT EXISTS idx_students_graduated ON students(graduated_at) WHERE graduated_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_students_deidentified ON students(deidentified_at) WHERE deidentified_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_faculty_departed ON faculty(departed_at) WHERE departed_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_faculty_deidentified ON faculty(deidentified_at) WHERE deidentified_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_course_offerings_faculty ON course_offerings(faculty_id);
CREATE INDEX IF NOT EXISTS idx_course_offerings_scope ON course_offerings(academic_year, semester_number, subject_code);
CREATE INDEX IF NOT EXISTS idx_faculty_selections_faculty ON faculty_subject_selections(faculty_id, is_active);
CREATE UNIQUE INDEX IF NOT EXISTS uq_completion_history_scope
    ON completion_history (
        faculty_id, subject_code, academic_year, semester_number, COALESCE(section, ''));
CREATE UNIQUE INDEX IF NOT EXISTS uq_completion_history_former_scope
    ON completion_history (
        former_faculty_id, subject_code, academic_year, semester_number, COALESCE(section, ''))
    WHERE former_faculty_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_completion_history_faculty
    ON completion_history(faculty_id);
CREATE INDEX IF NOT EXISTS idx_completion_history_former_faculty
    ON completion_history(former_faculty_id);
CREATE INDEX IF NOT EXISTS idx_faculty_selections_scope ON faculty_subject_selections(academic_year, semester_number, subject_code, is_active);
CREATE INDEX IF NOT EXISTS idx_faculty_selections_section ON faculty_subject_selections(section);
CREATE INDEX IF NOT EXISTS idx_course_offerings_section ON course_offerings(section);
CREATE INDEX IF NOT EXISTS idx_student_enrollments_section ON student_enrollments(section);
CREATE INDEX IF NOT EXISTS idx_student_enrollments_scope ON student_enrollments(subject_code, academic_year, semester_number, section);
-- NULL means "legacy, section not verified yet". Treating NULL as an empty
-- value keeps the scope key unique for legacy rows as well as sectioned rows,
-- so repeat inserts cannot create duplicates while an administrator backfills.
-- Offerings and reports are keyed by either the active faculty_id or the
-- historical former_faculty_id, so deleting a faculty member never collides
-- with another deleted faculty member in the same subject scope.
CREATE UNIQUE INDEX IF NOT EXISTS uq_course_offerings_section
    ON course_offerings (academic_year, semester_number, subject_code,
        COALESCE('faculty:' || faculty_id::text, 'former:' || former_faculty_id::text, 'legacy'),
        COALESCE(section, ''));
CREATE UNIQUE INDEX IF NOT EXISTS uq_faculty_selections_section
    ON faculty_subject_selections (faculty_id, subject_code, academic_year, semester_number, COALESCE(section, ''));
CREATE UNIQUE INDEX IF NOT EXISTS uq_student_enrollments_section
    ON student_enrollments (student_id, subject_code, academic_year, semester_number, COALESCE(section, ''));
CREATE UNIQUE INDEX IF NOT EXISTS uq_faculty_performance_reports_section
    ON faculty_performance_reports (
        COALESCE('faculty:' || faculty_id::text, 'former:' || former_faculty_id::text, 'legacy'),
        academic_year, semester_number, COALESCE(section, ''));
CREATE INDEX IF NOT EXISTS idx_course_offerings_former_faculty ON course_offerings(former_faculty_id);
CREATE INDEX IF NOT EXISTS idx_fpr_former_faculty ON faculty_performance_reports(former_faculty_id);
CREATE INDEX IF NOT EXISTS idx_student_enrollments_student ON student_enrollments(student_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_subject_requests_pending_code
    ON subject_requests(subject_code) WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS idx_subject_requests_faculty ON subject_requests(faculty_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_subject_requests_status ON subject_requests(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_feedback_offering ON feedback(offering_id);
CREATE INDEX IF NOT EXISTS idx_feedback_student ON feedback(student_id);
CREATE INDEX IF NOT EXISTS idx_feedback_answers_question ON feedback_answer(question_id);
CREATE INDEX IF NOT EXISTS idx_feedback_period_dates ON feedback_periods(start_date, end_date);
CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON audit_logs(created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_students_recovery_email
    ON students(recovery_email) WHERE recovery_email IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_password_reset_student ON password_reset_tokens(student_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_password_reset_faculty ON password_reset_tokens(faculty_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_password_reset_admin ON password_reset_tokens(admin_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_password_reset_expiry ON password_reset_tokens(expires_at);

COMMIT;
