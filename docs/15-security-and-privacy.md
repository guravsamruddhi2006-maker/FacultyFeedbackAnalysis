# 15 — Security and Privacy

> **FacultyInsight** · Documentation set · [Back to index](../README.md#documentation-index)

This page describes the protections that are actually implemented. It separates what the code enforces from operational practices the operator must follow.

## 15.1 Threat model (practical)

| Threat | Mitigation |
|--------|-----------|
| Credential theft | bcrypt hashing; short-lived JWTs; rate-limited login |
| Privilege escalation | Server-side role guards on every protected route |
| Student identity leak | Reporting queries never select `student_id` |
| SQL injection | Parameterised queries everywhere |
| Cross-site request forgery | Bearer tokens in headers, not cookies |
| Cross-origin abuse | Explicit CORS allow-list |
| Brute force | In-process login rate limiter |
| Data loss | Additive migrations; backups; no destructive rollbacks |
| Irreversible identity removal | Two-step confirmation, mandatory export, typed identifier, audited transaction |
| Secret leakage | `.env` ignored; placeholders in examples |
| Error-based information leak | Generic error bodies; details only in logs |

## 15.2 Authentication controls

- Passwords hashed with **bcrypt** (`bcrypt==5.0.0`), never stored or logged in plaintext.
- Password strength enforced server-side: minimum 8 characters, at least one letter and one number.
- JWT signed with **HS256**; secret from `JWT_SECRET_KEY`.
- Token lifetime **30 minutes** by default (`ACCESS_TOKEN_MINUTES`).
- Startup validation requires a secret of at least **16 characters** and rejects placeholders such as `change-me` in production.
- Account state is re-checked on every request, so deactivation takes effect immediately.

## 15.3 Authorization controls

- Role dependencies: `student_required`, `faculty_required`, `admin_required`.
- `faculty_id` and `student_id` always come from the token, never from the request body.
- Faculty dashboards, comments and reports are scoped to the caller.
- Admin-only routes are grouped under `/api/admin` and `/api/catalog` writes.
- The setup endpoint is public and available only while no administrator exists. Never leave an admin-less production deployment publicly reachable; use the protected first-admin procedure in [17 — Deployment §17.7](./17-deployment.md#177-first-production-administrator).

## 15.4 Input validation

- Pydantic models validate every request body:
  - USN format `^[0-9][A-Z]{2}[0-9]{2}[A-Z]{2}[0-9]{3}$` after trimming and uppercasing (10 characters, for example `4UB26CS001`); the database `CHECK` remains broader (`^[A-Za-z0-9]{6,50}$`) only so historic pseudonymised rows stay readable;
  - case-insensitive USN uniqueness via the database expression index `uq_students_usn_upper` on `UPPER(student_id)`;
  - email format;
  - comment 10–1000 characters;
  - ratings 1–5;
  - semester 1–8;
  - academic year `YYYY-YY`.
- Database constraints duplicate the critical rules, so bad data cannot slip in through another path.
- Validation failures return `422` with field-level messages, not stack traces.

## 15.5 SQL safety

- All queries use psycopg parameter binding (`%s`), never string interpolation of user input.
- Dynamic filter clauses are built from a fixed allow-list of columns.
- Identifiers are never taken from user input.

## 15.6 Rate limiting

- Applies to student, faculty and admin login.
- Default: 12 attempts per 300 seconds (`LOGIN_RATE_LIMIT`, `LOGIN_RATE_WINDOW_SECONDS`).
- Exceeding the limit returns `429`.
- **Limitation:** the counter is per process and in memory. On serverless hosting it is per warm instance, not global. It slows brute force but is not a distributed defence.

## 15.7 Browser and transport security

`SecurityHeadersMiddleware` adds:

| Header | Value / purpose |
|--------|-----------------|
| `X-Content-Type-Options` | `nosniff` |
| `X-Frame-Options` | `DENY` (clickjacking) |
| `Referrer-Policy` | `strict-origin-when-cross-origin` |
| `Permissions-Policy` | Disables camera, microphone and geolocation |
| `Cache-Control` | `no-store` by default |
| `Strict-Transport-Security` | `max-age=31536000; includeSubDomains` (production only) |
| `X-Request-ID` | Request correlation |

CORS:

- explicit origin allow-list from `CORS_ORIGINS`;
- `allow_credentials=False` (no cookies);
- limited methods and headers.

Production:

- HTTPS terminated by Vercel;
- `/docs`, `/redoc` and `/openapi.json` are enabled only when the effective `APP_ENV` is exactly `development` (normalised for case/whitespace; unset or blank defaults to development locally). Every other environment returns `404`; deployed Vercel runtimes fail closed (`VERCEL_ENV=production`/`preview`, or `VERCEL=1` without an explicit development `VERCEL_ENV`). The root JSON health response omits its `docs` link whenever docs are disabled.

## 15.8 Error handling

- `psycopg.OperationalError` → `503` with a friendly message.
- Any unhandled exception → `500` with a generic message.
- Stack traces and database details go to server logs only.
- Request IDs let an operator correlate a user report with a log line.

## 15.9 Audit logging

`audit_logs` records:

| Field | Content |
|-------|---------|
| `actor_role`, `actor_id` | Who did it |
| `action` | What happened (for example `faculty.status.update`) |
| `entity_type`, `entity_id` | What it affected |
| `details` | JSON context |
| `ip_address` | Client IP |
| `created_at` | Timestamp |

Audited actions include account creation and status changes, catalog changes, subject-request review and other administrative writes.

Audit rows are written inside the same transaction as the action where possible, so a failed action does not leave a misleading log.

## 15.10 Privacy and data minimisation

### What is stored

| Data | Why |
|------|-----|
| Student USN, name, department, password hash | Account and access |
| Faculty name, email, department, password hash | Account and access |
| Admin name, email, password hash | Account and access |
| Feedback ratings and comment | The product's purpose |
| `feedback.student_id` | Enforce one submission per offering while the account exists; set to `NULL` on permanent deletion |
| Graduation/departure and legacy de-identification timestamps | Record administrator-confirmed lifecycle changes (de-identification is Phase 1 legacy) |
| `former_faculty` labels | Preserve historical faculty reporting without identity after deletion |
| `completion_history` aggregate counts | Preserve historical completion percentages after permanent student or faculty deletion without retaining a student or deleted faculty identifier |
| Non-identifying deletion audit records | Accountability for permanent cleanup |

### What is not stored

- No phone numbers, addresses, dates of birth or photos.
- No IP-based tracking beyond the audit log.
- No third-party analytics or advertising scripts.
- No plaintext passwords.

### Anonymity guarantees

- Faculty and admin analytics queries never select `feedback.student_id`.
- Comment endpoints return text only.
- Reports exclude student identifiers.
- The student ID link exists only inside the database row for uniqueness while the account exists; permanent deletion clears it to `NULL`.
- Faculty deletion replaces direct identity fields with a stable `Former Faculty Member NNN` label in offerings and scrubbed report snapshots, but verbatim comments and historical subject/department/year/semester context remain. Complete anonymisation is not claimed.
- `completion_history` belongs either to a live faculty member or to a stable `former_faculty` label, never both and never neither. It contains only aggregate eligible/submitted counts per owner, subject, year, semester and section. It has no student identifier, USN, name or foreign key to `students`, and after faculty deletion it carries no deleted faculty name, email, internal id or department link.

### Residual risk

In a very small class, a distinctive comment could be recognisable. This is inherent to free-text feedback and is documented in [20 — Known Limitations](./20-known-limitations.md). Historical comments are preserved verbatim on deletion and may contain a name or USN typed by the student; the system does not automatically redact comment text.

### Comment privacy and retention

**Policy.** Historical feedback comments are retained as part of the institutional record for teaching-quality review and historical reporting. They are not deleted automatically when a student or faculty account is permanently deleted, and the application does not automatically redact or suppress comment text. There is no automated comment-purge job; the institution must define a retention period and review process appropriate to its policy. Legacy Phase 1 rows are likewise never cleaned up or deleted automatically.

**Risks.** Free-text comments may contain a student's name, USN, email address, phone number or other identifying details typed voluntarily. Even without a direct identifier, a comment combined with subject, academic year, semester, section and faculty history (or a very small class) can be recognisable. Former-faculty report snapshots and lifecycle exports keep comments verbatim, so those outputs carry the same residual risk. The current sentiment engine (`lexicon-v1`) does not detect or remove personal data.

**Limitations.** The application cannot reliably identify names or USNs in free text. Existing controls remove database identity links (`feedback.student_id` is set to `NULL`, faculty accounts become stable labels) and exclude student identifiers from analytics and report queries, but they do not make comment text anonymous. There is no moderator role, per-comment redaction history or redaction workflow implemented today.

**Safe future review/redaction approach (not implemented).** If redaction is required, add it as a controlled, auditable administrator workflow rather than an automatic destructive job: restrict access to a review queue to named administrators; review each comment against a written policy; redact identifying spans to a neutral marker such as `[redacted]` after a second-person approval; record who approved the redaction and when without storing the removed identity in the audit log; if a reversible copy is legally required, keep it only in short-lived encrypted quarantine with a mandatory expiry; and cover the workflow with synthetic-data tests. Until such a workflow exists, do not claim that comments are anonymous, and never use bulk comment deletion as a substitute for review.

### Permanent deletion (graduated students and departed faculty)

Administrators permanently delete an account from **`/admin/lifecycle`** after explicitly confirming graduation or departure. The workflow is enforced by the server, not just the UI:

- a recent, successful export by the **same** administrator is required (`lifecycle.export` audit entry, 30-minute window);
- the administrator must type the current USN or email and acknowledge that the change is irreversible;
- a student cannot be deleted while on a roster for an open feedback period, and a faculty member cannot be deleted while owning an offering in an open feedback period;
- only an already archived/inactive account is eligible.

The transactional operation verifies foreign-key integrity before committing and rolls back completely on failure. What it removes:

- Students: the `students` row (USN, name, recovery email, section, password hash, department registration), password-reset tokens, roster rows and audit rows bound to the person by actor/entity or exact structured identifier fields. Before deletion `feedback.student_id` is set to `NULL` and anonymous aggregate completion counts are archived; every feedback row, rating and comment remains with its offering, academic year, semester and subject context and no link back to the original student. Unrelated audit rows are not deleted just because a free-text field happens to contain a common or short name; known identifiers are redacted from the deletion reason.
- Faculty: the `faculty` row (name, email, password hash, account), password-reset tokens, subject selections, subject requests and audit rows bound to the person by actor/entity or exact structured identifier fields. Offerings and stored performance reports are re-pointed to a newly allocated unique `former_faculty` row labelled `Former Faculty Member 001`, `002`, …, with exactly one owner enforced by a database check constraint. The same transaction snapshots the remaining live roster's anonymous aggregate completion totals, then re-points all `completion_history` rows for that faculty member to the same `former_faculty` label instead of cascading them away. Stored report snapshots are rebuilt from an allow-list of safe fields: the faculty block is replaced by the historical label, removing the original name, email, internal id and department; per-comment submission timestamps and unknown fields are dropped; and malformed or non-object snapshots are replaced with a minimal safe object. Unrelated audit rows are preserved and known identifiers are redacted from the deletion reason.

What is deliberately preserved: feedback ratings and comment text, subjects, academic years, semesters, sections, offerings, aggregate analytics and report aggregates. Removing those would corrupt historical reporting and break the anonymity model that separates the account identity from feedback, but comment text is kept verbatim and may still identify a person.

Residual limitations, documented rather than hidden:

- Historical feedback comments are preserved verbatim and may contain names, USNs, emails or other identifying details written by a student. Report snapshots keep those comments verbatim (without per-comment timestamps) and historical offerings/reports still carry department, subject, year, semester and section context, as well as the `former_faculty` row's department link. The application does not claim complete anonymisation while verbatim comments or identifying historical context remain.
- The export bundle itself contains personal data. It is downloaded to the administrator's machine and is not stored by the application, although the export action is audited. The operator must store it encrypted at rest, limit access to authorised administrators and delete it when the retention requirement is met. Before a legacy cleanup, verify the downloaded JSON contains the record and its linked history (entity fields, feedback, enrollments/offerings, selections, requests, reports) and no unrelated users' data or password hashes. The legacy cleanup dialog displays the verified export ID, timestamp and content counts, but database cleanup itself is irreversible; losing the export removes the only recovery copy.
- Permanent deletion is irreversible in the application. There is no restore path for a deleted account, and the admin student/faculty edit and status endpoints reject changes to it.
- Legacy Phase 1 pseudonymised rows remain readable under the `deidentified` scope but are guarded against restore. They are not deleted by the normal Phase 2 path; an administrator must review the read-only legacy preview, resolve blockers, download the audited export and run the explicit cleanup with typed confirmation and dependency acknowledgement. The export is the reversible backup; database cleanup itself cannot be undone. Phase 2 does not create new placeholder rows.
- Application request logs record the matched route template rather than concrete IDs/USNs, and performance-report logs omit the faculty id/name/email; direct database backups still contain personal data until rotated or expired.
- Historical comments are retained verbatim and are not automatically deleted or redacted; see the comment-privacy policy above.

## 15.11 Secret management

Rules for operators and contributors:

1. Never commit `.env`, `.env.local` or any file containing real credentials.
2. Use `.env.example` templates with placeholders only.
3. Keep `DATABASE_URL`, `JWT_SECRET_KEY` and database passwords out of issues, screenshots and chat.
4. Rotate any secret that may have been exposed.
5. Do not commit database dumps; `database/backups/` is git-ignored.
6. Do not commit temporary admin-recovery files (for example `~/.facultyinsight-admin-recovery.txt`).

The `.gitignore` is configured to exclude `.env`, build output, backups and local test helpers.

## 15.12 Administrator recovery safety

- Recovery is a CLI that requires direct database access or an existing admin session.
- It is not exposed through the public website.
- It never prints passwords or hashes.
- Password resets require explicit confirmation.
- The HTTPS-based script deletes its temporary recovery file after success.

## 15.13 Backups and retention

- Take a `pg_dump` before any manual schema or data change.
- Store backups outside the repository.
- Restrict access to backups: they contain personal data.
- Define a retention period appropriate to your institution's policy.
- Test a restore at least once per academic cycle.

```powershell
pg_dump -U postgres -d faculty_feedback -Fc -f database/backups/manual_$(Get-Date -Format yyyyMMdd_HHmmss).dump
```

### Lifecycle export storage and retention

Lifecycle exports are generated by the API and downloaded directly to the administrator's browser. The application records the audited `lifecycle.export` event and checks the recent `export_id` before deletion, but does not persist the export bundle itself. The JSON contains personal data, feedback comments and historical context, so:

- store it outside the repository, encrypted at rest, with access limited to authorised administrators;
- do not upload it to shared or unmanaged cloud storage;
- use it as the recovery copy for legacy Phase 1 cleanup and verify its contents (entity fields, linked history, no unrelated users or password hashes) before destructive cleanup;
- delete it when the institution's retention period ends; deleting the export removes the only recovery path for a legacy cleanup;
- include export files and database dumps in the retention schedule, because permanent deletion in the database cannot remove copies that already left the database.

### Logical deletion, physical storage and VACUUM

Permanent deletion removes rows logically: the deleted account and personal child rows are no longer visible or queryable. PostgreSQL uses MVCC, so the physical tuple versions remain in table and index pages as dead tuples until vacuuming and are not returned to the operating system immediately. This is expected database behaviour, not a failure of the cleanup.

- Normal maintenance is handled by **autovacuum**; operators can monitor dead tuples and last autovacuum activity with `pg_stat_user_tables`.
- A plain `VACUUM` or `VACUUM (ANALYZE)` is safe, non-destructive maintenance that reclaims dead tuple space for reuse inside the database and refreshes planner statistics. It cannot run inside an explicit transaction block and should be scheduled as routine maintenance.
- Do **not** run `VACUUM FULL` on a live database as part of deletion or routine maintenance: it takes an exclusive lock, rewrites the table, needs extra disk space and blocks application requests (and would exceed the serverless request limit if attempted through the app). No `VACUUM FULL` or destructive database operation is performed by the application or was run for this work.
- Plain `VACUUM` reclaims space for reuse; returning disk files to the operating system and clearing old pages from WAL archives, replicas or backups is a separate storage/backup-lifecycle concern.
- Database backups, WAL archives, read replicas and administrator-downloaded exports still contain personal data until they are rotated, expired or deleted. Logical deletion in the primary database does not erase those copies.
- On managed PostgreSQL such as Neon, use the provider's maintenance tools and monitoring; do not connect to production to run manual destructive commands during development or testing.

## 15.14 Deployment hardening checklist

- [ ] `APP_ENV=production`
- [ ] Strong, unique `JWT_SECRET_KEY` (32+ random characters)
- [ ] Database password rotated and stored only in the host's secret manager
- [ ] `CORS_ORIGINS` lists only real frontend origins
- [ ] HTTPS enforced
- [ ] `/docs` and `/openapi.json` unreachable in production
- [ ] First admin created before public exposure (or under Deployment Protection/IP allowlist) and recovery file deleted
- [ ] Preview uses an isolated database and separate secrets from Production
- [ ] Backups scheduled and tested
- [ ] No `.env` or dump committed to Git
- [ ] Dependencies reviewed for known vulnerabilities

## 15.15 Reporting a security issue

Do not open a public issue containing exploit details or personal data. Contact the maintainer privately, include reproduction steps with secrets redacted, and allow time for a fix before disclosure.

## 15.16 Related documents

- [08 — Authentication and Authorization](./08-authentication-and-authorization.md)
- [17 — Deployment](./17-deployment.md)
- [19 — Troubleshooting](./19-troubleshooting.md)
- [20 — Known Limitations](./20-known-limitations.md)

---

**Next:** [16 — Installation on Windows →](./16-installation-on-windows.md)
