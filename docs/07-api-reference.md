# 07 — API Reference

> **FacultyInsight** · Documentation set · [Back to index](../README.md#documentation-index)

All application endpoints are served under the base path **`/api`**. Authentication uses a Bearer JWT:

```http
Authorization: Bearer <token>
```

The interactive OpenAPI docs (`/docs`, `/redoc`, `/openapi.json`) are available in local development only (`APP_ENV=development`, the default when unset). They are disabled with HTTP `404` for every other environment, and the backend fails closed on managed Vercel runtimes (`VERCEL_ENV=production`/`preview`, or `VERCEL=1` without an explicit development `VERCEL_ENV`).

## 7.1 Conventions

| Item | Value |
|------|-------|
| Base URL (local) | `http://localhost:8000/api` |
| Base URL (production) | `https://faculty-feedback-system-blush.vercel.app/api` |
| Content type | `application/json` (reports return `text/csv` or `application/pdf`) |
| Auth header | `Authorization: Bearer <JWT>` |
| Token lifetime | 30 minutes by default |
| Validation error | `422` with `detail` and a field-level `errors` array |
| Unauthorized | `401` |
| Forbidden (wrong role) | `403` |
| Not found | `404` |
| Conflict (duplicate/constraint) | `409` |
| Rate limited | `429` |

Role columns below use: **Public** (no token), **Any** (any signed-in user), **Student**, **Faculty**, **Admin**.

## 7.2 Health

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `GET` | `/health` | Public | Liveness probe |
| `GET` | `/health/db` | Public | Checks `SELECT 1` against the database |

```json
GET /health
{ "status": "ok", "service": "facultyinsight-api", "version": "1.0.0" }
```

## 7.3 Authentication — `/api/auth`

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `GET` | `/setup-status` | Public | Whether first-run admin setup is still available |
| `POST` | `/admin/setup` | Public | Create the first administrator (only if none exists) |
| `POST` | `/admin/login` | Public | Administrator login |
| `POST` | `/faculty/register` | Public | Faculty self-registration (`pending`) |
| `POST` | `/faculty/login` | Public | Faculty login (approved accounts only) |
| `POST` | `/student/register` | Public | Student registration |
| `POST` | `/student/login` | Public | Student login |
| `GET` | `/me` | Any | Current user profile |
| `POST` | `/change-password` | Any | Change own password |
| `POST` | `/admins` | Admin | Create another administrator |

### `POST /auth/student/register`

```json
{
  "student_id": "1RV21CS001",
  "name": "Asha Rao",
  "department_id": 1,
  "section": "A",
  "password": "StrongPass1",
  "confirm_password": "StrongPass1"
}
```

`student_id` (USN) is trimmed, uppercased and validated against `^[0-9][A-Z]{2}[0-9]{2}[A-Z]{2}[0-9]{3}$` (10 characters, for example `4UB26CS001`). Empty input returns `"USN is required."`; malformed input returns `"USN must be 10 characters in the format 4UB26CS001 (1 digit, 2 letters, 2 digits, 2 letters, 3 digits)."`. Duplicate USNs, including case variants, return `409`. The same validation applies to student login, admin student creation, enrollment/bulk enrollment and student password-reset requests.

`section` is required for new registrations and must be `"A"` or `"B"`. Student sign-in never accepts a section: the stored value is always read from the database.

Response `201`:

```json
{ "message": "Student account created. You can sign in now." }
```

### `POST /auth/faculty/register`

```json
{
  "name": "Dr. Meera Iyer",
  "email": "meera.iyer@college.edu",
  "department_id": 1,
  "password": "StrongPass1",
  "confirm_password": "StrongPass1"
}
```

Response `201` with a message explaining that an administrator must approve the account.

### `POST /auth/{role}/login`

`role` is `admin`, `faculty` or `student`. Student login uses `student_id`; faculty and admin login use `email`.

```json
// student
{ "student_id": "1RV21CS001", "password": "StrongPass1" }

// faculty / admin
{ "email": "meera.iyer@college.edu", "password": "StrongPass1" }
```

Response `200`:

```json
{
  "access_token": "<jwt>",
  "token_type": "bearer",
  "expires_at": "2026-01-01T12:30:00+00:00",
  "user": {
    "id": "1",
    "role": "faculty",
    "name": "Dr. Meera Iyer",
    "email": "meera.iyer@college.edu",
    "department_id": 1,
    "status": "approved"
  }
}
```

### `GET /auth/me`

Returns the current principal. Shape matches the `user` object above.

### `POST /auth/change-password`

```json
{
  "current_password": "StrongPass1",
  "new_password": "StrongerPass2",
  "confirm_password": "StrongerPass2"
}
```

## 7.4 Catalog — `/api/catalog`

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `GET` | `/public/departments` | Public | Department list for registration |
| `GET` | `/departments` | Any | All departments |
| `POST` | `/departments` | Admin | Create department |
| `PUT` | `/departments/{id}` | Admin | Update department |
| `DELETE` | `/departments/{id}` | Admin | Delete department (409 if referenced) |
| `GET` | `/semesters` | Any | Semester numbers 1–8 |
| `GET` | `/academic-years` | Any | Academic years |
| `POST` | `/academic-years` | Admin | Add academic year (`YYYY-YY`) |
| `DELETE` | `/academic-years/{year}` | Admin | Delete academic year (409 if referenced) |
| `GET` | `/subjects` | Any | Subjects (optional `semester_number`, `search`) |
| `POST` | `/subjects` | Admin | Create subject |
| `PUT` | `/subjects/{code}` | Admin | Update subject |
| `DELETE` | `/subjects/{code}` | Admin | Delete subject (409 if used) |
| `GET` | `/course-offerings` | Any | Read-only offerings list with filters |
| `GET` | `/feedback-questions` | Any | Active questions; admins may pass `include_inactive=true` |
| `POST` | `/feedback-questions` | Admin | Create question |
| `PUT` | `/feedback-questions/{id}` | Admin | Update question |
| `DELETE` | `/feedback-questions/{id}` | Admin | Delete question (409 if answered) |
| `GET` | `/feedback-periods` | Any | Feedback periods |
| `PUT` | `/feedback-periods` | Admin | Create or update a period |
| `DELETE` | `/feedback-periods/{year}/{semester}` | Admin | Delete a period |
| `POST` | `/bootstrap` | Admin | Idempotently insert base reference data |

### Examples

```json
POST /api/catalog/subjects
{ "subject_code": "CS501", "subject_name": "Machine Learning", "semester_number": 5 }
```

```json
PUT /api/catalog/feedback-periods
{
  "academic_year": "2025-26",
  "semester_number": 5,
  "start_date": "2026-01-10T00:00:00Z",
  "end_date": "2026-01-25T23:59:59Z"
}
```

`GET /catalog/course-offerings` accepts `academic_year`, `semester_number`, `subject_code`, `faculty_id`, `page` and `page_size` (max 100).

## 7.5 Student — `/api/students/me`

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `GET` | `/profile` | Student | Own profile |
| `GET` | `/dashboard` | Student | Offerings and submission status |
| `GET` | `/feedback/{offering_id}` | Student | Feedback form data for an offering |
| `POST` | `/feedback` | Student | Submit feedback |
| `PUT` | `/feedback/{feedback_id}` | Student | Edit feedback while the period is open |
| `GET` | `/feedback/{feedback_id}/submission` | Student | Read an existing submission |
| `POST` | `/change-password` | Student | Change own password |

### `GET /students/me/dashboard`

Query: `academic_year`, `semester_number`.

```json
{
  "student": { "student_id": "1RV21CS001", "name": "Asha Rao", "section": "A" },
  "filter_options": {
    "academic_years": ["2025-26", "2026-27"],
    "semesters": [1, 2, 3, 4, 5, 6, 7, 8],
    "periods": [
      { "semester_number": 5, "start_date": "...", "end_date": "...", "is_open": true }
    ]
  },
  "selected": { "academic_year": "2025-26", "semester_number": 5 },
  "offerings": [
    {
      "offering_id": 12,
      "subject_code": "CS501",
      "subject_name": "Machine Learning",
      "faculty_name": "Dr. Meera Iyer",
      "section": "A",
      "status": "pending",
      "feedback_id": null,
      "period_open": true
    }
  ],
  "summary": { "submitted": 0, "pending": 1, "closed": 0, "total": 1 }
}
```

### `POST /students/me/feedback`

```json
{
  "offering_id": 12,
  "ratings": [
    { "question_id": 1, "rating": 5 },
    { "question_id": 2, "rating": 4 },
    { "question_id": 3, "rating": 4 },
    { "question_id": 4, "rating": 5 },
    { "question_id": 5, "rating": 4 }
  ],
  "comment": "Clear explanations and useful lab examples throughout the semester."
}
```

Rules enforced by the server:

- the offering must be visible to the student (active selection for the student's section + approved faculty);
- the feedback period must be open;
- when a verified roster exists for the scope, the student must be on that section's roster;
- the request's offering section must match the student's section; a cross-section request is rejected even if sent directly;
- every active question must be rated exactly once, 1–5;
- the comment must be 10–1000 characters;
- one submission per `(student, offering)`.

## 7.6 Faculty — `/api/faculty/me`

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `GET` | `/profile` | Faculty | Own profile |
| `GET` | `/dashboard` | Faculty | Ratings, distribution, insights |
| `GET` | `/comments` | Faculty | Comments (no student identifiers; verbatim text may mention a person) |
| `GET` | `/trends` | Faculty | Trend series |
| `GET` | `/offerings` | Faculty | Own offerings |
| `GET` | `/filter-options` | Faculty | Available filters |
| `GET` | `/sentiment` | Faculty | Sentiment breakdown |
| `GET` | `/selections` | Faculty | Own teaching selections |
| `GET` | `/completion` | Faculty | Own subject completion counts and pending students |
| `POST` | `/selections` | Faculty | Add a selection |
| `PUT` | `/selections/{id}` | Faculty | Edit a selection |
| `DELETE` | `/selections/{id}` | Faculty | Deactivate a selection |
| `GET` | `/subject-requests` | Faculty | Own subject requests |
| `POST` | `/subject-requests` | Faculty | Request a new subject |

### `GET /faculty/me/completion`

Requires `subject_code`, `academic_year` (`YYYY-YY`) and `semester_number`, plus optional `section` (`A`/`B`). Faculty ownership comes from the JWT and an active selection; the endpoint never accepts a faculty ID. The result counts only roster rows whose section matches the offering. It returns aggregate counts, the feedback period, the section and pending students only. There are no ratings, comments or feedback IDs. An empty verified roster returns `roster_available: false`; a scope the faculty member does not teach returns `404`.

### `POST /faculty/me/selections`

```json
{ "subject_code": "CS501", "academic_year": "2025-26", "semester_number": 5, "section": "A" }
```

`section` should be `"A"` or `"B"`. Omitting it is accepted for idle retries and matches an existing assignment for the same subject/year/semester, but a new sectioned assignment should always name its section. Creating a selection also creates the matching `course_offerings` row if needed.

### `DELETE /faculty/me/selections/{id}`

Deactivates the selection. If the linked offering has no feedback it is removed; otherwise it is kept for history. Editing a selection that already has feedback returns `409`.

### `POST /faculty/me/subject-requests`

```json
{ "subject_code": "CS599", "subject_name": "Applied Deep Learning", "semester_number": 6 }
```

## 7.7 Administrator — `/api/admin`

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `GET` | `/dashboard` | Admin | Department overview |
| `GET` | `/faculty` | Admin | List/search faculty |
| `POST` | `/faculty` | Admin | Create faculty account |
| `PATCH` | `/faculty/{id}/status` | Admin | Approve/reject/deactivate |
| `GET` | `/students` | Admin | List/search students |
| `POST` | `/students` | Admin | Create student (section required) |
| `PATCH` | `/students/{id}` | Admin | Edit student details and section |
| `PATCH` | `/students/{id}/status` | Admin | Activate/deactivate |
| `GET` | `/students/{id}` | Admin | Student submission metadata (no feedback text/ratings) |
| `GET` | `/faculty-selections` | Admin | List active faculty/subject/section assignments |
| `POST` | `/faculty-selections` | Admin | Create an assignment (section required) |
| `PATCH` | `/faculty-selections/{id}` | Admin | Edit subject/year/semester/section |
| `PATCH` | `/faculty-selections/{id}/section` | Admin | Correct the section in place |
| `DELETE` | `/faculty-selections/{id}` | Admin | Deactivate an assignment |
| `GET` | `/enrollments` | Admin | Verified roster for one subject/year/semester/section |
| `POST` | `/enrollments` | Admin | Add one active student to a roster |
| `POST` | `/enrollments/bulk` | Admin | Add up to 500 USNs, reporting unknown/archived/duplicates/mismatches |
| `DELETE` | `/enrollments/{id}` | Admin | Remove a roster row without touching feedback |
| `GET` | `/analytics/faculty/{id}` | Admin | Analytics for one faculty |
| `GET` | `/analytics/faculty-comparison` | Admin | Compare faculty |
| `GET` | `/subject-requests` | Admin | Pending/all requests |
| `PATCH` | `/subject-requests/{id}` | Admin | Approve or reject |
| `GET` | `/admins` | Admin | List administrators |
| `PATCH` | `/admins/{id}/status` | Admin | Activate/deactivate admin |
| `GET` | `/audit-logs` | Admin | Recent audit entries |

### `PATCH /admin/faculty/{id}/status`

```json
{ "status": "approved" }
```

Allowed values: `approved`, `rejected`, `inactive`.

### `PATCH /admin/subject-requests/{id}`

```json
{ "status": "approved", "admin_note": "Added to the semester 6 catalog." }
```

Approval adds the subject to `subjects`. It does **not** create a selection or offering for the requesting faculty member.

### Roster and assignment endpoints

Roster endpoints require `subject_code`, `academic_year` and `semester_number`; `section` is optional on the query. When a section is supplied, only that section's rows are returned. Adding a student with an omitted section falls back to that student's own verified section; an explicit section that differs from the student's section is rejected (`400`) or reported in `section_mismatch` for bulk adds. The subject must exist in the catalog and belong to that semester, the academic year must exist, and only active student accounts can be added. Adds are idempotent, are written to the audit log, and never create feedback. Removing a roster entry does not delete feedback already submitted by that student.

Faculty assignment endpoints require a valid section for creation. Omitting `section` on create returns `400`; an empty or invalid value returns `422`. A duplicate active assignment returns `409`. Editing the subject/year/semester of an assignment that already has feedback returns `409`; use `PATCH /faculty-selections/{id}/section` to correct only the section in place. All writes are audited.

```json
// POST /admin/faculty-selections
{
  "faculty_id": 7,
  "subject_code": "CS501",
  "academic_year": "2025-26",
  "semester_number": 5,
  "section": "B"
}
```

### Data lifecycle — `/api/admin/lifecycle`

All endpoints require an administrator token. `DELETE` here means **permanent deletion**, not de-identification: the person's account and personal child rows are removed while historical feedback, ratings, comments, subject/year/semester context and stored faculty reports are preserved (with verbatim comments and historical context that may still be identifying).

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/students/candidates` | List students; `search`, `scope=all\|graduated\|deidentified` (the last is legacy Phase 1 only), `page`, `page_size` |
| `POST` | `/students/{usn}/graduation` | Confirm graduation and archive the account |
| `DELETE` | `/students/{usn}/graduation` | Revoke the graduation confirmation |
| `GET` | `/students/{usn}/impact` | Preview counts, blockers and lifecycle history |
| `GET` | `/students/{usn}/export` | Download a JSON export and record its `export_id` |
| `DELETE` | `/students/{usn}` | Permanently delete the student's account and personal rows; refuses legacy Phase 1 rows with `409` |
| `GET` | `/faculty/candidates` | List faculty; `search`, `scope=all\|departed\|deidentified` (the last is legacy Phase 1 only) |
| `POST` | `/faculty/{id}/departure` | Confirm departure and set the account inactive |
| `DELETE` | `/faculty/{id}/departure` | Revoke the departure confirmation |
| `GET` | `/faculty/{id}/impact` | Preview counts, blockers, next `former_faculty_label` and lifecycle history |
| `GET` | `/faculty/{id}/export` | Download a JSON export (including anonymous `completion_history` aggregates) and record its `export_id` |
| `DELETE` | `/faculty/{id}` | Permanently delete the faculty member; history moves to a stable label; refuses legacy Phase 1 rows with `409` |
| `GET` | `/legacy/preview` | Read-only inventory of legacy Phase 1 rows with remaining personal fields, dependencies and blockers |
| `DELETE` | `/legacy/students/{usn}` | Explicit legacy Phase 1 student cleanup (export, typed confirmation and dependency acknowledgement required) |
| `DELETE` | `/legacy/faculty/{id}` | Explicit legacy Phase 1 faculty cleanup (export, typed confirmation and dependency acknowledgement required) |
| `GET` | `/history` | Recent non-identifying deletion records (`{"items": [...]}`) |

The `POST` and revoke endpoints take a reason:

```json
{ "reason": "Completed semester 8 in 2025-26." }
```

Permanent deletion requires a recent export by the same administrator and an explicit typed confirmation:

```json
// DELETE /admin/lifecycle/students/4UB26CS001
{
  "export_id": "5f1c…",
  "confirmation": "4UB26CS001",
  "reason": "Graduated and requested removal of personal data.",
  "acknowledge_history": true
}
```

`confirmation` must repeat the current USN (student) or email (faculty). `export_id` must match a `lifecycle.export` audit entry for the same entity and actor within 30 minutes; otherwise the API returns `409`. Graduation/departure must already be confirmed, the account must be inactive/archived, and the entity cannot be on a roster/offering for a currently open feedback period.

The transaction locks the account and related rows, preserves required history, clears identifying references, deletes the personal rows, verifies foreign-key integrity and writes one non-identifying audit record. Any failure rolls the whole operation back. A student deletion clears `feedback.student_id`, deletes roster and reset-token rows and then deletes the `students` row. A faculty deletion allocates `Former Faculty Member NNN`, snapshots remaining live roster completion totals, re-points offerings, reports and `completion_history` rows to the label, scrubs stored report snapshots of name/email/internal id, deletes selections, subject requests, reset tokens and the `faculty` row. Architectural completion history therefore survives later faculty deletion with exact percentages and no deleted faculty or student identity. Export bundles include the faculty member's `completion_history` aggregates; they contain no student identifiers and are not stored by the server.

Audit actions are `student.graduation_confirm`, `faculty.departure_confirm`, `lifecycle.export`, `student.delete` and `faculty.delete`, plus the revoke actions. Audit scrubbing deletes rows bound to the person by actor/entity or exact structured identifier fields (never by substring match on free-text details), preserves unrelated audit history, and redacts known identifiers from the free-text deletion reason. The deletion record is written against a random deletion id or the historical label and redacts known USN/name/email/internal-id tokens from its reason; it does not claim that arbitrary unrelated text typed into the reason is sanitized. Historical comments are preserved verbatim and may still contain a name, USN or email written by the student; former-faculty report snapshots drop per-comment timestamps and faculty/department metadata but keep verbatim comments and historical context. That residual risk is documented in [20 — Known Limitations](./20-known-limitations.md).

#### Legacy Phase 1 cleanup

Normal permanent deletion refuses rows where `deidentified_at IS NOT NULL` with `409` so legacy pseudonymised records cannot be deleted accidentally. `GET /admin/lifecycle/legacy/preview` is strictly read-only and returns each row's remaining personal fields, dependency counts (feedback, answers, enrollments/offerings, selections, subject requests, reports, reset tokens, linked audit rows), open-period blockers and a preservation notice. The explicit cleanup routes accept the same `export_id`/`confirmation`/`reason`/`acknowledge_history` payload as normal deletion plus `acknowledge_dependencies: true`:

```json
// DELETE /admin/lifecycle/legacy/students/4UB26CS001
{
  "export_id": "5f1c…",
  "confirmation": "4UB26CS001",
  "reason": "Reviewed the legacy preview and exported the record.",
  "acknowledge_history": true,
  "acknowledge_dependencies": true
}
```

The export remains the reversible backup of identifying metadata; database cleanup itself cannot be undone. Nothing is deleted automatically, and open feedback periods continue to block cleanup. Faculty cleanup allocates a new `Former Faculty Member NNN` label and rebuilds the report snapshots exactly like Phase 2 deletion.

## 7.8 Analytics — `/api/analytics`

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `GET` | `/faculty/me` | Faculty | Own analytics |
| `GET` | `/faculty/me/comparison` | Faculty | Own performance across their offerings |
| `GET` | `/admin` | Admin | Department analytics |
| `GET` | `/admin/faculty/{id}` | Admin | One live faculty member's analytics |
| `GET` | `/admin/former-faculty/{former_faculty_id}` | Admin | Historical analytics for a deleted faculty member under its stable label |
| `GET` | `/admin/faculty-comparison` | Admin | Department faculty comparison |

Common filters: `academic_year`, `semester_number`, `subject_code` and `section`. `/analytics/admin` accepts either `faculty_id` (live faculty) or `former_faculty_id` (historical label), never both; sending both returns `400`. Former-faculty filters return only historical rows, with `faculty_id: null`, `is_former: true`, `email: null` and the stable label as `name`. `filters.former_faculty_label` echoes the label, and the filter options include former-faculty entries for dashboard selection. Deleted identity fields are never returned. Both live and former faculty admin detail responses include a `completion_history` array of preserved anonymous aggregates (`subject_code`, `academic_year`, `semester_number`, `section`, `eligible_count`, `submitted_count`, `completion_percentage`) with no student identifiers.

`GET /analytics/faculty/me/comparison` accepts only `subject_code`. `GET /analytics/admin/faculty-comparison` **requires** `subject_code` and also accepts `academic_year` and `semester_number`.

Analytics are computed from real feedback rows. See [14 — Analytics and AI](./14-analytics-and-ai.md) for the methodology.

## 7.9 AI / NLP — `/api/ml`

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `GET` | `/model-info` | Any | Active engine and metadata |
| `POST` | `/sentiment` | Any | Classify up to 50 texts |
| `GET` | `/insights` | Faculty | Own insights bundle |

### `POST /ml/sentiment`

```json
{ "texts": [ { "text": "Very clear explanations." }, { "text": "The pace was too fast." } ] }
```

Response:

```json
{
  "method": "lexicon-v1",
  "results": [
    { "text": "Very clear explanations.", "label": "positive", "score": 0.6 },
    { "text": "The pace was too fast.", "label": "negative", "score": -0.4 }
  ]
}
```

Exact scores depend on the lexicon. The engine is deterministic and explainable.

## 7.10 Reports — `/api/reports`

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `GET` | `/faculty/me` | Faculty | Own report (`format=csv` or `pdf`) |
| `GET` | `/faculty/me/completion` | Faculty | Section-aware pending-student PDF or CSV for one owned subject and period |
| `GET` | `/faculty/me/pending-students` | Faculty | Section-aware pending students for one owned subject, name and student ID only |
| `GET` | `/admin` | Admin | Department report (`format=csv` or `pdf`) |
| `GET` | `/admin/faculty-performance` | Admin | Faculty list in a scope with `pending`/`generated`/`sent` status |
| `POST` | `/admin/faculty-performance/generate` | Admin | Generate or refresh one faculty member's report |
| `GET` | `/admin/faculty-performance/{report_id}` | Admin | Report snapshot and delivery metadata |
| `GET` | `/admin/faculty-performance/{report_id}/pdf` | Admin | Report PDF |
| `POST` | `/admin/faculty-performance/{report_id}/send` | Admin | Publish the report to its faculty member |
| `GET` | `/faculty/me/performance-reports` | Faculty | Reports an administrator has sent to the caller |
| `GET` | `/faculty/me/performance-reports/{report_id}` | Faculty | Own sent report snapshot |
| `GET` | `/faculty/me/performance-reports/{report_id}/pdf` | Faculty | Own sent report PDF |

Both performance reports return a file download with `Content-Disposition`. Filters: `academic_year`, `semester_number`, `subject_code`; the admin report also accepts `faculty_id` or `former_faculty_id` (never both) and labels a deleted faculty member's report `Former faculty: Former Faculty Member NNN`.

The `/admin/faculty-performance` endpoints take `academic_year`, `semester_number` and optional `section` and operate on **one faculty member at a time**. `POST .../generate` accepts `{faculty_id, academic_year, semester_number, section}`. A report starts as `generated` and stays invisible to faculty until `POST .../send` marks it `sent`; a sent report is immutable and generating it again returns `409`. Faculty endpoints are scoped to the authenticated account and return only sent reports, so an unsent or another faculty member's report responds `404`. Reports are keyed by faculty, year, semester and section: a faculty member teaching both sections has two independent reports.

The completion report accepts `format=pdf` or `format=csv` plus the scope parameters (`subject_code`, `academic_year`, `semester_number`, optional `section`). It returns `409` when no verified roster exists and `404` when the faculty member does not teach the scope. Its pending table contains USN, student name and department; the CSV also includes serial number, semester and subject. It never contains ratings, comments or internal feedback identifiers. Completion counts include anonymous aggregate history archived when former students were permanently deleted, so past percentages do not change and no student identity is retained for that purpose. When the faculty member is permanently deleted those aggregates are preserved under the stable former-faculty label instead of cascading away.

The pending-students endpoints use the same verified roster and ownership checks but return only `student_id` and `name` for each pending student. `GET /faculty/me/pending-students` responds `404` when the caller does not teach the subject, and reports `roster_available: false` when no roster exists. `GET /reports/faculty/me/pending-students` returns `409` when no roster exists or when every registered student has already submitted; it never produces an empty PDF. Pass optional `section` to both to scope the list.

## 7.11 Error shapes

Validation error (`422`):

```json
{
  "detail": "Please check the submitted values.",
  "errors": [ { "field": "comment", "message": "String should have at least 10 characters" } ]
}
```

Generic error (`4xx`/`5xx`):

```json
{ "detail": "A human-readable message." }
```

Unexpected failures return a generic message; the stack trace is written to server logs only.

## 7.12 Related documents

- [08 — Authentication and Authorization](./08-authentication-and-authorization.md)
- [13 — Feedback Lifecycle](./13-feedback-lifecycle.md)
- [14 — Analytics and AI](./14-analytics-and-ai.md)

---

**Next:** [08 — Authentication and Authorization →](./08-authentication-and-authorization.md)
