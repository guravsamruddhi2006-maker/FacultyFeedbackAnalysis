# 17 — Deployment

> **FacultyInsight** · Documentation set · [Back to index](../README.md#documentation-index)

The supported production deployment is **Vercel** (frontend + Python serverless function) with **Neon PostgreSQL 18**. Docker Compose files exist for local experimentation only; Docker is **not a supported deployment path for this release** (see [§17.10](#1710-docker-compose-not-supported-for-this-release)).

## 17.1 Production topology

```text
GitHub main
    │ push
    ▼
Vercel build
    ├── frontend/dist        (Vite static build)
    └── api/index.py         (FastAPI serverless function, 30 s max)
    │
    ▼
Neon PostgreSQL 18
```

- `vercel.json` sets `framework: fastapi` and `maxDuration: 30` for `api/index.py`.
- `api/index.py` adds `backend/` to `sys.path` and imports `app.main:app`.
- When `frontend/dist` exists, FastAPI serves it with SPA fallback, so deep links work.
- Production URL: <https://faculty-feedback-system-blush.vercel.app>.

## 17.2 Prerequisites

- A GitHub repository containing the project.
- A Vercel account connected to GitHub.
- A Neon project with a PostgreSQL 18 database.
- The database schema and seed loaded (see below).

## 17.3 Prepare the database

In the Neon SQL editor (or with `psql` using the Neon connection string):

1. Run `database/schema.sql`.
2. Run `database/seed.sql`.

The runtime upgrade in `backend/app/schema.py` also applies additive changes on first use, but loading the schema first is the clean path.

> Never run `seed.sql` against a database that already has real data unless you understand it is idempotent reference data. It inserts no users.

## 17.4 Environment variables on Vercel

Set these in **Project → Settings → Environment Variables**. Configure **Production** and **Preview** separately — never let Preview inherit production database credentials or secrets (see [§17.4.2](#1742-preview-vs-production-environment-separation)). Only variable **names** are documented here; never commit or print values.

| Variable | Required | Notes |
|----------|----------|-------|
| `DATABASE_URL` | Yes | Neon pooled connection string; overrides `DB_*` when set |
| `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` | Fallback only | Used only if `DATABASE_URL` is unset; if used, keep Production and Preview values separate |
| `JWT_SECRET_KEY` | Yes | 32+ random characters; unique per environment and not reusing local/dev secrets; production rejects values containing `change-me` |
| `DB_CONNECT_TIMEOUT` | No | Database connect timeout in seconds; default `10` |
| `DB_CONNECT_RETRIES` | No | Extra connect attempts after the first failure; default `2` |
| `RESEND_API_KEY` | For Resend | Server-side only; alternative to SMTP when `EMAIL_PROVIDER=resend` |
| `VITE_API_BASE_URL` | Frontend build | Optional frontend API base; defaults to `/api`; never put secrets in frontend variables |
| `APP_ENV` | Yes | `production`. Values are trimmed/lowercased; any value other than `development` disables API docs. Managed Vercel production/preview runtimes fail closed even if this is omitted. |
| `ACCESS_TOKEN_MINUTES` | No | Default `30` |
| `CORS_ORIGINS` | Recommended | Your production origin(s) |
| `LOGIN_RATE_LIMIT` | No | Default `12` |
| `LOGIN_RATE_WINDOW_SECONDS` | No | Default `300` |
| `APP_TIMEZONE` | No | Calendar timezone for the monthly audit cleanup; default `Asia/Kolkata` |
| `CRON_SECRET` | Yes for cleanup | Random 16+ character string; Vercel sends it as a Bearer token to cron endpoints |
| `PASSWORD_RESET_URL_BASE` | Yes for password recovery | Deployed website origin with HTTPS, e.g. `https://your-app.vercel.app` |
| `EMAIL_PROVIDER` | Yes for password recovery | `smtp` (Brevo), `resend`, or `none` |
| `EMAIL_FROM` | Yes for password recovery | Verified sender address; must be verified in Brevo |
| `EMAIL_FROM_NAME` | No | Defaults to `FacultyInsight` |
| `SMTP_HOST` | Yes for SMTP | Brevo: `smtp-relay.brevo.com` |
| `SMTP_PORT` | No | Brevo STARTTLS port `587` (default `587`) |
| `SMTP_USERNAME` | Yes for SMTP | Brevo SMTP login (server-side only) |
| `SMTP_PASSWORD` | Yes for SMTP | Brevo SMTP key (server-side only; never commit) |
| `SMTP_USE_TLS` | No | Default `true`; required in production unless `SMTP_USE_SSL=true` |
| `SMTP_USE_SSL` | No | Default `false` (implicit TLS; usually port 465) |
| `PASSWORD_RESET_TOKEN_MINUTES` | No | Default `30` |
| `PASSWORD_RESET_RATE_LIMIT` | No | Default `5` requests per IP per window |
| `PASSWORD_RESET_RATE_WINDOW_SECONDS` | No | Default `900` |
| `PASSWORD_RESET_ACCOUNT_LIMIT` | No | Default `3` reset emails per account per window |

### 17.4.1 Password recovery email on Vercel (Brevo SMTP)

1. In **Brevo → Senders, Domains & Dedicated IPs**, verify the sender address
   that will receive replies and be used in `EMAIL_FROM`.
2. In **Brevo → SMTP & API → SMTP**, copy the SMTP server
   (`smtp-relay.brevo.com`), port `587`, SMTP login and create an SMTP key.
3. In **Vercel → your project → Settings → Environment Variables**, add the
   following for the **Production** environment only (do not reuse production SMTP credentials or production reset URLs in Preview; configure Preview separately or leave Preview recovery disabled):
   `APP_ENV=production`,
   `PASSWORD_RESET_URL_BASE=https://<your-production-domain>`,
   `EMAIL_PROVIDER=smtp`,
   `EMAIL_FROM=<verified-sender>`,
   `EMAIL_FROM_NAME=FacultyInsight`,
   `SMTP_HOST=smtp-relay.brevo.com`,
   `SMTP_PORT=587`,
   `SMTP_USERNAME=<Brevo SMTP login>`,
   `SMTP_PASSWORD=<Brevo SMTP key>`,
   `SMTP_USE_TLS=true`,
   `SMTP_USE_SSL=false`.
   Also ensure `CORS_ORIGINS` includes `https://<your-production-domain>`.
4. Redeploy after changing environment variables (Vercel does not apply new
   variables to existing deployments).
5. Verify `GET https://<your-production-domain>/api/auth/password-reset/availability`
   returns `email_configured: true` and `provider: "smtp"`, then test one reset
   with a controlled mailbox.

Never add SMTP credentials to frontend variables, source code, documentation or
chat messages. Local mail catchers and `localhost` reset URLs are rejected by
the backend when `APP_ENV=production`; never use the local catcher in
production.

### 17.4.2 Preview vs Production environment separation

Vercel environment variables can be scoped independently to **Production**, **Preview** and **Development**. Actual scoping in the Vercel project is **NOT TESTED** in this documentation remediation; verify it in the Vercel dashboard before creating Preview deployments. Do not inspect or paste values into tickets/chat.

**Why separation is mandatory:** `backend/app/core/config.py` maps Vercel `VERCEL_ENV=production` **and** `VERCEL_ENV=preview` (or `VERCEL=1` without an explicit development `VERCEL_ENV`) to effective `APP_ENV=production`. Preview therefore disables `/docs`, `/redoc`, `/openapi.json`, enables HSTS, enforces production validation (JWT/SMTP/reset URL checks) and runs `ensure_runtime_schema()` on its first database-backed request. If Preview has the production `DATABASE_URL`/`DB_*` credentials, a Preview deployment can apply production migrations or otherwise mutate production data.

**Required variable split (names only):**

| Variable names | Production scope | Preview scope |
|---|---|---|
| `DATABASE_URL` (or `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` if used) | Production Neon database only | **Separate isolated Neon branch/database** (never production); if using `DB_*` fallback, set a complete separate set for Preview |
| `JWT_SECRET_KEY` | Production-only random secret | Separate random Preview secret; never reuse production or local secret |
| `CRON_SECRET` | Set for production cron cleanup | Do not reuse production secret; omit unless deliberately testing a preview-only secret (Vercel crons run on Production; preview deployments do not execute them) |
| `APP_ENV` | `production` | `production` (Preview fails closed to production even if omitted) |
| `APP_TIMEZONE`, `ACCESS_TOKEN_MINUTES`, `LOGIN_RATE_LIMIT`, `LOGIN_RATE_WINDOW_SECONDS`, `DB_CONNECT_TIMEOUT`, `DB_CONNECT_RETRIES` | Production values | Same defaults or preview-specific values; no production secrets |
| `CORS_ORIGINS` | Production origin(s) only | Preview origin(s) only; do not include production origin unless intentionally needed |
| `PASSWORD_RESET_URL_BASE` | Production HTTPS origin | Preview HTTPS origin if preview recovery is needed; never point preview links at production |
| `EMAIL_PROVIDER`, `EMAIL_FROM`, `EMAIL_FROM_NAME`, `RESEND_API_KEY`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_USE_TLS`, `SMTP_USE_SSL` | Production email configuration | Prefer `EMAIL_PROVIDER=none` or a safe isolated preview sender; never reuse production SMTP/Resend credentials or send real mail to real users from Preview |
| `PASSWORD_RESET_TOKEN_MINUTES`, `PASSWORD_RESET_RATE_LIMIT`, `PASSWORD_RESET_RATE_WINDOW_SECONDS`, `PASSWORD_RESET_ACCOUNT_LIMIT` | Production values | Same defaults or preview-specific values |
| `VITE_API_BASE_URL` | Optional `/api` default or production API base | Optional preview-safe value; it is a build-time frontend variable, not a secret |

**Operational checks (read-only):**
- Confirm Preview has its own database and cannot reach production Neon credentials.
- Confirm Preview does not have production `JWT_SECRET_KEY`, `CRON_SECRET`, SMTP/Resend credentials or production `PASSWORD_RESET_URL_BASE`.
- Treat every Preview deployment as production-hardened for docs and validation; remember that opening any DB-backed Preview API route (including `/api/auth/setup-status`) triggers runtime schema upgrades against Preview's configured database.
- `vercel.json` defines the production cron schedule; preview deployments do not run it.

Generate a secret:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Do not reuse the local development secret. Do not commit any of these values.

## 17.5 Deploy

1. Push to `main`.
2. Vercel builds automatically.
3. Confirm the build installs `backend/requirements.txt` and builds `frontend/dist`.
4. Open the deployment URL.

If you deploy manually, ensure the Vercel project root is the repository root and `vercel.json` is present.

## 17.6 Verify the deployment

| Check | Expected |
|-------|----------|
| `GET /health` | `200`, `{"status":"ok",...}` |
| `GET /health/db` | `200`, `{"database":"connected"}` |
| `/docs`, `/redoc`, `/openapi.json` | **404/disabled** unless `APP_ENV=development`; Vercel production/preview fail closed |
| `/setup` | Protected admin setup only while no admin exists; after setup, `/api/auth/setup-status` reports `{"completed":true}` and further `POST /api/auth/admin/setup` calls return `403` |
| Login as admin | Dashboard loads |
| Student flow | Offerings appear after selections + period |

`/health/db` is a quick way to confirm the Neon connection from the serverless function. It runs only `SELECT 1` and does **not** trigger or verify runtime schema upgrades.

## 17.7 First production administrator

`database/seed.sql` creates **no users**. `GET /api/auth/setup-status` publicly reports whether any administrator exists, and `POST /api/auth/admin/setup` is public and creates the first administrator whenever the `admins` table is empty (serialized by an advisory lock; after the first admin exists it returns `403`). **Never leave an admin-less production deployment publicly reachable**, or the first caller to `/setup` can claim the administrator account.

**Preferred secure release procedure (operator CLI before public exposure):**
1. Complete the database preflight, backup and migration steps in [06 — Migrations and Seeding §6.10](./06-migrations-and-seeding.md#610-migration-safety-and-rollback) and deploy the release. Keep the deployment restricted (Vercel Deployment Protection, IP allowlist or maintenance gate) until step 4.
2. Ensure the schema/seed and migrations have been applied. `python -m app.scripts.create_admin` inserts into `admins` directly and does **not** call `ensure_runtime_schema()`; load `schema.sql`/`seed.sql` and let/verify runtime migrations run first.
3. From `backend/`, in a trusted operator environment with the production `DATABASE_URL` (and required `JWT_SECRET_KEY` for app settings) supplied securely without printing values, run:
   ```powershell
   cd backend
   python -m app.scripts.create_admin --name "Department Administrator" --email admin@example.edu
   ```
   Enter the password at the hidden `getpass` prompt. Omit `--password` so the password is not captured in shell history; never store credentials in source files, docs or chat. Use a unique strong password.
4. Verify `GET https://<production-domain>/api/auth/setup-status` returns `{"completed": true}`, confirm a second `POST /api/auth/admin/setup` is refused (`403`), sign in as the administrator, verify the dashboard, and only then remove the temporary access restriction. Delete any temporary recovery file and do not leave credentials on disk.

**Alternative: `/setup` under temporary protection:**
1. Before opening `/setup` to anyone, enable Vercel Deployment Protection, an IP allowlist or a maintenance gate so only the operator can reach the deployment.
2. Open `https://<production-domain>/setup` once over HTTPS, create the administrator with a unique strong password, and sign in.
3. Verify setup status is `completed: true` and further setup submissions fail with `403`; remove the temporary restriction and delete any temporary recovery file.

If an administrator already exists unexpectedly, treat it as a security incident: investigate audit/admin records and use the operator recovery procedure ([11 — Administrator Guide §11.9](./11-administrator-guide.md#119-administrator-recovery)) rather than creating another initial admin.

## 17.8 Updating production

Schema changes must stay additive and forward-only. `ensure_runtime_schema()` does **not** run during build/startup; it runs on the first database-backed request after the new code is live (for example `GET /api/auth/setup-status` or the first login). `/health/db` only runs `SELECT 1`. Each version commits independently; failures are logged and retried on the next request while earlier versions remain applied, so a deployment can be partially migrated.

1. Confirm explicit owner approval; freeze schema-affecting changes.
2. Complete the production preflight in [06 — Migrations and Seeding §6.10](./06-migrations-and-seeding.md#610-migration-safety-and-rollback): baseline versions, `011`/`013`/`014` prechecks, and a verified Neon snapshot or `pg_dump` restore test.
3. Verify Production/Preview env separation ([§17.4.2](#1742-preview-vs-production-environment-separation)) and first-admin procedure ([§17.7](#177-first-production-administrator)).
4. Merge/deploy to `main` (or manually trigger the approved release). Deploy code and `013` migration together; pre-`013` code cannot safely run after `013`.
5. Trigger one safe DB-backed request (e.g. `GET /api/auth/setup-status` or login) and monitor Vercel function logs for `Could not apply the faculty self-selection schema upgrade` or schema errors. Do not rely on `/health` or `/health/db` to trigger or verify migrations.
6. Run the post-migration SQL checks in [06 §6.10](./06-migrations-and-seeding.md#610-migration-safety-and-rollback): expected versions in `schema_migrations`, `011`/`013` constraints/columns, `014` index and no duplicate `UPPER(student_id)`, plus `/health`, `/health/db`, docs `404`, admin login and a read-only dashboard smoke test.
7. Confirm audit cleanup/cron settings (`CRON_SECRET`, `APP_TIMEZONE`) if this release enables scheduled cleanup.

## 17.9 Rollback

- **Code:** redeploy a previous Vercel deployment from the dashboard. Do not roll application code back below `013` after `013` has been applied: pre-`013` code cannot safely handle former-faculty completion ownership, and the one-owner constraint rejects orphaned rows. Prefer a forward fix.
- **Database:** migrations are forward-only with no destructive down-migrations. Restore from the pre-deployment Neon snapshot or verified `pg_dump` backup if necessary; restoring loses writes made after the backup and requires the verified restore procedure. Do not manually drop `013` columns/constraints on a live database.
- **Partial migration:** because each version commits independently, a failure can leave earlier versions applied. Re-running is idempotent for applied versions; resolve failing precheck rows with explicit approval and a fresh backup, or restore the snapshot and ship a forward fix.
- **Selections/accounts:** deactivate rather than delete.

## 17.10 Docker Compose (not supported for this release)

Docker Compose files remain in the repository for local experimentation only. **Docker is not a supported deployment path for this release.** Do not use `docker compose up --build` for production; the supported path is Vercel + Neon above, or the direct local PostgreSQL/backend/frontend setup in [16 — Installation on Windows](./16-installation-on-windows.md).

Known defects in the current files (documented, not modified in this phase; confirmation is required before changing Docker files):

| Area | Defect |
|---|---|
| Frontend image | `frontend/Dockerfile` never copies `frontend/nginx.conf`, so default Nginx has no `/api/` reverse proxy to `backend:8000` and no SPA `try_files ... /index.html` fallback; deep links and API calls fail. |
| Database initialization | The `db` service mounts only `postgres_data`; it does **not** mount `database/schema.sql` or `database/seed.sql` into `/docker-entrypoint-initdb.d/`. A fresh compose database has no application tables, and runtime schema bootstrap assumes base tables exist. |
| Credentials | Compose and `backend/Dockerfile` retain default `postgres`/`postgres` database credentials. `JWT_SECRET_KEY` is now required via `${JWT_SECRET_KEY:?...}` (no hardcoded `change-me-in-production`) and fails fast when unset. |
| Network exposure | Backend `8000:8000` and frontend `5173:80` are published directly; TLS/reverse-proxy and origin restrictions are not configured. |

If the owner later confirms Docker is an intended deployment path, the smallest safe fix set must be scoped and reviewed first (copy `nginx.conf` into the image, initialize/mount schema+seed safely or document an init job, remove default DB credentials/require secrets, restrict published ports/TLS) and tested before use. Until then, treat this path as unsupported.

## 17.11 Operational checklist

### Before go-live
- [ ] `APP_ENV=production`
- [ ] Strong `JWT_SECRET_KEY` (unique per environment; not `change-me` or local dev)
- [ ] Neon `DATABASE_URL` set and tested (Production); Preview uses an isolated database and separate secrets
- [ ] Schema + seed loaded; baseline `schema_migrations` recorded
- [ ] Verified Neon snapshot or `pg_dump` restore test completed
- [ ] `011`/`013`/`014` prechecks return zero invalid rows/duplicates
- [ ] First admin created via operator CLI or protected `/setup`; setup-status completed
- [ ] CORS restricted to real origin(s)
- [ ] `/docs`, `/redoc`, `/openapi.json` disabled (`404`)
- [ ] `CRON_SECRET` set if audit cleanup enabled; `APP_TIMEZONE` confirmed
- [ ] Password recovery/email variables validated if enabled (`PASSWORD_RESET_URL_BASE` HTTPS, public SMTP/TLS)
- [ ] Backup schedule configured and restore tested
- [ ] Post-deployment `schema_migrations`/catalog/log checks planned

### After go-live
- [ ] `/health` and `/health/db` green
- [ ] Admin login works
- [ ] Faculty approval flow works
- [ ] Student feedback flow works end to end
- [ ] CSV and PDF exports download
- [ ] Audit log records actions

## 17.12 Cost and limits

- Vercel serverless functions have a **30-second** limit here. Large PDF exports or slow Neon cold starts can approach it.
- Neon free tiers may suspend idle databases; the first request after idle can be slower.
- The login rate limiter is per instance, not global.
- Reports are generated in memory; very large departments may need streaming.

## 17.13 Related documents

- [02 — System Architecture](./02-system-architecture.md)
- [06 — Migrations and Seeding](./06-migrations-and-seeding.md)
- [15 — Security and Privacy](./15-security-and-privacy.md)
- [19 — Troubleshooting](./19-troubleshooting.md)

## 17.14 Scheduled audit-log cleanup

Audit logs are retained for the current calendar month. A Vercel Cron request
runs daily at 18:30 UTC (00:00 `Asia/Kolkata` by default) and deletes only the
previous calendar month's `audit_logs` rows. The job is idempotent: a unique
`audit_cleanup_runs.period_key` plus a transaction advisory lock makes duplicate
deliveries a no-op, and a failed run is retried on the next daily invocation.

| Setting | Value | Notes |
|---|---|---|
| `CRON_SECRET` | random string (16+ chars) | Required. Vercel sends it as `Authorization: Bearer <value>`. When unset, `/api/cron/audit-cleanup` returns 404. |
| `APP_TIMEZONE` | `Asia/Kolkata` (default) | Calendar boundaries for the retention window. |
| `vercel.json` `crons` | `/api/cron/audit-cleanup`, `30 18 * * *` | UTC schedule. Daily so a failed run can retry. |

Cron jobs run against the **production** deployment; preview deployments do not
execute them. After the first production cleanup, the administrator Audit log
section shows the last successful month and the next monthly boundary.

---

**Next:** [18 — Testing →](./18-testing.md)
