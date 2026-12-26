# 20 — Known Limitations

> **FacultyInsight** · Documentation set · [Back to index](../README.md#documentation-index)

Honest scope boundaries. These are deliberate trade-offs or known gaps, not hidden defects.

## 20.1 Product scope

| Limitation | Detail |
|------------|--------|
| Single department | Designed around one CSE department. Multi-department tenancy is not implemented. |
| No admin assignment of subjects | Faculty declare their own teaching load; admins approve requests but do not assign. |
| No notifications | No email, SMS or push. Users must check the app. |
| No chat or messaging | Not a communication platform. |
| No native mobile app | Responsive web app, installable as a PWA; not an APK or App Store listing. |
| English only | UI and NLP are English. |
| No offline data entry | The app shell and an offline page are cached, but feedback, rosters and reports require network access. |

## 20.2 AI / ML

| Limitation | Detail |
|------------|--------|
| Sentiment is a lexicon baseline | `lexicon-v1` is rule-based and explainable, not a validated model. |
| TF-IDF classifier inactive | Metadata says `"validated": false`; accuracy on the tiny sample is 0.3333. |
| No sarcasm/irony handling | Negation is only checked in a three-token window. |
| No calibrated confidence | The reported `confidence` is a heuristic strength score. |
| Topic counts overlap | A comment can match several topics. |
| Keyword extraction is frequency-based | Not TF-IDF at request time. |
| No generative AI | No LLM summaries, chatbots or auto-written reports. |

## 20.3 Analytics

| Limitation | Detail |
|------------|--------|
| Small-sample noise | Below 3 responses, no strength/weakness is declared. |
| Averages hide spread | Distribution must be read alongside the mean. |
| No statistical significance testing | No p-values or confidence intervals. |
| No causal inference | Trends are descriptive. |
| No per-question weighting | Every question contributes equally. |
| No cohort comparison by student group | No demographic breakdowns (which also protects privacy). |

## 20.4 Security and operations

| Limitation | Detail |
|------------|--------|
| Rate limiter is per process | On Vercel it is per warm instance, not global. |
| No token revocation list | JWTs remain valid until expiry (30 min default). Logout is client-side. |
| No MFA | Single-factor passwords. |
| No SSO / LDAP | Local accounts only. |
| No password-reset email | Recovery is operator-only. |
| No WAF | Relies on the host's protections. |
| No automated vulnerability scanning | Manual review only. |
| No CI pipeline | Tests run manually. |

## 20.5 Database and migrations

| Limitation | Detail |
|------------|--------|
| Forward-only migrations | No destructive down-migrations; `006`–`014` replace some constraints/indexes and `013` is code-coupled. Restore snapshot/`pg_dump` or ship a forward fix. |
| Runtime upgrade on first request | Adds latency to the first request after a cold start; failures are logged and retried while earlier committed versions remain applied (partial upgrade possible). `/health/db` does not verify migrations. |
| No partitioning/archiving | Feedback grows in one table. |
| No read replica | All queries hit the primary. |
| Reports generated in memory | Very large exports can hit the 30-second serverless limit. |

## 20.6 Deployment

| Limitation | Detail |
|------------|--------|
| 30-second function limit | Long reports may time out on Vercel. |
| Cold starts | Serverless latency after idle. |
| Neon free-tier suspend | First request after idle is slower. |
| Single region | No multi-region failover. |
| Docker Compose is not supported for this release | Local experimentation only; the image/config defects are documented in [17 — Deployment §17.10](./17-deployment.md#1710-docker-compose-not-supported-for-this-release). Use Vercel + Neon for production. |

## 20.7 Anonymity limits

- `feedback.student_id` is stored to enforce one submission per offering while the student account exists. It is not exposed by any endpoint, and it is cleared to `NULL` on permanent student deletion.
- In a very small class, a distinctive free-text comment may be recognisable even without an identifier.
- Historical comments are preserved verbatim on deletion and are never automatically deleted or redacted. They may contain a name, USN, email, phone number or other identifying detail typed by the student; see the comment-privacy policy in [15 — Security and Privacy](./15-security-and-privacy.md) for the retention rules, risks and a proposed manual review/redaction approach.
- Administrators with direct database access can technically join tables for non-deleted accounts. This is an operator-trust boundary, not a cryptographic guarantee.
- No differential privacy or k-anonymity suppression is applied to comment display.

## 20.8 Frontend

| Limitation | Detail |
|------------|--------|
| Token in `localStorage` | Readable by JavaScript; XSS would expose it. CSP is not configured in the app. |
| No offline caching | Every load needs the network. |
| Limited component tests | 18 test files / 89 tests cover lifecycle cleanup (including legacy preview/cleanup, export metadata and confirmations), admin former-faculty analytics, auth, completion, password UI and route guards; no full browser E2E in the default suite. |
| No internationalisation | English strings are inline. |
| No dark mode | Not implemented. |

## 20.9 Data lifecycle

Graduation, departure and **permanent deletion** are implemented on **`/admin/lifecycle`**: an administrator confirms the lifecycle change, previews the affected rows, downloads an export and then permanently deletes the account. Student personal rows and identifying audit entries are removed while feedback ratings, verbatim comments and offering context remain without a student link; faculty history remains under a stable `Former Faculty Member NNN` label with direct snapshot identity fields removed. Anonymous aggregate completion history is preserved across both student and faculty deletion without a student identifier or deleted faculty identity. Former-faculty filters, detail analytics (including preserved completion history), stored reports and CSV/PDF exports remain readable under that label without exposing the deleted identity. Legacy Phase 1 rows are listed in a read-only preview and cleaned up only through an explicit export verification + typed confirmation + dependency acknowledgement workflow. Remaining limitations:

| Limitation | Detail |
|------------|--------|
| No automated retention policy | Data is kept until manually removed through lifecycle cleanup. |
| No self-service account deletion | Accounts are permanently deleted by an administrator; there is no student/faculty-initiated flow. |
| No data bundle beyond the lifecycle export | The export covers the person's record and related history, not a schema-stable portable archive. |
| Comment text is not redacted | Comments are preserved verbatim and are never automatically deleted or redacted. They may contain a name, USN, email, phone number or other identifying detail typed by the student; former-faculty report snapshots keep the comment text verbatim (dropping per-comment timestamps) and still carry historical subject/department/year/semester context. There is no redaction workflow or automated retention purge; see the comment-privacy policy in [15 — Security and Privacy](./15-security-and-privacy.md). Complete anonymisation is not claimed. |
| No soft-delete audit for every table | Only audited actions are recorded; deletion writes a non-identifying cleanup record. |
| Legacy Phase 1 pseudonymised rows remain until explicitly cleaned | Older `deidentified_at` rows stay readable and guarded. They are never migrated to true deletion automatically; the administrator must review the legacy preview, verify and retain the exported backup and confirm cleanup with both acknowledgements. |
| Legacy cleanup cannot be undone in the database | The downloaded export is the recovery path for identifying metadata; deleting or losing it removes that recovery option. The cleanup dialog shows the export ID, timestamp and counts, but the operator must still verify the JSON contents and store it securely. |
| Completion history survives both student and faculty deletion | Student deletion archives anonymous aggregate completion counts; faculty deletion snapshots remaining live roster totals and re-points all archive rows to the stable `former_faculty` label instead of cascading them away. Historical percentages stay accurate without deleted faculty or student identity. A direct SQL `DELETE FROM faculty` that would orphan archived rows fails loudly through the owner constraint. |
| Backups, WAL, replicas and exports are outside the deletion scope | Database backups, WAL archives, replicas and administrator-downloaded exports must be expired/removed separately. |
| Physical storage reclamation is deferred | SQL deletion is logical. PostgreSQL keeps dead tuples until autovacuum or a plain `VACUUM`; space is not returned to the operating system immediately, and `VACUUM FULL` is not run in normal operation because it locks and rewrites tables. See [15 — Security and Privacy](./15-security-and-privacy.md). |

## 20.10 Repository hygiene notes

- The repository is public. Earlier commits contained local-only development credentials in reports; the current tree redacts them. Rotate any credential that was ever committed.
- Root-level `*.md` files are historical reports and may describe older states. This `docs/` set is the maintained source of truth.
- `database/backups/` and `.env` files must never be committed.
- Temporary admin-recovery files must be deleted after use.

## 20.11 What is intentionally out of scope

- Payments, fees or finance.
- Attendance tracking.
- Timetable scheduling.
- Learning management features (assignments, grades).
- Multi-college federation.
- Native mobile apps.

## 20.12 Related documents

- [14 — Analytics and AI](./14-analytics-and-ai.md)
- [15 — Security and Privacy](./15-security-and-privacy.md)
- [22 — Future Enhancements](./22-future-enhancements.md)

---

**Next:** [21 — Glossary →](./21-glossary.md)
