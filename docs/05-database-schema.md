# 05 — Database Schema

> **FacultyInsight** · Documentation set · [Back to index](../README.md#documentation-index)

The canonical schema is `database/schema.sql`. It creates the application tables (21 at the time of writing, including feedback, audit, historical completion and the faculty performance report table). `schema_migrations` is added by migrations/runtime upgrades. It is safe to run against an empty database.

![Entity relationship diagram](./images/database-er-diagram.png)

*Figure 1 — Entity relationship diagram derived from `database/schema.sql`. Solid lines are foreign-key relationships.*

## 5.1 Table groups

| Group | Tables |
|-------|--------|
| Reference data | `departments`, `semesters`, `academic_years`, `subjects`, `feedback_questions` |
| Accounts | `faculty`, `students`, `admins` |
| Teaching load | `faculty_subject_selections`, `subject_requests`, `course_offerings` |
| Rosters | `student_enrollments`, `completion_history` |
| Feedback | `feedback_periods`, `feedback`, `feedback_answer` |
| Operations | `audit_logs`, `schema_migrations` |

## 5.2 Reference tables

### `departments`

| Column | Type | Constraints |
|--------|------|-------------|
| `id` | `SERIAL` | Primary key |
| `name` | `VARCHAR(120)` | `NOT NULL`, `UNIQUE` |
| `code` | `VARCHAR(10)` | `NOT NULL`, `UNIQUE` |

Seeded with `Computer Science and Engineering` / `CSE`.

### `semesters`

| Column | Type | Constraints |
|--------|------|-------------|
| `semester_number` | `INTEGER` | Primary key; `CHECK BETWEEN 1 AND 8` |

### `academic_years`

| Column | Type | Constraints |
|--------|------|-------------|
| `academic_year` | `VARCHAR(9)` | Primary key; `CHECK ~ '^[0-9]{4}-[0-9]{2}$'` |

### `subjects`

| Column | Type | Constraints |
|--------|------|-------------|
| `subject_code` | `VARCHAR(20)` | Primary key |
| `subject_name` | `VARCHAR(180)` | `NOT NULL` |
| `semester_number` | `INTEGER` | `NOT NULL`, FK → `semesters`, `ON DELETE RESTRICT` |

### `feedback_questions`

| Column | Type | Constraints |
|--------|------|-------------|
| `question_id` | `SERIAL` | Primary key |
| `question_text` | `VARCHAR(500)` | `NOT NULL`, `CHECK length(trim(...)) >= 5` |
| `is_active` | `BOOLEAN` | `NOT NULL DEFAULT TRUE` |

Only active questions appear on the feedback form. Deactivating a question does not delete historical answers.

## 5.3 Accounts

### `faculty`

| Column | Type | Constraints |
|--------|------|-------------|
| `faculty_id` | `SERIAL` | Primary key |
| `name` | `VARCHAR(120)` | `NOT NULL` |
| `email` | `VARCHAR(160)` | `NOT NULL`, `UNIQUE` |
| `password_hash` | `VARCHAR(255)` | `NOT NULL` (bcrypt) |
| `department_id` | `INTEGER` | `NOT NULL`, FK → `departments`, `ON DELETE RESTRICT` |
| `status` | `VARCHAR(20)` | `NOT NULL DEFAULT 'pending'`; `CHECK IN ('pending','approved','rejected','inactive')` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT CURRENT_TIMESTAMP` |
| `departed_at` | `TIMESTAMPTZ` | Nullable; set only when an administrator confirms departure |
| `deidentified_at` | `TIMESTAMPTZ` | Nullable; legacy Phase 1 marker, never set by Phase 2 deletion |

Only `approved` faculty can be selected for offerings and can use the faculty portal meaningfully.

`departed_at` and `deidentified_at` are independent of `status`. Confirming departure also sets `status = 'inactive'`, but the timestamp is what records that an administrator explicitly verified the lifecycle change. Phase 2 permanent deletion removes the `faculty` row entirely: offerings and stored reports are re-pointed at a `former_faculty` label, the snapshot is rebuilt from safe fields (faculty block replaced by the label; original name/email/internal id/department, per-comment timestamps and unknown fields removed; malformed or non-object snapshots replaced with a minimal safe object), and selections, subject requests and reset tokens are deleted. `deidentified_at` remains only so rows pseudonymised by Phase 1 stay readable and guarded.

### `former_faculty`

A stable, non-identifying historical reference for a deleted faculty member.

| Column | Type | Constraints |
|--------|------|-------------|
| `former_faculty_id` | `SERIAL` | Primary key |
| `label` | `VARCHAR(80)` | `NOT NULL`, `UNIQUE`; for example `Former Faculty Member 001` |
| `department_id` | `INTEGER` | Nullable, FK → `departments`, `ON DELETE SET NULL` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT CURRENT_TIMESTAMP` |

The label is allocated inside the deletion transaction under an advisory lock, so labels are unique and sequential. It is the only public identity retained for the deleted person; it contains no name, email or internal `faculty_id`.


### `students`

| Column | Type | Constraints |
|--------|------|-------------|
| `student_id` | `VARCHAR(50)` | Primary key (USN); DB `CHECK ~ '^[A-Za-z0-9]{6,50}$'`; case-insensitive unique index `uq_students_usn_upper` on `UPPER(student_id)` |
| `name` | `VARCHAR(120)` | `NOT NULL` |
| `department_id` | `INTEGER` | `NOT NULL`, FK → `departments`, `ON DELETE RESTRICT` |
| `password_hash` | `VARCHAR(255)` | `NOT NULL` |
| `section` | `VARCHAR(1)` | Nullable; `CHECK (section IS NULL OR section IN ('A','B'))` |
| `is_active` | `BOOLEAN` | `NOT NULL DEFAULT TRUE` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT CURRENT_TIMESTAMP` |
| `graduated_at` | `TIMESTAMPTZ` | Nullable; set only when an administrator confirms graduation |
| `deidentified_at` | `TIMESTAMPTZ` | Nullable; legacy Phase 1 marker, never set by Phase 2 deletion |

New API input must match the institutional 10-character VTU-style USN format `^[0-9][A-Z]{2}[0-9]{2}[A-Z]{2}[0-9]{3}$` (for example `4UB26CS001`), after trimming whitespace and uppercasing. The database `CHECK` intentionally stays broader so legacy rows such as `ANONLEGACY001` remain readable and are never rewritten or deleted by the migration. `uq_students_usn_upper` enforces uniqueness across letter case at the database level; application checks also return a `409` conflict for duplicate registrations.

Deactivation is reversible; the row is never deleted by the ordinary student admin page. `section` is the student's class section. It is required for new registrations, but rows created before sections existed keep `NULL` until an administrator verifies and sets one. `NULL` is **never** treated as section `A`.

`graduated_at` is a separate, explicit administrator confirmation; it is never inferred from a semester number, a roster entry or a feedback period. Confirming graduation also archives the account (`is_active = FALSE`). Phase 2 permanent deletion removes the `students` row after clearing `feedback.student_id` and deleting roster rows and reset tokens, so no USN, name, recovery email or credential survives. Feedback ratings, comments and offering context remain without a student link. `deidentified_at` remains only so rows pseudonymised by Phase 1 stay readable and guarded.

### `admins`

| Column | Type | Constraints |
|--------|------|-------------|
| `admin_id` | `SERIAL` | Primary key |
| `name` | `VARCHAR(120)` | `NOT NULL` |
| `email` | `VARCHAR(160)` | `NOT NULL`, `UNIQUE` |
| `password_hash` | `VARCHAR(255)` | `NOT NULL` |
| `is_active` | `BOOLEAN` | `NOT NULL DEFAULT TRUE` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT CURRENT_TIMESTAMP` |

## 5.4 Teaching load

### `faculty_subject_selections`

A faculty member's own declaration that they teach a subject in a given year, semester and section.

| Column | Type | Constraints |
|--------|------|-------------|
| `selection_id` | `SERIAL` | Primary key |
| `faculty_id` | `INTEGER` | `NOT NULL`, FK → `faculty`, `ON DELETE CASCADE` |
| `subject_code` | `VARCHAR(20)` | `NOT NULL`, FK → `subjects`, `ON DELETE RESTRICT` |
| `academic_year` | `VARCHAR(9)` | `NOT NULL`, FK → `academic_years`, `ON DELETE RESTRICT` |
| `semester_number` | `INTEGER` | `NOT NULL`, FK → `semesters`, `ON DELETE RESTRICT` |
| `section` | `VARCHAR(1)` | Nullable; `CHECK (section IS NULL OR section IN ('A','B'))` |
| `is_active` | `BOOLEAN` | `NOT NULL DEFAULT TRUE` |
| `origin` | `VARCHAR(20)` | `NOT NULL DEFAULT 'faculty'` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT CURRENT_TIMESTAMP` |
| `updated_at` | `TIMESTAMPTZ` | Nullable |

The section belongs to the assignment, not the faculty account: the same faculty member can teach the same subject in both sections, or different subjects in different sections. Uniqueness is enforced on `(faculty_id, subject_code, academic_year, semester_number, COALESCE(section, ''))`, so one faculty member cannot create two active rows for the same subject/section while `NULL` rows (legacy assignments) never collide with a real section.

### `student_enrollments`

Administrator-maintained verified class roster. Only these rows count as eligible students for faculty completion tracking; registered students are never assumed to be enrolled.

| Column | Type | Constraints |
|--------|------|-------------|
| `enrollment_id` | `SERIAL` | Primary key |
| `student_id` | `VARCHAR(50)` | `NOT NULL`, FK → `students`, `ON DELETE CASCADE` |
| `subject_code` | `VARCHAR(20)` | `NOT NULL`, FK → `subjects`, `ON DELETE RESTRICT` |
| `academic_year` | `VARCHAR(9)` | `NOT NULL`, FK → `academic_years`, `ON DELETE RESTRICT` |
| `semester_number` | `INTEGER` | `NOT NULL`, FK → `semesters`, `ON DELETE RESTRICT` |
| `section` | `VARCHAR(1)` | Nullable; `CHECK (section IS NULL OR section IN ('A','B'))` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT CURRENT_TIMESTAMP` |

Unique on `(student_id, subject_code, academic_year, semester_number, COALESCE(section, ''))`. The row is a roster fact only: it holds no rating, comment, sentiment or feedback reference. Completion and pending-student lists count only roster rows whose section matches the offering; an unscoped (`NULL`) roster row does not authorize a sectioned offering.

### `completion_history`

Anonymous aggregate completion totals preserved when a student account is permanently deleted and when a faculty member is permanently deleted. Without this table, deleting a former student would also remove their roster row and reduce the historical eligible/submitted counts, changing past completion percentages. Without former-faculty ownership, deleting the faculty account would cascade the archive away and lose those historical percentages as well.

| Column | Type | Constraints |
|--------|------|-------------|
| `history_id` | `BIGSERIAL` | Primary key |
| `faculty_id` | `INTEGER` | Nullable; FK → `faculty`, `ON UPDATE CASCADE ON DELETE SET NULL` |
| `former_faculty_id` | `INTEGER` | Nullable; FK → `former_faculty`, `ON UPDATE CASCADE ON DELETE CASCADE` |
| `subject_code` | `VARCHAR(20)` | `NOT NULL`, FK → `subjects`, `ON DELETE RESTRICT` |
| `academic_year` | `VARCHAR(9)` | `NOT NULL`, FK → `academic_years`, `ON DELETE RESTRICT` |
| `semester_number` | `INTEGER` | `NOT NULL`, FK → `semesters`, `ON DELETE RESTRICT` |
| `section` | `VARCHAR(1)` | Nullable; `CHECK (section IS NULL OR section IN ('A','B'))` |
| `archived_eligible_count` | `INTEGER` | `NOT NULL DEFAULT 0`, `CHECK >= 0` |
| `archived_submitted_count` | `INTEGER` | `NOT NULL DEFAULT 0`, `CHECK >= 0` and `<= archived_eligible_count` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT CURRENT_TIMESTAMP` |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT CURRENT_TIMESTAMP` |
| — | — | Unique on `(faculty_id, subject_code, academic_year, semester_number, COALESCE(section, ''))` for live owners; partial unique on `(former_faculty_id, subject_code, academic_year, semester_number, COALESCE(section, ''))` where `former_faculty_id IS NOT NULL` |
| — | — | `CHECK ((faculty_id IS NOT NULL) <> (former_faculty_id IS NOT NULL))` — exactly one owner |

The table stores **only aggregate counts** for an offering scope. It has no student identifier, USN, name, recovery email or foreign key to `students`. The student-deletion transaction archives the counts before roster/feedback links are removed, and completion reads add the archived counts to the live roster counts. The faculty-deletion transaction first snapshots the remaining live roster totals, then re-points all of that faculty member's `completion_history` rows from `faculty_id` to the newly allocated `former_faculty` label rather than cascading them away. Historical completion percentages therefore remain intact under the stable label without retaining the deleted faculty identity or any student identity. A direct SQL `DELETE FROM faculty` that would orphan archived rows fails loudly through the `ON DELETE SET NULL` foreign key plus the exactly-one-owner check instead of silently discarding history.

### `subject_requests`

A faculty request to add a subject that is missing from the catalog.

| Column | Type | Constraints |
|--------|------|-------------|
| `request_id` | `SERIAL` | Primary key |
| `faculty_id` | `INTEGER` | `NOT NULL`, FK → `faculty`, `ON DELETE CASCADE` |
| `subject_code` | `VARCHAR(20)` | `NOT NULL`, `CHECK length(trim(...)) >= 2` |
| `subject_name` | `VARCHAR(180)` | `NOT NULL`, `CHECK length(trim(...)) >= 3` |
| `semester_number` | `INTEGER` | `NOT NULL`, FK → `semesters` |
| `status` | `VARCHAR(20)` | `NOT NULL DEFAULT 'pending'`; `CHECK IN ('pending','approved','rejected')` |
| `admin_note` | `VARCHAR(500)` | Nullable |
| `reviewed_by` | `INTEGER` | Nullable, FK → `admins`, `ON DELETE SET NULL` |
| `reviewed_at` | `TIMESTAMPTZ` | Nullable |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT CURRENT_TIMESTAMP` |

A partial unique index allows **one pending request per subject code** at a time.

### `course_offerings`

The join between a subject, an academic year, a semester and a faculty member. Feedback is attached to an offering, not directly to a subject.

| Column | Type | Constraints |
|--------|------|-------------|
| `offering_id` | `SERIAL` | Primary key |
| `academic_year` | `VARCHAR(9)` | `NOT NULL`, FK → `academic_years` |
| `semester_number` | `INTEGER` | `NOT NULL`, FK → `semesters` |
| `subject_code` | `VARCHAR(20)` | `NOT NULL`, FK → `subjects` |
| `faculty_id` | `INTEGER` | Nullable, FK → `faculty`, `ON DELETE SET NULL` |
| `former_faculty_id` | `INTEGER` | Nullable, FK → `former_faculty`, `ON DELETE SET NULL` |
| `section` | `VARCHAR(1)` | Nullable; `CHECK (section IS NULL OR section IN ('A','B'))` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT CURRENT_TIMESTAMP` |
| — | — | Unique on `(academic_year, semester_number, subject_code, COALESCE('faculty:' || faculty_id::text, 'former:' || former_faculty_id::text, 'legacy'), COALESCE(section, ''))` |

Offerings are created automatically when a faculty member makes an active selection, and removed only when they are no longer needed and have no feedback. The section is part of the offering identity: Section A and Section B are separate offerings even for the same subject and faculty member. Exactly one of `faculty_id` or `former_faculty_id` identifies the owner (`course_offerings_one_owner_check`); after permanent deletion `faculty_id` is `NULL` and the stable historical label is used. Because the ownership foreign keys use `ON DELETE SET NULL`, this check also makes a direct SQL deletion of a referenced faculty row fail instead of silently stranding offerings.

## 5.5 Feedback

### `feedback_periods`

| Column | Type | Constraints |
|--------|------|-------------|
| `academic_year` | `VARCHAR(9)` | `NOT NULL`, FK → `academic_years`, `ON DELETE CASCADE` |
| `semester_number` | `INTEGER` | `NOT NULL`, FK → `semesters` |
| `start_date` | `TIMESTAMPTZ` | `NOT NULL` |
| `end_date` | `TIMESTAMPTZ` | `NOT NULL` |
| — | — | Primary key `(academic_year, semester_number)`; `CHECK end_date > start_date` |

A period applies to every offering in that year and semester, across both sections. If no period exists, the offering is treated as closed.

### `feedback`

| Column | Type | Constraints |
|--------|------|-------------|
| `feedback_id` | `SERIAL` | Primary key |
| `student_id` | `VARCHAR(50)` | Nullable, FK → `students`, `ON DELETE SET NULL` |
| `offering_id` | `INTEGER` | `NOT NULL`, FK → `course_offerings`, `ON DELETE CASCADE` |
| `submitted_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT CURRENT_TIMESTAMP` |
| `updated_at` | `TIMESTAMPTZ` | Nullable |
| `comment` | `TEXT` | `NOT NULL`, `CHECK char_length BETWEEN 10 AND 1000` |
| — | — | `UNIQUE (student_id, offering_id)` for non-deleted accounts |

`student_id` exists **only** to enforce one submission per offering. It is never returned by faculty or analytics endpoints. Permanent student deletion sets it to `NULL` before removing the account, so historical feedback cannot be traced back to the person; `UNIQUE` permits multiple `NULL` values.

### `feedback_answer`

| Column | Type | Constraints |
|--------|------|-------------|
| `answer_id` | `SERIAL` | Primary key |
| `feedback_id` | `INTEGER` | `NOT NULL`, FK → `feedback`, `ON DELETE CASCADE` |
| `question_id` | `INTEGER` | `NOT NULL`, FK → `feedback_questions`, `ON DELETE RESTRICT` |
| `rating` | `INTEGER` | `NOT NULL`, `CHECK BETWEEN 1 AND 5` |
| — | — | `UNIQUE (feedback_id, question_id)` |

## 5.6 Operations

### `audit_logs`

| Column | Type | Constraints |
|--------|------|-------------|
| `log_id` | `BIGSERIAL` | Primary key |
| `actor_role` | `VARCHAR(20)` | `NOT NULL` |
| `actor_id` | `VARCHAR(50)` | `NOT NULL` |
| `action` | `VARCHAR(80)` | `NOT NULL` |
| `entity_type` | `VARCHAR(80)` | Nullable |
| `entity_id` | `VARCHAR(80)` | Nullable |
| `details` | `JSONB` | `NOT NULL DEFAULT '{}'` |
| `ip_address` | `VARCHAR(64)` | Nullable |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT CURRENT_TIMESTAMP` |

### `faculty_performance_reports`

One row per faculty member, academic year, semester and section. `"pending"` is represented by the absence of a row. The report body is an immutable JSON snapshot built from the same aggregation as the faculty dashboard, so a delivered document never changes afterwards.

| Column | Type | Constraints |
|--------|------|-------------|
| `report_id` | `BIGSERIAL` | Primary key |
| `faculty_id` | `INTEGER` | Nullable, FK → `faculty`, `ON DELETE SET NULL` |
| `former_faculty_id` | `INTEGER` | Nullable, FK → `former_faculty`, `ON DELETE SET NULL` |
| `academic_year` | `VARCHAR(9)` | `NOT NULL`, FK → `academic_years` |
| `semester_number` | `INTEGER` | `NOT NULL`, FK → `semesters` |
| `section` | `VARCHAR(1)` | Nullable; `CHECK (section IS NULL OR section IN ('A','B'))` |
| `status` | `VARCHAR(16)` | `NOT NULL DEFAULT 'generated'`, `CHECK IN ('generated','sent')` |
| `snapshot` | `JSONB` | `NOT NULL`; stored report body (verbatim comments and historical context may remain identifying after faculty deletion) |
| `generated_by` | `INTEGER` | FK → `admins`, `ON DELETE SET NULL` |
| `generated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT CURRENT_TIMESTAMP` |
| `sent_by` | `INTEGER` | FK → `admins`, `ON DELETE SET NULL` |
| `sent_at` | `TIMESTAMPTZ` | Required when `status = 'sent'` |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT CURRENT_TIMESTAMP` |
| — | — | Unique on `(COALESCE('faculty:' || faculty_id::text, 'former:' || former_faculty_id::text, 'legacy'), academic_year, semester_number, COALESCE(section, ''))` |

After faculty deletion the report keeps its academic scope but `faculty_id` becomes `NULL`, `former_faculty_id` points at the historical label, and the snapshot is rebuilt from safe fields: `faculty` becomes the label only (name/email/internal id/department removed), per-comment `submitted_at` and unknown fields are dropped, and malformed/non-object snapshots are replaced with a minimal safe object. Verbatim comments and historical subject/year/semester/section context remain, so complete anonymisation is not claimed. Sending a report for a deleted faculty member is refused. Exactly one of `faculty_id` or `former_faculty_id` must be set (`faculty_performance_reports_one_owner_check`), so a direct SQL faculty delete fails rather than leaving an ownerless, unsanitized report.

### `schema_migrations` (runtime)

Created by `backend/app/schema.py` (and migration 003) when runtime corrections run.

| Column | Type | Constraints |
|--------|------|-------------|
| `version` | `VARCHAR(80)` | Primary key |
| `applied_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT CURRENT_TIMESTAMP` |

## 5.7 Indexes

| Index | Table | Columns |
|-------|-------|---------|
| `idx_faculty_status` | `faculty` | `status` |
| `idx_students_active` | `students` | `is_active` |
| `idx_course_offerings_faculty` | `course_offerings` | `faculty_id` |
| `idx_course_offerings_former_faculty` | `course_offerings` | `former_faculty_id` |
| `idx_course_offerings_scope` | `course_offerings` | `academic_year, semester_number, subject_code` |
| `idx_course_offerings_section` | `course_offerings` | `section` |
| `idx_faculty_selections_faculty` | `faculty_subject_selections` | `faculty_id, is_active` |
| `idx_faculty_selections_scope` | `faculty_subject_selections` | `academic_year, semester_number, subject_code, is_active` |
| `idx_faculty_selections_section` | `faculty_subject_selections` | `section` |
| `idx_student_enrollments_scope` | `student_enrollments` | `subject_code, academic_year, semester_number` |
| `idx_student_enrollments_section` | `student_enrollments` | `section` |
| `idx_student_enrollments_student` | `student_enrollments` | `student_id` |
| `uq_completion_history_scope` | `completion_history` | unique on `faculty_id, subject_code, academic_year, semester_number, COALESCE(section, '')` |
| `uq_completion_history_former_scope` | `completion_history` | partial unique on `former_faculty_id, subject_code, academic_year, semester_number, COALESCE(section, '')` where `former_faculty_id IS NOT NULL` |
| `idx_completion_history_faculty` | `completion_history` | `faculty_id` |
| `idx_completion_history_former_faculty` | `completion_history` | `former_faculty_id` |
| `idx_students_section` | `students` | `section` |
| `idx_subject_requests_pending_code` | `subject_requests` | unique on `subject_code` where `status='pending'` |
| `idx_subject_requests_faculty` | `subject_requests` | `faculty_id, created_at DESC` |
| `idx_subject_requests_status` | `subject_requests` | `status, created_at DESC` |
| `idx_feedback_offering` | `feedback` | `offering_id` |
| `idx_feedback_student` | `feedback` | `student_id` |
| `idx_feedback_answers_question` | `feedback_answer` | `question_id` |
| `idx_feedback_period_dates` | `feedback_periods` | `start_date, end_date` |
| `idx_audit_logs_created` | `audit_logs` | `created_at DESC` |
| `idx_audit_cleanup_finished` | `audit_cleanup_runs` | `finished_at DESC` |
| `idx_fpr_scope` | `faculty_performance_reports` | `academic_year, semester_number, status` |
| `idx_fpr_faculty` | `faculty_performance_reports` | `faculty_id, sent_at DESC` |
| `idx_fpr_former_faculty` | `faculty_performance_reports` | `former_faculty_id` |

## 5.8 Relationship rules that matter

- **No offering without an active selection for students.** A student only sees an offering when the faculty member has an active `faculty_subject_selections` row matching the subject, year, semester **and the student's section**, **and** the faculty account is `approved`. Cross-section submissions are rejected by the API even if the request is sent directly.
- **A section belongs to an assignment, not a faculty account.** The same faculty member may have two assignments for one subject (Section A and Section B), or different subjects in different sections.
- **Feedback is preserved.** Removing a faculty selection deactivates it. The offering is deleted only if it has no feedback; otherwise it remains for historical reporting.
- **Permanent deletion is not a cascade shortcut.** Deleting a student explicitly clears `feedback.student_id`, removes roster/reset-token rows and then deletes the account; feedback is not deleted. Deleting a faculty member snapshots completion totals, re-points offerings, reports and `completion_history` rows at a `former_faculty` label before removing the account and personal child rows. A direct SQL faculty delete fails loudly if it would orphan an archived completion row.
- **Deleting a question is restricted** if answers reference it.
- **Approving a subject request only adds the subject to the catalog.** It does not create a selection or offering.
- **Completion eligibility comes only from `student_enrollments`.** An empty roster makes completion explicitly unavailable; removing a roster row never deletes feedback. Permanent student deletion archives anonymous aggregate counts in `completion_history` first, so past completion percentages do not change and no student identity is retained to preserve them. Permanent faculty deletion re-points those aggregate rows to the stable `former_faculty` label and snapshots the remaining live roster totals, so historical percentages stay accurate without deleted faculty or student identity.

## 5.9 Related documents

- [06 — Migrations and Seeding](./06-migrations-and-seeding.md)
- [12 — Subject Selection and Requests](./12-subject-selection-and-requests.md)
- [13 — Feedback Lifecycle](./13-feedback-lifecycle.md)

---

**Next:** [06 — Migrations and Seeding →](./06-migrations-and-seeding.md)
