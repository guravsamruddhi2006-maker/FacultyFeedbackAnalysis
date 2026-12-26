# 18 — Testing

> **FacultyInsight** · Documentation set · [Back to index](../README.md#documentation-index)

This page documents the test suites, how to run them, and the results of the last local run.

## 18.1 Test inventory

### Backend (`backend/tests/`)

| File | Focus |
|------|-------|
| `test_auth.py` | Registration, login, token, password rules |
| `test_admin_catalog.py` | Catalog CRUD and constraints |
| `test_admin_recovery.py` | Operator recovery CLI |
| `test_analytics.py` | Analytics endpoints |
| `test_analytics_engine.py` | Aggregation and insight logic |
| `test_audit_cleanup.py` | Monthly audit-log retention job |
| `test_branding.py` | Branding configuration |
| `test_completion.py` | Completion tracker, roster authorization, anonymous completed history across student and faculty deletion, and fail-loud ownership checks |
| `test_data_lifecycle.py` | Graduation/departure, same-admin export ownership, 30-minute export expiry, permanent student/faculty deletion, historical labels, rollback, FK integrity, analytics preservation, legacy guards, open-period blockers and audit scrubbing |
| `test_faculty_isolation.py` | Faculty can only see their own data |
| `test_faculty_selections.py` | Selection and request rules |
| `test_former_faculty_analytics.py` | Former-faculty analytics filter/detail, stored reports and CSV/PDF labels without deleted identity |
| `test_legacy_cleanup.py` | Legacy Phase 1 preview, export leakage/recovery verification, explicit export/confirmation/acknowledgement cleanup, open-period blockers and preservation |
| `test_migrations.py` | Fresh vs upgraded schema parity, migration numbering/tracking through 014, idempotency, fail-loud invalid legacy rows and legacy USN preservation/case-insensitive uniqueness |
| `test_docs_exposure.py` | `/docs`, `/redoc` and `/openapi.json` disabled outside development and fail-closed Vercel environment detection |
| `test_usn_validation.py` | Empty/malformed USN rejection, normalization, duplicate/case-variant conflicts, unknown USNs, legacy row preservation and password-reset/admin/enrollment validation |
| `test_auth_security.py` | One-time admin setup, unauthenticated rejection, role restrictions and response/log secret-leak checks |
| `test_ml_insights.py` | Sentiment, topics, insights |
| `test_password_reset.py` | Password recovery flow |
| `test_pending_students.py` | Section-aware pending-student lists |
| `test_performance_reports.py` | Semester performance report lifecycle |
| `test_rate_limit.py` | Login limiter |
| `test_reports.py` | CSV/PDF generation |
| `test_sections.py` | Registration, dashboards, roster and reporting by section |
| `test_sentiment_labels.py` | Sentiment label mapping |
| `test_student_feedback.py` | Submission, validation, editing |

`conftest.py` creates the schema once per session from `database/schema.sql` and truncates/reseeds between tests.

### Frontend (`frontend/src/`)

| File | Focus |
|------|-------|
| `pages/AuthPages.test.tsx` | Login/registration forms |
| `components/PasswordInput.test.tsx` | Password visibility toggle |
| `components/ProtectedRoute.test.tsx` | Role-based route guard |
| `pages/admin/AdminDataLifecycle.test.tsx` | Permanent deletion tabs, counts, export gating and metadata verification, typed confirmation, historical label, result and cleanup history, legacy preview/cleanup confirmations |
| `pages/admin/AdminDashboard.test.tsx` | Live/former faculty filter, historical detail panel and report export forwarding |
| `pages/faculty/FacultyPerformanceReports.test.tsx` | Former-faculty labels and verbatim-comment wording |
| `pages/faculty/FacultyCompletion.test.tsx` | Completion tracker and pending-student privacy |
| `pages/faculty/FacultySentimentLabels.test.tsx` | Sentiment label rendering |
| `pages/faculty/PendingStudentFeedback.test.tsx` | Pending-student view |
| `pages/admin/AdminFacultyAssignments.test.tsx` | Faculty assignment section rules |
| `pages/student/FeedbackForm.test.tsx` | Feedback form validation |
| `pages/PasswordResetPages.test.tsx` | Password recovery flow and USN validation |
| `pages/admin/AdminStudentValidation.test.tsx` | Admin student create and roster USN validation, normalization and duplicate errors |
| `lib/*.test.ts` | PWA, sentiment and WhatsApp helpers |

Vitest runs in a `jsdom` environment with `@testing-library/react`. The current suite has 18 test files and 89 tests.

### End-to-end (optional)

`frontend/playwright.config.ts` exists for Playwright. E2E tests are not part of the default suite. The config starts only the Vite dev server; it does not start the backend or provision a database.

Current lifecycle browser-E2E gaps:

- No repository E2E seed creates the fixture accounts and per-test rows used by `frontend/e2e/deep/**`. `conftest.py` seeds only inside pytest by dropping/truncating the test schema, and `seed_demo.py` uses different demo credentials.
- The checked-in deep specs depend on extra local data that `conftest.py` does not create (for example a four-student CS501 roster and CS504), so they are not reproducible from the repository alone.
- The lifecycle flows permanently delete student/faculty rows and mutate feedback, answers, `completion_history` and audit rows. They need a dedicated disposable database and `--workers=1`; `playwright.config.ts` currently enables `fullyParallel` and does not enforce worker count.
- `backend/.env` can point at a remote database. Starting uvicorn without an explicit local `DATABASE_URL` is unsafe.
- The frontend component tests cover the lifecycle UI with mocked API calls, but there is no browser-level proof of student preview/export, student deletion confirmation, faculty deletion plus former-faculty history, legacy cleanup export/confirmations, or former-faculty dashboard filtering/detail. Playwright was not run for the latest lifecycle-hardening change.

## 18.2 Backend tests

### One-time test database

```powershell
psql -U postgres -c "CREATE DATABASE faculty_feedback_test;"
```

The suite creates its own schema, so it does not need `schema.sql` loaded first.

### Run

From the repository root, with the virtual environment active:

```powershell
$env:DATABASE_URL="postgresql://postgres:<local-password>@localhost:5432/faculty_feedback"
$env:TEST_DB_NAME="faculty_feedback_test"
python -m pytest backend\tests -q
```

### Why the test URL is set explicitly

If a developer's `.env` contains a remote production `DATABASE_URL`, the settings object will use it and the suite may hang trying to reach a remote host (or, worse, touch real data). In PowerShell, `$env:DATABASE_URL=""` removes the variable instead of blanking it, so dotenv re-loads the remote value from `.env`. Set an explicit local URL for the test process, URL-encoding any special characters in the password.

The test fixture also refuses to connect to a non-local host before it drops or recreates the schema, so a remote value fails fast instead of risking data. This is a test-process override only; it does not change `.env` or application code.

### Last local result

```text
294 passed
```

Environment: local PostgreSQL 18, isolated test database `faculty_feedback_test`. One deprecation warning from Starlette's `TestClient` about `httpx`; it does not affect results.

## 18.3 Frontend tests

```powershell
cd frontend
npm test
```

Or with the compact reporter:

```powershell
npm test -- --reporter=dot
```

### Last local result

```text
Test Files  18 passed (18)
Tests       89 passed (89)
```

The suite includes the administrator lifecycle cleanup UI (wording, counts, export gating, typed confirmation, historical faculty label, result and cleanup history, legacy preview/cleanup acknowledgements), the admin dashboard's live/former faculty filter and export forwarding, former-faculty report labels, auth screens and password-input components. Vitest's environment note about creating `jsdom` per test file is informational and not a failure.

## 18.4 Type check and production build

```powershell
cd frontend
npm run build
```

This runs `tsc --noEmit` and then `vite build`. The last local run completed successfully and produced `frontend/dist`.

## 18.5 Full local verification sequence

```powershell
# 1. backend tests
$env:DATABASE_URL="postgresql://postgres:<local-password>@localhost:5432/faculty_feedback"
$env:TEST_DB_NAME="faculty_feedback_test"
python -m pytest backend\tests -q

# 2. frontend unit tests
cd frontend
npm test -- --reporter=dot

# 3. type check + build
npm run build
```

Expected: 294 backend tests pass, 89 frontend tests pass, build succeeds.

## 18.6 What the tests cover

| Area | Covered |
|------|---------|
| Registration and login for all roles | Yes |
| Password strength and hashing | Yes |
| JWT issue and rejection | Yes |
| Role isolation (faculty/student) | Yes |
| Catalog CRUD and conflicts | Yes |
| Selection and request rules | Yes |
| Feedback validation and duplicates | Yes |
| Feedback editing window | Yes |
| Analytics and insights | Yes |
| Sentiment and topics | Yes |
| CSV/PDF reports | Yes |
| Completion counts, roster authorization, privacy and pending PDF | Yes |
| Section A/B registration, cross-section denial, section-scoped completion, pending lists and reports | Yes |
| Legacy `NULL` sections never treated as Section A | Yes |
| WhatsApp reminder content and encoding | Yes |
| PWA manifest, icons, service worker and offline shell | Yes |
| Responsive sign-in layout at 320–1920 px (Playwright) | Yes |
| Rate limiting | Yes |
| Admin recovery | Yes |

## 18.7 What the tests do **not** cover

- Browser rendering beyond component tests and the public responsive/PWA Playwright spec.
- Real Vercel serverless behaviour (cold starts, 30-second limit).
- Neon network failures.
- Load/performance testing.
- Security scanning or penetration testing.
- Multi-department scenarios (out of scope).

## 18.8 Interpreting failures

| Symptom | Likely cause |
|---------|--------------|
| Tests hang or refuse to start | `DATABASE_URL` points to a remote host — set an explicit local URL |
| `database ... does not exist` | Create `faculty_feedback_test` |
| `password authentication failed` | Wrong local `DB_PASSWORD` |
| Port/integration errors | Local PostgreSQL not running |
| Frontend test cannot find DOM | `jsdom`/setup file missing |
| Build fails on types | A TypeScript change broke a contract |

## 18.9 Adding a test

### Backend

1. Create `backend/tests/test_<area>.py`.
2. Use the existing fixtures (`client`, authenticated users, seeded data).
3. Assert on status codes and response bodies.
4. Run the full suite, not just the new file, to catch regressions.

### Frontend

1. Create `*.test.tsx` next to the component or in `src/pages`.
2. Render with the providers the component needs (`MemoryRouter`, `ToastProvider`, `AuthProvider`).
3. Use `@testing-library/user-event` for interactions.
4. Run `npm test`.

Do not weaken or skip existing tests to make a change pass. Fix the cause.

## 18.10 CI note

There is no CI pipeline configured in the repository. The commands above are run manually. If you add CI, provision a PostgreSQL service, set `TEST_DB_NAME`, and point `DATABASE_URL` at the local test service. The suite refuses non-local hosts.

## 18.11 Related documents

- [16 — Installation on Windows](./16-installation-on-windows.md)
- [19 — Troubleshooting](./19-troubleshooting.md)
- [20 — Known Limitations](./20-known-limitations.md)

---

**Next:** [19 — Troubleshooting →](./19-troubleshooting.md)
