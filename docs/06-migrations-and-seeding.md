# 06 — Migrations and Seeding

> **FacultyInsight** · Documentation set · [Back to index](../README.md#documentation-index)

This page explains how the database is created, seeded and upgraded. All migrations are **additive at the row level**: they create or alter schema and never delete or truncate user rows. Several migrations replace constraints, foreign keys or indexes, and all are **forward-only** with no down-migrations (see [§6.10](#610-migration-safety-and-rollback)).

## 6.1 Files

| File | Purpose |
|------|---------|
| `database/schema.sql` | Creates the canonical 21-table schema |
| `database/seed.sql` | Inserts reference data (no user accounts) |
| `database/migrations/001_additive_upgrade.sql` | Adds columns/constraints to a legacy database |
| `database/migrations/002_faculty_subject_selections.sql` | Adds selections and subject requests |
| `database/migrations/003_deactivate_backfilled_selections.sql` | Corrects selections backfilled by an earlier revision |
| `database/migrations/004_student_enrollments.sql` | Adds the verified class-roster table |
| `database/migrations/005_password_recovery.sql` | Adds recovery email/OTP support |
| `database/migrations/006_audit_cleanup.sql` | Adds `audit_cleanup_runs` metadata |
| `database/migrations/007_faculty_performance_reports.sql` | Adds the faculty performance report table |
| `database/migrations/008_sections.sql` | Adds nullable section columns, checks and section-aware unique indexes |
| `database/migrations/009_data_lifecycle.sql` | Adds graduation/departure and legacy de-identification timestamps with partial indexes |
| `database/migrations/010_permanent_deletion.sql` | Adds `former_faculty`, nullable/SET NULL ownership columns and label-aware unique indexes |
| `database/migrations/011_ownership_constraints.sql` | Adds idempotent exactly-one-owner check constraints for offerings and performance reports |
| `database/migrations/012_completion_history.sql` | Adds anonymous aggregate completion history preserved across permanent student deletion |
| `database/migrations/013_completion_history_former_faculty.sql` | Adds `former_faculty_id` ownership to completion history and switches `faculty_id` to `ON DELETE SET NULL`, so permanent faculty deletion preserves archived completion totals |
| `database/migrations/014_student_usn_upper_unique.sql` | Adds a case-insensitive unique index on `students (UPPER(student_id))` without rewriting or deleting legacy rows; fails loudly if case-variant duplicates already exist |
| `backend/app/schema.py` | Re-applies the runtime changes `003`–`014` at runtime (not the legacy-only `001`; does not record `001`/`002` versions), with an advisory lock |

## 6.2 Creating a fresh database

From a PostgreSQL shell:

```sql
CREATE DATABASE faculty_feedback;
```

Then load the schema and seed data:

```powershell
psql -U postgres -d faculty_feedback -f database/schema.sql
psql -U postgres -d faculty_feedback -f database/seed.sql
```

Docker Compose files are local experimentation only and are **not a supported deployment path for this release**; the compose `db` service does not mount `database/schema.sql` or `database/seed.sql` automatically (see [17 — Deployment §17.10](./17-deployment.md#1710-docker-compose-not-supported-for-this-release)). For local development, load the files manually as shown above.

## 6.3 What `seed.sql` inserts

`seed.sql` is **reference data only**. It creates:

| Table | Rows |
|-------|------|
| `departments` | 1 — `Computer Science and Engineering` (`CSE`) |
| `semesters` | 8 — 1 through 8 |
| `academic_years` | 4 — `2025-26`, `2026-27`, `2027-28`, `2028-29` |
| `feedback_questions` | 5 default questions |
| `subjects` | 54 CSE subjects across semesters 1–7 |

Important facts:

- **`seed.sql` creates no user accounts.** There is no default admin, faculty or student.
- **Semester 8 has no subjects** because it is internship-only.
- Inserts are idempotent (`ON CONFLICT DO NOTHING` / `WHERE NOT EXISTS`), so re-running the file is safe.
- The catalog endpoints can also bootstrap missing base data at runtime (see `POST /catalog/bootstrap`).

The five default questions are:

1. Explains concepts clearly.
2. Has good subject knowledge.
3. Encourages student participation.
4. Uses practical examples.
5. Completes the syllabus.

## 6.4 Creating the first administrator

Because the seed creates no users, the first administrator is created through the **setup screen**:

1. Open the app (for example `http://localhost:5173`).
2. Go to `/setup`.
3. Enter name, email and password.

The endpoint behind it is `POST /api/auth/admin/setup`. It is public and succeeds only while **no administrator exists**. After that, the setup page reports that setup is complete and the endpoint refuses further calls with `403`. `GET /api/auth/setup-status` is a public flag that reports whether any administrator exists.

**Do not leave an admin-less production deployment publicly reachable.** The first caller to `/setup` can claim the administrator account. For production, prefer creating the first administrator from a trusted operator environment before public exposure using the CLI (`cd backend`, then `python -m app.scripts.create_admin --name "..." --email "..."`, entering the password at the hidden prompt and omitting `--password`), or keep the deployment behind Vercel Deployment Protection / an IP allowlist / maintenance gate while using `/setup`, then verify setup is complete before removing the restriction. Full procedure: [17 — Deployment §17.7](./17-deployment.md#177-first-production-administrator).

> Keep the first administrator's credentials safe. Recovery is an operator-only CLI (see [8.9 Administrator recovery](./08-authentication-and-authorization.md#89-administrator-recovery)).

## 6.5 Migration 001 — additive upgrade

For databases created by an older version of the project. It adds:

- `faculty.created_at`, `students.created_at`, `admins.created_at`, `course_offerings.created_at`;
- `admins.is_active`;
- `feedback.updated_at`, plus a default for `feedback.submitted_at`;
- missing check/unique/foreign-key constraints, validating legacy `NOT VALID` constraints;
- the `audit_logs` table if it does not exist;
- the indexes used by the current code.

It backfills `NULL` values before setting `NOT NULL`, and it does not delete rows. It also replaces `NULL` or shorter-than-10-character legacy feedback comments with the placeholder `Legacy feedback comment was not supplied.` and validates legacy constraints by their exact names, including the literal typo `feedbacj_answer_question_fk`.

> **Legacy-only:** `001_additive_upgrade.sql` is for the pre-canonical legacy database that has those constraints. Do not run it on a fresh database created from `database/schema.sql`; it will fail on missing legacy constraint names. Files `001` and `002` do not insert rows into `schema_migrations` (the runtime starts tracking from `003`).

## 6.6 Migrations 002 and 003 — teaching selections

### 002 — `faculty_subject_selections.sql`

Creates:

- `faculty_subject_selections`
- `subject_requests`
- supporting indexes

It deliberately does **not** create selections for existing offerings. Faculty must choose their own subjects.

> An earlier revision of this migration copied every existing offering into a selection. Migration 003 corrects that.

### 003 — `deactivate_backfilled_selections.sql`

Identifies rows created by the automatic backfill and sets `is_active = FALSE`:

- they share the earliest selection timestamp (the backfill transaction);
- they were never edited (`updated_at IS NULL`);
- their offering existed before the selection was inserted.

An explicit faculty selection creates or reuses its offering in the same transaction, so it is left untouched. Offerings and feedback are preserved. The migration records itself in `schema_migrations`.

## 6.7 Runtime schema upgrades

`backend/app/schema.py` exists because production database credentials belong to the hosting platform. On the first database-backed request of each process it:

1. Takes a transaction-scoped advisory lock.
2. Checks which required tables/columns/indexes exist.
3. Creates only what is missing.
4. Applies the data corrections for backfilled selections.
5. Adds the verified class-roster table when it is missing.
6. Adds the monthly audit-log cleanup metadata table when it is missing.
7. Adds the faculty performance report table when it is missing.
8. Adds the nullable section columns, check constraints and `COALESCE(section, '')` unique indexes when they are missing.
9. Adds the nullable graduation/departure and legacy de-identification timestamps with their partial indexes when they are missing.
10. Adds `former_faculty`, the nullable `former_faculty_id` ownership columns, `ON DELETE SET NULL` ownership foreign keys and label-aware unique indexes when they are missing.
11. Adds exactly-one-owner check constraints to `course_offerings` and `faculty_performance_reports` (failing loudly if pre-existing rows have no owner or two owners, without modifying data).
12. Adds the `completion_history` table and indexes for anonymous completion totals preserved across permanent student deletion.
13. Adds `former_faculty_id` ownership to `completion_history`, replaces the cascading faculty foreign key with `ON DELETE SET NULL`, adds the partial former-faculty unique index and the exactly-one-owner check (failing loudly if pre-existing rows have no owner or two owners, without modifying data).
14. Inserts the applied version into `schema_migrations` so each correction runs at most once.
15. Commits and releases the lock.

Guarantees, copied from the module docstring:

- only creates missing tables, columns and indexes;
- never drops or truncates a table, column or row;
- never assigns subjects to faculty automatically;
- deactivates rows that an earlier migration backfilled, while keeping offerings and feedback intact;
- adds the reversible student archive flag without changing existing accounts;
- creates the empty verified class-roster table without enrolling anyone;
- adds the audit-cleanup metadata and faculty-performance-report tables without touching feedback;
- adds section columns as `NULL` for existing rows, without guessing or fabricating a section;
- adds lifecycle timestamps as `NULL` for every existing account, so nobody is treated as graduated, departed or de-identified until an administrator says so;
- adds `former_faculty` and nullable historical ownership columns without deleting feedback, offerings or reports;
- adds exactly-one-owner constraints for offerings and reports without modifying existing rows;
- adds anonymous aggregate `completion_history` without retaining any student identifier;
- transfers completion history ownership to a stable `former_faculty` label with an exactly-one-owner constraint, without deleting historical counts;
- adds a case-insensitive unique index on `students (UPPER(student_id))`, preserving all existing rows and failing loudly if pre-existing case-variant duplicates exist;
- records applied corrections so each runs at most once;
- serialises concurrent cold starts with an advisory lock.

Runtime coverage is `003`–`014` and is complete through `014_student_usn_upper_unique`. The runtime first creates `faculty_subject_selections`/`subject_requests` if missing (equivalent to the `002` tables, without recording a `002` version), then applies and records `003_deactivate_backfilled_selections`, `004_student_archive_support`, `004_student_enrollment_roster`, `005_password_recovery`, `006_audit_cleanup`, `007_faculty_performance_reports`, `008_sections`, `009_data_lifecycle`, `010_permanent_deletion`, `011_ownership_constraints`, `012_completion_history`, `013_completion_history_former_faculty` and `014_student_usn_upper_unique`. It does not run the legacy-only `001` and does not record `001`/`002` versions. Runtime steps use advisory-lock keys `facultyinsight_schema_002` through `facultyinsight_schema_015` (the final four are `facultyinsight_schema_012`, `013`, `014`, `015`). Each version runs and commits in its own transaction; a `psycopg.Error` is caught and logged by `ensure_runtime_schema()` and `_schema_ready` remains false, so the upgrade is retried on the next database-backed request while earlier committed versions stay applied (a partial upgrade is possible). `/health/db` connects directly and does **not** trigger or verify runtime upgrades.

The migration tests (`backend/tests/test_migrations.py`) verify that fresh `schema.sql` and a legacy database upgraded through the SQL files have matching catalog objects for `011`–`014` (constraints, indexes, `completion_history` columns), that re-running is idempotent, that the runtime path applies/tracks `011`–`014`, that invalid owner rows make `011` fail atomically without silent repair, and that `014` preserves legacy USN rows while rejecting case-variant duplicates loudly without modifying data. `011` and `014` have dedicated failing-row tests; `013` has an equivalent runtime/SQL owner check and catalog/lifecycle tests, but no dedicated failing-row test in `test_migrations.py` (coverage gap).

### Section backfill policy

Migration 008 and the runtime upgrade **never** assign `A` or `B` to existing students, assignments, rosters or reports. Every pre-existing row keeps `section = NULL`, which means “not yet verified”. The application treats `NULL` as a wildcard for legacy compatibility but never as Section A:

- an administrator must set the student's section and each assignment's section;
- a sectioned offering appears only to students whose own section matches;
- an unscoped (`NULL`) roster row does not count for a sectioned offering;
- a feedback request that names a different section is rejected.

This is deliberate: inventing historical sections would fabricate data. Plan a short window where an administrator verifies each legacy row through **`/admin/students`** and **`/admin/assignments`** before relying on section-only reports.

Because of this, a fresh production database only needs `schema.sql` and `seed.sql`; the runtime upgrade handles the rest on first use.

## 6.8 Applying migrations manually

For an existing legacy database, inspect `schema_migrations` (if present) and run only the unapplied files in order. `001` is only for the pre-canonical legacy schema described in [§6.5](#65-migration-001--additive-upgrade); do not run `001` on a fresh/canonical database created from `schema.sql`. `001` and `002` do not record version rows; `003` onward do. A database already created from `schema.sql` needs only `seed.sql`; the runtime path records `003`–`014` on the first database-backed request.

```powershell
psql -U postgres -d faculty_feedback -f database/migrations/001_additive_upgrade.sql
psql -U postgres -d faculty_feedback -f database/migrations/002_faculty_subject_selections.sql
psql -U postgres -d faculty_feedback -f database/migrations/003_deactivate_backfilled_selections.sql
psql -U postgres -d faculty_feedback -f database/migrations/004_student_enrollments.sql
psql -U postgres -d faculty_feedback -f database/migrations/005_password_recovery.sql
psql -U postgres -d faculty_feedback -f database/migrations/006_audit_cleanup.sql
psql -U postgres -d faculty_feedback -f database/migrations/007_faculty_performance_reports.sql
psql -U postgres -d faculty_feedback -f database/migrations/008_sections.sql
psql -U postgres -d faculty_feedback -f database/migrations/009_data_lifecycle.sql
psql -U postgres -d faculty_feedback -f database/migrations/010_permanent_deletion.sql
psql -U postgres -d faculty_feedback -f database/migrations/011_ownership_constraints.sql
psql -U postgres -d faculty_feedback -f database/migrations/012_completion_history.sql
psql -U postgres -d faculty_feedback -f database/migrations/013_completion_history_former_faculty.sql
psql -U postgres -d faculty_feedback -f database/migrations/014_student_usn_upper_unique.sql
```

Each file wraps its work in `BEGIN; … COMMIT;` and is idempotent. Do not reorder or skip files: 008 alters the table created by 007, 010 depends on 007–009, 011 depends on 010, 012 depends on section support, 013 depends on 010 and 012, and 014 depends on the `students` table. Migration 014 does not rewrite USNs; resolve any pre-existing case-variant duplicate rows manually before applying it.

## 6.9 Test database

The backend tests use a dedicated database, `faculty_feedback_test` by default. The test fixture:

- creates the schema once per session from `database/schema.sql`;
- truncates and reseeds between tests;
- never touches development or production data.

Set it explicitly if needed:

```powershell
$env:TEST_DB_NAME = "faculty_feedback_test"
```

See [18 — Testing](./18-testing.md) for the full command and the important `DATABASE_URL` caveat.

## 6.10 Migration safety and rollback

Migrations are **forward-only**: there are no destructive down-migrations. `006`–`014` are additive at the row level, but several replace constraints, foreign keys or indexes; `013` changes ownership/FK semantics and is code-coupled. Plan a maintenance window and an explicit owner approval before production execution.

### Exact order and key risks

Apply the SQL files in filename order (`001` through `014`). For this release, the lifecycle sequence is:

`006_audit_cleanup` → `007_faculty_performance_reports` → `008_sections` → `009_data_lifecycle` → `010_permanent_deletion` → `011_ownership_constraints` → `012_completion_history` → `013_completion_history_former_faculty` → `014_student_usn_upper_unique`.

Do not reorder or skip migrations. Migration `008` alters the performance-report table created by `007`; `010` depends on `007`–`009`; `011` depends on `010`; `012` depends on section support; `013` depends on `010` and `012`; `014` adds the case-insensitive USN unique index on `students`. `012` and `013` must be applied in the same deployment window; do not allow faculty deletion between them. Migrations `011` and `013` intentionally fail if existing ownership rows are invalid rather than repairing data silently, and `014` intentionally fails if case-variant duplicate USNs already exist.

| Migration(s) | Risk to review before applying |
|---|---|
| `001_additive_upgrade` | Legacy-only; rewrites short/`NULL` feedback comments to a placeholder and references the literal legacy constraint name `feedbacj_answer_question_fk`. Never run on fresh/canonical `schema.sql`; no `schema_migrations` version row. |
| `002_faculty_subject_selections` | Creates selection/request tables; no selection backfill; no `schema_migrations` version row. |
| `003_deactivate_backfilled_selections` | Timestamp-heuristic deactivation of backfilled selections; review selection rows and snapshot first. |
| `004`–`010` | Additive schema/columns/constraints/FKs/indexes; `008` uses name-only constraint checks (verify catalog drift on the snapshot). |
| `011_ownership_constraints` | Fails loudly if any offering/report has neither or both owners; precheck must return zero invalid rows. |
| `012_completion_history` | Creates `completion_history` with cascading faculty FK; `013` must follow in the same window. |
| `013_completion_history_former_faculty` | Forward-only and code-coupled: adds `former_faculty_id`, makes `faculty_id` nullable, replaces cascading FK with `ON DELETE SET NULL`, adds partial former-scope unique index and one-owner check. Fails loudly on invalid owners; pre-`013` code cannot safely run after it. |
| `014_student_usn_upper_unique` | Fails loudly if case-variant duplicate USNs exist; builds expression index `uq_students_usn_upper` without rewriting rows. |

### Production preflight checklist (read-only; before deployment)

Do not run any production mutation or migration until the owner explicitly approves the release and a usable backup exists. Never point `pytest`/`TEST_DB_NAME` at production or a shared Preview database, because `backend/tests/conftest.py` drops and recreates the `public` schema.

1. **Confirm release and maintenance window:** approve the commit/code release and migration window; freeze schema-affecting changes. Plan to deploy code and apply/trigger `013` together so pre-`013` code never serves against the post-`013` schema.
2. **Record version and schema baseline (read-only):**
   ```sql
   SELECT to_regclass('public.schema_migrations') AS schema_migrations_table;
   -- Run only if the table exists:
   SELECT version, applied_at FROM schema_migrations ORDER BY version;
   ```
   Confirm whether production is a legacy pre-canonical database (relevant to `001`) or canonical `schema.sql`; do not run `001` on a canonical database.
3. **Verify prior prerequisites on production or a restored snapshot:** `former_faculty` and the nullable `former_faculty_id` ownership columns from `010` must exist before `011`/`013`; `completion_history` from `012` must exist before `013`; `faculty_performance_reports` from `007` must exist before `011`. Resolve catalog drift (for example expected constraint/index names) on the snapshot before deploying.
4. **Precheck `011` ownership rows** (run when `010` columns exist; expect `0` for every row):
   ```sql
   SELECT 'course_offerings' AS table_name, COUNT(*) AS invalid_owner_rows
   FROM course_offerings
   WHERE (faculty_id IS NULL) = (former_faculty_id IS NULL)
   UNION ALL
   SELECT 'faculty_performance_reports', COUNT(*)
   FROM faculty_performance_reports
   WHERE (faculty_id IS NULL) = (former_faculty_id IS NULL);
   ```
5. **Precheck `013` completion-history ownership** (expect `0` / no rows):
   ```sql
   -- Normal pre-013 state (column added by 013 not yet present):
   SELECT COUNT(*) AS null_faculty_owners
   FROM completion_history
   WHERE faculty_id IS NULL;

   -- If former_faculty_id already exists (partially upgraded/re-run):
   SELECT COUNT(*) AS invalid_completion_owners
   FROM completion_history
   WHERE (faculty_id IS NULL) = (former_faculty_id IS NULL);

   SELECT former_faculty_id, subject_code, academic_year, semester_number,
          COALESCE(section, '') AS section, COUNT(*) AS total
   FROM completion_history
   WHERE former_faculty_id IS NOT NULL
   GROUP BY former_faculty_id, subject_code, academic_year, semester_number,
            COALESCE(section, '')
   HAVING COUNT(*) > 1;
   ```
6. **Precheck `014` USN duplicates** (expect no rows):
   ```sql
   SELECT UPPER(student_id) AS normalized_usn, COUNT(*) AS total
   FROM students
   GROUP BY UPPER(student_id)
   HAVING COUNT(*) > 1;

   SELECT indexname, indexdef
   FROM pg_indexes
   WHERE tablename = 'students'
     AND indexname = 'uq_students_usn_upper';
   ```
   If duplicates exist, or `011`/`013` invalid rows exist, stop. Do not let the application repair/delete data automatically; obtain explicit approval for manual data remediation, take a fresh backup, and re-run the prechecks before retrying. The index/owner checks may scan and lock tables; prefer a low-traffic window and test timing on the snapshot.
7. **Take and verify a backup:** take a Neon snapshot/branch restore point and/or `pg_dump -Fc` to secure ignored storage outside the repository; restore it into an isolated disposable Neon branch/database and verify key row counts and schema before relying on it. Record the restore point/timestamp and restore procedure. Never commit dumps or print connection strings; backups contain personal data and are outside application deletion scope.
   ```powershell
   pg_dump -U postgres -d faculty_feedback -Fc -f database/backups/manual_$(Get-Date -Format yyyyMMdd_HHmmss).dump
   ```
8. **Confirm environment separation and first-admin procedure:** verify Vercel Production variables and that Preview is isolated ([17 §17.4.2](./17-deployment.md#1742-preview-vs-production-environment-separation)); confirm the protected first-admin procedure ([17 §17.7](./17-deployment.md#177-first-production-administrator)) is ready.
9. **Apply/trigger in order:** runtime upgrades run on the **first database-backed request** after the new code is live (for example `GET /api/auth/setup-status` or the first login), not during build/startup. `/health/db` only runs `SELECT 1` and does not trigger or verify upgrades. Each version commits independently; a failure is caught/logged and retried on the next request while earlier versions remain applied. Watch function logs and do not assume the first request completed all versions. If applying the SQL files manually instead, run unapplied files in filename order during the maintenance window; still deploy code together because `013` is code-coupled. Scans/index builds (`008`/`011`/`014`) could exceed the 30-second Vercel function limit, so prefer dry-running on the snapshot and applying during a quiet window if timing is a concern.
10. **Post-migration verification:** confirm all expected versions and catalog objects:
    ```sql
    SELECT version, applied_at
    FROM schema_migrations
    WHERE version IN (
        '006_audit_cleanup',
        '007_faculty_performance_reports',
        '008_sections',
        '009_data_lifecycle',
        '010_permanent_deletion',
        '011_ownership_constraints',
        '012_completion_history',
        '013_completion_history_former_faculty',
        '014_student_usn_upper_unique'
    )
    ORDER BY version;

    SELECT conname
    FROM pg_constraint
    WHERE conname IN (
        'course_offerings_one_owner_check',
        'faculty_performance_reports_one_owner_check',
        'completion_history_one_owner_check'
    )
    ORDER BY conname;

    SELECT column_name, is_nullable
    FROM information_schema.columns
    WHERE table_name = 'completion_history'
      AND column_name IN ('faculty_id', 'former_faculty_id');

    SELECT conname
    FROM pg_constraint
    WHERE conrelid = 'completion_history'::regclass;

    SELECT indexname, indexdef
    FROM pg_indexes
    WHERE tablename = 'students'
      AND indexname = 'uq_students_usn_upper';

    SELECT UPPER(student_id) AS normalized_usn, COUNT(*) AS total
    FROM students
    GROUP BY UPPER(student_id)
    HAVING COUNT(*) > 1;
    ```
    Also inspect Vercel function logs for `Could not apply the faculty self-selection schema upgrade` / schema errors (runtime failures are swallowed and logged), verify `GET /health`, `GET /health/db`, `/docs` `/redoc` `/openapi.json` return `404`, `GET /api/auth/setup-status` works, administrator login and a read-only dashboard succeed, and spot-check catalog/offering/report reads. Run `python -m pytest backend/tests/test_migrations.py -q` **locally against the isolated test database only**, never against production/Preview.

### Migration 014 is forward-only

Migration 014 adds `uq_students_usn_upper`, a unique expression index on `students (UPPER(student_id))`. It is additive and idempotent: it never rewrites, normalises or deletes existing rows, including legacy `ANONLEGACY...` identifiers. If two existing rows differ only by letter case, the migration raises an error and changes nothing; resolve the duplicate manually (after review) before re-running. Take a snapshot or backup first.

### Migration 013 is forward-only

Migration 013 adds `completion_history.former_faculty_id`, makes `faculty_id` nullable, replaces the cascading faculty foreign key with `ON DELETE SET NULL`, adds the partial former-faculty unique index and adds the exactly-one-owner check. After it is applied, code that predates it cannot safely handle faculty deletion or former-faculty completion reads: it does not repoint `completion_history`, and the one-owner constraint rejects orphaned rows. Do not roll back application code independently of the database.

### Recovery limits

If a migration or deployment fails, recover by restoring the pre-deployment snapshot/backup or by shipping a forward fix. There is no down-migration path. Snapshot/`pg_dump` restore loses any writes made after the backup and depends on the verified restore procedure. Do not attempt to reverse `013` by dropping columns or constraints on a live database. Because versions commit independently, a failed deployment may be partially applied; re-running is idempotent for successfully applied versions, but resolve failing rows with explicit approval rather than forcing destructive edits.

Application-data operations remain separate from schema rollback:

- To remove an account, deactivate it (`is_active` / `status`). Permanent deletion is a deliberate administrator lifecycle action, not a schema rollback: it removes the person's account rows and preserves historical feedback and reports under the rules in [05 — Database Schema](./05-database-schema.md) (verbatim comments and historical context may still be identifying).
- To remove a teaching selection, deactivate it so feedback history is preserved.
- To remove a catalog item, delete it only if nothing references it; otherwise the API returns `409`.

## 6.11 Related documents

- [05 — Database Schema](./05-database-schema.md)
- [11 — Administrator Guide](./11-administrator-guide.md)
- [16 — Installation on Windows](./16-installation-on-windows.md)
- [17 — Deployment](./17-deployment.md)

---

**Next:** [07 — API Reference →](./07-api-reference.md)
