# Password recovery

FacultyInsight supports self-service password recovery for all three roles:
students (USN), faculty (email) and administrators (email). The feature is
additive: existing sign-in, registration, approval and authorization behaviour
is unchanged.

## How it works

1. The user opens **Forgot password?** on the sign-in page and picks a role.
2. The API always answers with the same message, whether or not an account
   matched:

   > If an account matches the information provided, password recovery
   > instructions will be sent.

3. When an account matches and email delivery is configured, the API creates a
   single-use token, stores only its SHA-256 hash, and emails a link to
   `/reset-password?token=...`.
4. The link is valid for `PASSWORD_RESET_TOKEN_MINUTES` (default 30) and can be
   used once. Opening it lets the user choose a new password, which is hashed
   with the same bcrypt routine used everywhere else.
5. On success the token is marked used, every other outstanding token for that
   account is invalidated, and an `password.reset` audit row is written.

Students do not have an email address in the original schema. They sign in with
a USN, so password recovery uses an optional **recovery email** stored on the
student account. An administrator sets it from **Administrator → Students**
(create or edit). A student without a recovery email cannot receive a reset
link; the API still returns the generic response.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/auth/password-reset/availability` | Public, non-sensitive: is email delivery configured, which provider, token lifetime. |
| `POST` | `/api/auth/password-reset/request` | `{ role, identifier, recovery_email? }` → always `202` with the generic message. |
| `POST` | `/api/auth/password-reset/confirm` | `{ token, new_password, confirm_password }` → `200` on success, `400` for an invalid, expired or reused token. |

`identifier` is the USN for students and the email address for faculty and
administrators. Student USNs are trimmed, uppercased and validated against the
10-character institutional format (`^[0-9][A-Z]{2}[0-9]{2}[A-Z]{2}[0-9]{3}$`,
for example `4UB26CS001`) before lookup; malformed or empty USNs return `422`.
`recovery_email` is only read for students.

## Configuration

Set these in `.env` locally, and in the Vercel project for Preview/Production.
Never commit real secrets or paste SMTP passwords/API keys into chat or reports.

| Variable | Required | Notes |
| --- | --- | --- |
| `PASSWORD_RESET_URL_BASE` | Yes in production | Public origin of the SPA, e.g. `https://your-app.vercel.app`. Required in production; must be HTTPS and non-local. The API refuses to build a link from an untrusted `Host`/`Origin` header in production. |
| `EMAIL_PROVIDER` | Yes | `smtp`, `resend` or `none` (default). Production password recovery uses `smtp` with Brevo. |
| `EMAIL_FROM` | Yes | Verified sender address (for Brevo, a sender verified in Brevo). |
| `EMAIL_FROM_NAME` | No | Display name, defaults to `FacultyInsight`. |
| `RESEND_API_KEY` | For Resend | Server-side only; never exposed to the frontend. |
| `SMTP_HOST`, `SMTP_PORT` | For SMTP | Brevo: `smtp-relay.brevo.com` and `587`. Default port 587. |
| `SMTP_USERNAME`, `SMTP_PASSWORD` | Yes in production SMTP | Brevo SMTP login and SMTP key. Leave blank only for a local development catcher. |
| `SMTP_USE_TLS` | No | STARTTLS, default `true`. Required in production unless `SMTP_USE_SSL=true`. |
| `SMTP_USE_SSL` | No | Implicit TLS (usually port 465), default `false`. |
| `PASSWORD_RESET_TOKEN_MINUTES` | No | Default 30. |
| `PASSWORD_RESET_RATE_LIMIT` | No | Requests per IP per window, default 5. |
| `PASSWORD_RESET_RATE_WINDOW_SECONDS` | No | Default 900. |
| `PASSWORD_RESET_ACCOUNT_LIMIT` | No | Reset emails per account per window, default 3. |

With `EMAIL_PROVIDER=none` (or missing sender/key/host), the API does not
create a token and does not claim delivery. The recovery page shows a warning
that email delivery is not configured.

### Brevo SMTP (production)

Use the Brevo SMTP relay with a verified sender address:

```env
APP_ENV=production
PASSWORD_RESET_URL_BASE=https://your-app.vercel.app
EMAIL_PROVIDER=smtp
EMAIL_FROM=your-verified-sender@example.com
EMAIL_FROM_NAME=FacultyInsight
SMTP_HOST=smtp-relay.brevo.com
SMTP_PORT=587
SMTP_USERNAME=your-brevo-smtp-login
SMTP_PASSWORD=your-brevo-smtp-key
SMTP_USE_TLS=true
SMTP_USE_SSL=false
```

The backend sends over SMTP with STARTTLS and authenticates with
`SMTP_USERNAME`/`SMTP_PASSWORD`. Credentials exist only in server environment
variables; they are never returned by the API or included in frontend bundles.
SMTP failures are caught and logged without passwords, reset tokens or full
reset URLs, and the request endpoint still returns the generic message.

### Production safety guards

In production the backend rejects unsafe email configuration:

- `SMTP_HOST` cannot resolve to localhost, loopback, private or local-only names
  (a local mail catcher cannot be used).
- SMTP requires STARTTLS or implicit TLS plus a username and password.
- `PASSWORD_RESET_URL_BASE` must be an absolute public `https://` URL.
- Missing email configuration is reported by `/api/auth/password-reset/availability`
  as `email_configured: false`, and the UI shows the warning instead of
  pretending an email was sent.

### Local development email catcher

For local integration tests, run a local SMTP catcher on `127.0.0.1:1025` and
set `SMTP_HOST=127.0.0.1`, `SMTP_PORT=1025`, `SMTP_USE_TLS=false`,
`SMTP_USE_SSL=false` with blank credentials and `APP_ENV=development`. Store
caught messages only in a local temp directory; never expose them through an
API. The production guards above reject this configuration when
`APP_ENV=production`.

## Security properties

- 256-bit tokens from `secrets.token_urlsafe(32)`; only SHA-256 hashes stored.
- Single use enforced by an atomic `UPDATE ... WHERE used_at IS NULL AND
  expires_at > now()`.
- A token row references exactly one account through a foreign key, so a client
  cannot redirect a reset to another role or account.
- Request endpoint returns an identical body/status for known and unknown
  accounts.
- Per-IP and per-account rate limits.
- The reset link base is never taken from an untrusted header in production.
- Passwords, tokens and provider credentials are never logged.
- Existing JWT authentication and role guards are untouched.

## Database

Migration `005_password_recovery.sql` (also applied idempotently at runtime)
adds:

- `students.recovery_email VARCHAR(160)` plus a partial unique index;
- `password_reset_tokens` with one nullable FK per role, a check constraint that
  exactly one owner is set, `token_hash` (unique), `expires_at`, `used_at`,
  `request_ip` and `created_at`, plus indexes.

It never drops, truncates or rewrites existing rows or passwords.
