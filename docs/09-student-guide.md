# 09 — Student Guide

> **FacultyInsight** · Documentation set · [Back to index](../README.md#documentation-index)

This guide walks a student through registration, submitting feedback and understanding what happens next.

## 9.1 Before you start

You need:

- your **USN** in the 10-character institutional format: one digit, two letters, two digits, two letters and three digits (for example `4UB26CS001` or `1RV21CS001`). Lowercase input and surrounding spaces are accepted and normalised to uppercase;
- your name as recorded by the department;
- a password of at least 8 characters containing a letter and a number.

Your department must already exist in the catalog. The registration form loads departments from the public endpoint.

## 9.2 Register

1. Open the app and go to **`/register/student`** (the login page links to it).
2. Enter your USN, full name, department and **section (A or B)**.
3. Choose a password and confirm it.
4. Submit.

Your section is required. It determines which faculty-subject assignments appear on your dashboard; feedback for another section is rejected. Your section is stored on your account and is never taken from the login request.

If you already had an account before sections were introduced, sign in normally. Your dashboard shows a warning until an administrator verifies and assigns your section; it is never assumed to be Section A.

If registration succeeds you are taken back to the login page with a success message. Accounts are active immediately; no approval is required for students.

Common errors:

| Message | Cause |
|---------|-------|
| `USN is required.` | The USN field was left empty. |
| `USN must be 10 characters in the format 4UB26CS001 (1 digit, 2 letters, 2 digits, 2 letters, 3 digits).` | The USN is malformed. Check the length, letter/digit positions and characters. |
| `A student account with this USN already exists. Sign in instead of registering again.` | The student ID exists (case-insensitive). Use the sign-in link shown with the error. |
| `Section must be A or B.` | The section was missing or invalid. |
| `Passwords do not match.` | The two password fields differ. |
| `Use at least 8 characters.` | Password too short. |
| `Include at least one letter.` / `Include at least one number.` | Password rule not met. |

## 9.3 Sign in

1. Go to **`/login`**.
2. Choose the **Student** tab.
3. Enter your USN and password.

After sign-in you land on **`/student`**.

If the USN is malformed, the form explains the 10-character format before sending the request. If no account exists for a valid-format USN, the error includes a link to create a student account. If the password is wrong, re-check it; an inactive account requires administrator restoration. USN sign-in is case-insensitive.

## 9.4 The dashboard

![Feedback lifecycle](./images/workflow-diagram.png)

The student dashboard shows the subject offerings available to you for a selected academic year and semester. Your current section is shown in the page header.

### Filters

- **Academic year** — for example `2025-26`.
- **Semester** — 1 through 8.

The dropdown options come from the catalog. Changing a filter reloads the offering list.

### Summary tiles

| Tile | Meaning |
|------|---------|
| Submitted | Offerings where you already submitted feedback |
| Pending | Offerings with an open period where you have not submitted |
| Closed | Offerings whose period is closed and you did not submit |

The API also returns a `total` count used internally.

### Offering status

| Status | What it means | What you can do |
|--------|---------------|-----------------|
| `pending` | The feedback period is open and you have not submitted | Open the form |
| `submitted` | You submitted and the period is still open | View or edit |
| `closed` | The period has ended | No action; the form is unavailable if you never submitted |

> An offering appears only if the faculty member has an **active teaching selection** for that exact subject, academic year, semester **and your section**, **and** their account is approved. If a subject is missing, the faculty member has probably not selected it for your section yet, or your section is still unassigned. Contact the department office if you believe it should appear.

## 9.5 Submit feedback

1. Click **Give feedback** on a pending offering.
2. You are taken to **`/student/feedback/:offeringId`**.
3. Rate **every active question** from 1 to 5:

   | Rating | Label |
   |--------|-------|
   | 1 | Very poor |
   | 2 | Poor |
   | 3 | Average |
   | 4 | Good |
   | 5 | Excellent |

4. Write a comment between **10 and 1000 characters**.
5. Submit.

The form refuses to submit until every question has a rating and the comment meets the length rule.

### What the server checks

Even if the browser is bypassed, the API independently verifies:

- the offering is visible to you (active selection + approved faculty);
- the feedback period is open;
- all active questions are rated exactly once, 1–5;
- the comment length is valid;
- you have not already submitted for this offering.

## 9.6 Edit a submission

While the period is open, a submitted offering shows an **Edit** action. You can change ratings and the comment. The original `submitted_at` is kept and `updated_at` is set.

After the period closes the submission becomes read-only.

## 9.7 Anonymity — what faculty see

This is important and is enforced in code, not just policy:

- Your `student_id` is stored on the feedback row **only** to enforce one submission per offering.
- Faculty dashboards, comment lists, analytics and reports **never** return your student ID, USN or name.
- Faculty see aggregate ratings and the comment text.
- Administrators see aggregates and comments, not which student wrote a comment.

The only place your identity is linked to feedback is inside the database row itself, and it is not exposed by any endpoint.

## 9.8 Change your password

Use the account menu in the top-right corner → **Change password**. Enter your current password, then the new one.

## 9.9 Troubleshooting

| Problem | Likely cause | Fix |
|---------|--------------|-----|
| No offerings shown | Wrong year/semester, or faculty have not selected subjects | Try another filter; ask faculty to select the subject |
| Offering shows `closed` | The period ended | Contact the administrator if this is unexpected |
| Cannot submit | Period closed, or a required rating is missing | Check the form messages |
| `409` on submit | You already submitted for this offering | Open the existing submission and edit it |
| Signed out unexpectedly | Token expired (30 minutes) | Sign in again |

## 9.10 Related documents

- [13 — Feedback Lifecycle](./13-feedback-lifecycle.md)
- [15 — Security and Privacy](./15-security-and-privacy.md)
- [19 — Troubleshooting](./19-troubleshooting.md)

---

**Next:** [10 — Faculty Guide →](./10-faculty-guide.md)
