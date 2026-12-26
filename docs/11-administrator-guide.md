# 11 — Administrator Guide

> **FacultyInsight** · Documentation set · [Back to index](../README.md#documentation-index)

This guide covers first-run setup and day-to-day administration.

## 11.1 First-run setup

The seed data creates **no user accounts**. The first administrator is created in the app at `/setup`, or by an operator CLI. Because `/api/auth/admin/setup` is public and succeeds whenever the `admins` table is empty, **never leave an admin-less production deployment publicly reachable**:

- **Preferred for production:** create the first admin from a trusted operator environment before exposing the deployment (or with deployment access restricted) using `cd backend` then `python -m app.scripts.create_admin --name "Dept Admin" --email admin@example.edu`. Enter the password at the hidden prompt (omit `--password` on the command line) and never store it in source/files.
- **If using `/setup`:** keep the deployment behind Vercel Deployment Protection, an IP allowlist or a maintenance gate; open `/setup` once over HTTPS, create the admin, immediately verify `GET /api/auth/setup-status` returns `{"completed": true}` and that further setup submissions are refused, then remove the temporary restriction.

`POST /api/auth/admin/setup` only succeeds while the `admins` table is empty. After the first admin exists, the page reports that setup is complete and the endpoint refuses further calls. See [17 — Deployment §17.7](./17-deployment.md#177-first-production-administrator) for the full release procedure.

> Store the first administrator's credentials safely. There is no public "forgot password" flow; recovery is an operator-only CLI (see [11.9](#119-administrator-recovery)).

## 11.2 Sign in

1. Go to **`/login`** and choose the **Admin** tab.
2. Enter your email and password.

You land on **`/admin`**.

## 11.3 Dashboard (`/admin`)

| Section | What it shows |
|---------|---------------|
| Counts | Total students, faculty, subjects, responses |
| Performance by academic year | Average rating per year |
| Feedback responses by semester | Volume per semester |
| Faculty performance | Average rating per faculty member |
| Question-level averages | Department-wide average per question |
| Department improvement opportunities | Questions below the improvement threshold |

Filters: academic year, semester, subject, section and faculty. The faculty selector includes both live faculty and deleted faculty under their stable `Former Faculty Member NNN` labels. Selecting a former-faculty option filters every aggregate and export to that historical record; its detail panel never shows the deleted name, email or department. The dashboard is read-only.

## 11.4 Faculty management

Path: **`/admin/faculty`**.

### Create a faculty account

Provide name, email, department and a temporary password. The account can be created directly as approved, or left pending for the normal flow.

### Approve or reject

Faculty who self-register start as `pending`. Use the status action to set:

| Status | Effect |
|--------|--------|
| `approved` | Can sign in and be selected for offerings |
| `rejected` | Cannot sign in |
| `inactive` | Cannot sign in; kept for history |

### Notes

- Faculty can choose their own subjects, and administrators can create, edit, remove or correct assignments from **`/admin/assignments`**.
- Deactivating a faculty member does not delete their feedback history.

### Faculty assignments (`/admin/assignments`)

A section belongs to each **faculty + subject + academic year + semester + section** assignment, not to the faculty account. The same faculty member can therefore:

- teach the same subject to Section A and Section B (two assignments);
- teach different subjects in different sections;
- share a subject with another faculty member by taking one section each.

Actions on this page:

| Action | Result |
|--------|--------|
| Create assignment | Requires faculty, subject, academic year, semester and section A/B. A duplicate active assignment returns `409`. |
| Edit | Changes the subject, year, semester or section. If feedback already exists, key changes are refused with `409` so history cannot be moved. |
| Set section | Corrects the section of an existing assignment in place. Feedback keeps pointing at the same offering and retains no student link. |
| Remove | Deactivates the assignment. Offerings with feedback are kept for reporting. |

Legacy assignments from before sections existed show **Not assigned**. They are never treated as Section A. Use **Set section** to verify each one, because students only see sectioned offerings. The page shows a warning while any active assignment still lacks a section. All create, edit, remove and section-correction actions are written to the audit log.

## 11.5 Student management

Path: **`/admin/students`**.

- **Create** a student with USN, name, department, **section (A/B)** and password.
- **Edit** name, department and section.
- **Archive / restore** with the status toggle.
- **View submissions** — submission metadata only (counts and audit information), never feedback text or ratings.

Section is required for new students. It determines which offerings the student sees and is checked again when feedback is submitted. Changing a student's section changes which offerings appear for them; it does not rewrite past feedback. Accounts created before sections existed show **Not assigned** until you set a section — the system never assumes Section A.

Archiving blocks sign-in but keeps past feedback for aggregates. Students are not hard-deleted through the UI.

### Graduation, departure and permanent deletion (`/admin/lifecycle`)

Path: **`/admin/lifecycle`**. The page has two tabs: **Student Graduation Cleanup** and **Faculty Departure Cleanup**. Both follow the same mandatory order:

1. **Confirm the lifecycle change** — *Confirm graduation* for a student, *Confirm departure* for a faculty member, with a reason. This sets `graduated_at` / `departed_at`, archives the account and writes an audit entry. It is never inferred from a semester number, a roster or an assignment.
2. **Preview** — *Preview* shows how many feedback submissions, answers, roster rows, offerings, assignments and stored reports will be deleted or preserved, whether anything blocks deletion, the historical faculty label, and the lifecycle history.
3. **Export** — *Export data* downloads a JSON bundle of the person's record and related history (including preserved anonymous completion aggregates for faculty). The export is audited and its `export_id`, timestamp and record counts are shown in the verification message; it is valid for 30 minutes.
4. **Permanently delete** — *Permanently Delete* asks you to type the current USN or email, enter a reason and tick the acknowledgement. The server refuses the request without a recent export from the same administrator account.

| Removed | Preserved |
|---------|-----------|
| Student account, USN, name, recovery email, section, password, password-reset tokens, roster rows, identifying audit entries | Every feedback submission, ratings, verbatim comments, academic year/semester/subject/section context (comment text may still identify a person) |
| Faculty account, name, email, password, password-reset tokens, subject selections, subject requests, identifying audit entries | Course offerings, feedback, ratings, comments, stored performance reports and anonymous aggregate completion history, all under a stable `Former Faculty Member NNN` label |

For students, `feedback.student_id` is cleared before the `students` row is deleted; there is no remaining link to the person. For faculty, the transaction allocates a unique label such as `Former Faculty Member 001`, re-points offerings, reports and completion-history aggregates to it, rebuilds stored report snapshots from safe fields (faculty block replaced by the label; original name/email/internal id/department and per-comment timestamps removed; unknown fields dropped; malformed/non-object snapshots replaced with a minimal safe object), and then deletes the account. Labels are sequential and never reused. Verbatim comments and historical context are retained, so do not treat the result as complete anonymisation.

Blockers are shown in the preview and also enforced server-side:

- graduation/departure not yet confirmed;
- the account is still active (or, for faculty, not `inactive`);
- the student is on a roster for a feedback period that is open right now, or the faculty member owns an offering in an open feedback period; the message lists the exact year, semester, subject and section scopes that must close first;
- the account is already deleted (a deleted account cannot be selected again);
- the record is a legacy Phase 1 pseudonymised row; normal deletion refuses it with `409`.

### Legacy Phase 1 cleanup

Legacy rows are never deleted automatically. The **Legacy Phase 1 records** section on the lifecycle page is a read-only preview of every `deidentified_at` row. For each record it shows the remaining personal fields (for example name, recovery email, password hash, linked roster/audit rows), dependency counts (feedback, answers, enrollments/offerings, selections, subject requests, reports, reset tokens), open-period blockers and a preservation notice. Review it before doing anything.

To clean up one legacy row:

1. Select **Export backup** and keep the downloaded JSON somewhere secure. This audited export is the reversible copy of identifying metadata. Record the export ID and timestamp shown in the dialog after downloading.
2. Select **Legacy cleanup**. The dialog repeats the preservation notice and remaining fields, and shows the verified export ID, timestamp and content counts together with the warning that database cleanup cannot be undone.
3. Open the downloaded JSON and confirm it contains the legacy record and its linked history (entity details, feedback comments, enrollments or offerings, selections, requests and reports). It must not contain unrelated users' records or password hashes. If the file is missing or incomplete, download a fresh export before continuing.
4. Resolve any blocker first; the cleanup button is disabled while a feedback period is open.
5. Type the exact USN or faculty email, enter a reason and tick **both** acknowledgements: that legacy cleanup cannot be undone in the database and that preserved comments/context may still identify a person, and that you reviewed the dependency counts and downloaded the export.
6. Select **Clean Up Legacy Record**.

The normal **Permanently Delete** path cannot process a legacy row. Database cleanup itself cannot be undone; the exported JSON is the only recovery path, so store it encrypted at rest with access limited to authorised administrators and delete it when your institution's retention period ends.

Permanent deletion cannot be undone. A deleted account cannot sign in, cannot be edited or reactivated from the admin pages, and its password-reset tokens are gone. If you confirm a lifecycle change by mistake, use *Revoke* before deleting; revoking does not restore an active account, so reactivate it separately if needed.

> Deletion removes audit rows bound to the person by actor/entity/structured identifiers, while unrelated audit history is preserved and known identifiers are redacted from the deletion reason. Historical feedback comments are preserved verbatim and may contain names, USNs, emails or other details. Report snapshots keep those comments verbatim (without per-comment timestamps) and retain historical context; do not claim that every historical comment or report is anonymous. Review exports and comments before sharing reports.

Student deletion archives only anonymous aggregate eligible/submitted completion counts before removing roster rows. Past completion percentages therefore stay stable without keeping a student identifier. When the faculty member is later permanently deleted, those archive rows are transferred to the stable `Former Faculty Member NNN` label (together with aggregate totals for the remaining live roster) instead of cascading away, so historical completion percentages remain accurate without deleted faculty or student identity. They are shown in the administrator's former-faculty detail and included in the faculty export.

## 11.6 Catalog management

Path: **`/admin/catalog`**.

| Tab | Actions |
|-----|---------|
| Departments | Add, rename, delete (blocked if referenced) |
| Academic years | Add `YYYY-YY`, delete (blocked if referenced) |
| Subjects | Add, edit, delete (blocked if used by an offering) |
| Questions | Add, edit, activate/deactivate, delete (blocked if answered) |
| Periods | Create/update the date window per year + semester |

### Feedback periods

A period applies to **every offering** in that academic year and semester, across both sections. Sections do not need separate periods.

```text
academic_year = 2025-26
semester_number = 5
start_date = 2026-01-10
end_date   = 2026-01-25
```

- If no period exists, students see the offering as closed.
- `end_date` must be after `start_date`.
- Overlapping periods for the same year/semester are not possible (one row per pair).

### Questions

Only **active** questions appear on the form. Deactivating a question hides it from new submissions but keeps historical answers. Deleting a question that has answers returns `409`.

### Bootstrap

`POST /api/catalog/bootstrap` idempotently inserts the base department, academic years and default questions. It is useful after pointing the app at an empty database. It never overwrites user data.

## 11.7 Subject requests

Path: **`/admin/subject-requests`**.

Faculty can request subjects that are missing from the catalog. For each request you see the code, name, semester, requester and note.

| Action | Result |
|--------|--------|
| Approve | Subject is inserted into `subjects` (if not already present) |
| Reject | Request is marked rejected with your note |

Approval does **not** create a teaching selection or offering. The faculty member must still add the subject from their own page.

Only one **pending** request per subject code is allowed at a time.

## 11.8 Analytics and reports

- **Analytics** pages mirror the dashboard with per-faculty drill-down and comparison. Filter by section to isolate one class, or by faculty (including a deleted faculty member's stable historical label). Former-faculty detail and exports never show the deleted identity.
- **Reports**: choose CSV or PDF. The admin report covers the department and respects the current filters, including section and either live or former faculty.

Reports never contain student identifiers.

### Class rosters (`/admin/rosters`)

A roster row belongs to one subject, academic year, semester and section. Use the section selector to view or add one section at a time. When adding students:

- an explicit section must match each student's own verified section, otherwise the row is reported as a section mismatch;
- leaving **All sections** selected falls back to each student's verified section, so the resulting rows are still section-specific.

Completion tracking and pending-student lists count only roster rows whose section matches the offering. An unscoped legacy row does not authorize a sectioned offering. Permanently deleting a former student archives anonymous aggregate completion counts first, so historical percentages stay accurate without retaining the student's identity.

### Faculty performance reports (`/admin/reports`)

Use this page at the end of a semester to send each faculty member their **own** individual report.

1. Choose the academic year, semester and optional section. The table lists approved faculty who teach in that scope, with response counts and a status: **Pending** (no report yet), **Generated** (prepared, not sent) or **Sent**. Leave the section blank for all sections.
2. Select **Generate** for one faculty member. The report is built from the same aggregated feedback as their dashboard and stored as a snapshot for that faculty member, year, semester and section.
3. Review the preview. Regenerating a report that has not been sent refreshes it with current data.
4. Select **Send to faculty** to make it visible on that faculty member's dashboard. Sending is in-app only; no email is sent.

Each report covers one faculty member and one semester. A faculty member who teaches both sections has two independent reports. Sending is final: a sent report cannot be regenerated, so it always matches what the faculty member received. **PDF** downloads the report for offline review. Generate and send actions are recorded in the audit log.

## 11.9 Administrator recovery

If no administrator can sign in, use one of these operator-only paths. Neither is reachable from the public website.

### With database access

From `backend/`:

```powershell
python -m app.recover_admin --list
python -m app.recover_admin --email admin@college.edu --name "Administrator"
python -m app.recover_admin --email admin@college.edu --reset
```

`--reset` requires typing `RESET` and then a hidden new password.

### With an existing admin session

```powershell
python -m app.scripts.set_production_admin_password --email admin@college.edu
```

It talks to the public HTTPS API, never prints the password, and deletes the temporary recovery file after success.

## 11.10 Administrator accounts

Path: **`/admin/admins`**.

- List administrators and their status.
- Deactivate an administrator (for example when someone leaves).
- Create additional administrators with `POST /api/auth/admins`.

You cannot deactivate the account you are currently using through the UI.

## 11.11 Audit log

Path: **`/admin/audit`**.

The audit log records sensitive actions with actor role, actor id, action, entity, JSON details, IP address and timestamp. Examples:

- account creation and status changes;
- catalog create/update/delete;
- subject request review;
- graduation/departure confirmations and revocations;
- lifecycle exports (`lifecycle.export`) and permanent deletion (`student.delete`, `faculty.delete`);
- feedback-related administrative actions.

Use it to answer "who changed this?" during a review.

## 11.12 Operational checklist

### Start of semester
1. Confirm academic year and semesters exist.
2. Confirm subjects for the semester are in the catalog.
3. Approve new faculty accounts.
4. Ask faculty to add their subject selections.
5. Create the feedback period.

### During feedback
1. Monitor response counts on the dashboard.
2. Handle subject requests promptly.
3. Do not edit questions mid-period unless necessary (it changes what students see).

### End of semester
1. Let the period close.
2. Export CSV/PDF reports.
3. Generate, review and send each faculty member's individual performance report from **Reports**.
4. Review improvement opportunities with faculty.
5. Deactivate accounts for anyone who has left.
6. For graduates and departing faculty who asked for removal, use **Data lifecycle**: confirm, preview, export, then permanently delete. The cleanup history keeps a non-identifying record of each deletion.

## 11.13 Safety rules

- Never share administrator credentials.
- Never commit `.env` files or database dumps.
- Take a backup before any manual database change.
- Use the audit log when investigating a dispute.
- Never permanently delete without downloading the export first; the export is your only copy of the personal data.
- Treat lifecycle exports as confidential: they contain personal data and feedback text. Store them encrypted at rest, limit access to authorised administrators, keep them outside the repository and delete them when the retention period ends.
- Deleting database rows is logical deletion. PostgreSQL reclaims the space later through autovacuum or a plain `VACUUM`; do not run `VACUUM FULL` during normal operation because it takes an exclusive lock and rewrites the table. See [15 — Security and Privacy](./15-security-and-privacy.md).
- Historical comments are retained verbatim and are not automatically deleted or redacted. Review them before sharing reports; see the comment-privacy policy in [15 — Security and Privacy](./15-security-and-privacy.md).
- Rotate any credential that may have been exposed.

## 11.14 Related documents

- [06 — Migrations and Seeding](./06-migrations-and-seeding.md)
- [12 — Subject Selection and Requests](./12-subject-selection-and-requests.md)
- [15 — Security and Privacy](./15-security-and-privacy.md)
- [19 — Troubleshooting](./19-troubleshooting.md)

---

**Next:** [12 — Subject Selection and Requests →](./12-subject-selection-and-requests.md)
