"""Administrator data lifecycle: graduation, departure and permanent deletion.

Phase 2 replaces the earlier de-identification placeholders with true row
deletion. The person's account rows are removed; historical feedback,
ratings, comments and subject/year/semester context are kept.

Students
--------
``feedback.student_id`` is cleared before the ``students`` row is deleted, so no
student identifier, name, USN, recovery email or credential survives. Roster
rows and password-reset tokens cascade with the account. Ratings, comments and
the offering reference remain, but there is no link back to the student.

Faculty
-------
Before the ``faculty`` row is deleted, every offering and stored performance
report is re-pointed at a stable, non-identifying ``former_faculty`` label
(``Former Faculty Member 001``, ``Former Faculty Member 002``, ...). Report
snapshots are rebuilt from safe fields: the faculty block is replaced by the
label (removing name, email, internal id and department), per-comment
submission timestamps and unknown keys are dropped, and malformed/non-object
snapshots are replaced with a minimal safe object. Verbatim student comments
and aggregate/report context are preserved as required by the retention
policy. The faculty row, subject selections, subject requests, reset tokens and
audit rows bound to the person by structured identifiers are then deleted;
unrelated audit history is left untouched, and known identifiers are redacted
from deletion reasons.

Both flows require a recent, audited export performed by the same administrator
and an explicit typed confirmation. They are transactional and audited with a
non-identifying deletion record.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from uuid import uuid4

from fastapi import HTTPException, Request
from psycopg import Connection
from psycopg.types.json import Jsonb

from app.core.deps import Principal
from app.core.security import normalize_email, normalize_usn
from app.services.audit import write_audit
from app.services.completion_service import (
    archive_faculty_completion,
    archive_student_completion,
)

EXPORT_WINDOW_MINUTES = 30
FORMER_FACULTY_LABEL = "Former Faculty Member"
LEGACY_FACULTY_PLACEHOLDER = "Former faculty member"
FORMER_REPORT_PRIVACY_NOTICE = (
    "Historical report preserved under a non-identifying former-faculty label. "
    "Direct snapshot metadata (faculty name, email, internal id, department and "
    "per-comment timestamps) is not retained; verbatim comments are kept and may "
    "mention a person."
)
_SAFE_REPORT_SECTION_KEYS = (
    "overall",
    "subject_summary",
    "question_stats",
    "rating_distribution",
    "trend",
    "strengths",
    "improvement_areas",
    "recommendations",
    "sentiment",
    "methodology",
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def _student_row(cur, student_id: str, *, for_update: bool = False) -> dict | None:
    cur.execute(
        """
        SELECT s.student_id, s.name, s.department_id, d.name AS department_name,
               s.section, s.is_active, s.recovery_email, s.created_at,
               s.graduated_at, s.deidentified_at
        FROM students s
        JOIN departments d ON d.id = s.department_id
        WHERE s.student_id = %s
        """
        + (" FOR UPDATE OF s" if for_update else ""),
        (student_id,),
    )
    return cur.fetchone()


def _faculty_row(cur, faculty_id: int, *, for_update: bool = False) -> dict | None:
    cur.execute(
        """
        SELECT f.faculty_id, f.name, f.email, f.department_id,
               d.name AS department_name, f.status, f.created_at,
               f.departed_at, f.deidentified_at
        FROM faculty f
        JOIN departments d ON d.id = f.department_id
        WHERE f.faculty_id = %s
        """
        + (" FOR UPDATE OF f" if for_update else ""),
        (faculty_id,),
    )
    return cur.fetchone()


def _student_counts(cur, student_id: str) -> dict[str, int]:
    cur.execute(
        """
        SELECT
            (SELECT COUNT(*) FROM feedback WHERE student_id = %s)::int AS feedback,
            (SELECT COUNT(*) FROM feedback_answer fa
               JOIN feedback fb ON fb.feedback_id = fa.feedback_id
              WHERE fb.student_id = %s)::int AS answers,
            (SELECT COUNT(*) FROM student_enrollments WHERE student_id = %s)::int AS enrollments,
            (SELECT COUNT(*) FROM password_reset_tokens WHERE student_id = %s)::int
                AS password_reset_tokens
        """,
        (student_id, student_id, student_id, student_id),
    )
    return dict(cur.fetchone())


def _faculty_counts(cur, faculty_id: int) -> dict[str, int]:
    cur.execute(
        """
        SELECT
            (SELECT COUNT(*) FROM course_offerings WHERE faculty_id = %s)::int AS offerings,
            (SELECT COUNT(*) FROM feedback fb
               JOIN course_offerings co ON co.offering_id = fb.offering_id
              WHERE co.faculty_id = %s)::int AS feedback,
            (SELECT COUNT(*) FROM feedback_answer fa
               JOIN feedback fb ON fb.feedback_id = fa.feedback_id
               JOIN course_offerings co ON co.offering_id = fb.offering_id
              WHERE co.faculty_id = %s)::int AS answers,
            (SELECT COUNT(*) FROM faculty_subject_selections WHERE faculty_id = %s)::int
                AS selections,
            (SELECT COUNT(*) FROM subject_requests WHERE faculty_id = %s)::int
                AS subject_requests,
            (SELECT COUNT(*) FROM faculty_performance_reports WHERE faculty_id = %s)::int
                AS performance_reports,
            (SELECT COUNT(*) FROM password_reset_tokens WHERE faculty_id = %s)::int
                AS password_reset_tokens
        """,
        (faculty_id,) * 7,
    )
    return dict(cur.fetchone())


def _open_period_enrollments(cur, student_id: str) -> list[dict]:
    """Rosters that place the student in a currently open feedback period."""
    cur.execute(
        """
        SELECT se.academic_year, se.semester_number, se.subject_code, se.section
        FROM student_enrollments se
        JOIN feedback_periods fp
          ON fp.academic_year = se.academic_year
         AND fp.semester_number = se.semester_number
        WHERE se.student_id = %s
          AND CURRENT_TIMESTAMP BETWEEN fp.start_date AND fp.end_date
        ORDER BY se.academic_year, se.semester_number, se.subject_code
        """,
        (student_id,),
    )
    return list(cur.fetchall())


def _open_period_offerings(cur, faculty_id: int) -> list[dict]:
    """Offerings owned by the faculty member in a currently open period."""
    cur.execute(
        """
        SELECT co.academic_year, co.semester_number, co.subject_code, co.section
        FROM course_offerings co
        JOIN feedback_periods fp
          ON fp.academic_year = co.academic_year
         AND fp.semester_number = co.semester_number
        WHERE co.faculty_id = %s
          AND CURRENT_TIMESTAMP BETWEEN fp.start_date AND fp.end_date
        ORDER BY co.academic_year, co.semester_number, co.subject_code, co.section
        """,
        (faculty_id,),
    )
    return list(cur.fetchall())


def _open_period_blocker(open_enrollments: list[dict]) -> dict | None:
    if not open_enrollments:
        return None
    scopes = ", ".join(
        f"{row['academic_year']} semester {row['semester_number']} "
        f"{row['subject_code']} section {row['section'] or 'unspecified'}"
        for row in open_enrollments
    )
    return {
        "code": "open_feedback_period",
        "message": (
            "The student is on a roster for a feedback period that is currently open: "
            f"{scopes}. Wait for the period to close before permanent deletion."
        ),
    }


def _student_blockers(student: dict, open_enrollments: list[dict]) -> list[dict]:
    blockers: list[dict] = []
    if student["graduated_at"] is None:
        blockers.append(
            {
                "code": "graduation_not_confirmed",
                "message": "Graduation has not been confirmed by an administrator.",
            }
        )
    if student["is_active"]:
        blockers.append(
            {
                "code": "student_still_active",
                "message": "The account is still active. Confirm graduation or archive it first.",
            }
        )
    open_blocker = _open_period_blocker(open_enrollments)
    if open_blocker is not None:
        blockers.append(open_blocker)
    return blockers


def _manual_student_blockers(student: dict, open_enrollments: list[dict]) -> list[dict]:
    """Safety checks for manual deletion from Student Management.

    Manual deletion exists for non-genuine, incorrect, duplicate or
    demonstration accounts, so it does not require a (possibly false)
    graduation confirmation or prior archival. It still refuses legacy Phase 1
    rows (which have their own explicit cleanup workflow) and students on a
    currently open feedback-period roster, where deleting the account could
    interfere with an active period and lose pending completion context.
    """
    blockers: list[dict] = []
    if student["deidentified_at"] is not None:
        blockers.append(
            {
                "code": "legacy_phase1_record",
                "message": (
                    "This is a legacy Phase 1 pseudonymised record. Review and clean it up "
                    "through the Data Lifecycle legacy cleanup workflow instead."
                ),
            }
        )
    open_blocker = _open_period_blocker(open_enrollments)
    if open_blocker is not None:
        blockers.append(open_blocker)
    return blockers


def _faculty_blockers(faculty: dict, open_offerings: list[dict] | None = None) -> list[dict]:
    blockers: list[dict] = []
    if faculty["departed_at"] is None:
        blockers.append(
            {
                "code": "departure_not_confirmed",
                "message": "Departure has not been confirmed by an administrator.",
            }
        )
    if faculty["status"] != "inactive":
        blockers.append(
            {
                "code": "faculty_not_inactive",
                "message": "The faculty account must be inactive before permanent deletion.",
            }
        )
    if open_offerings:
        scopes = ", ".join(
            f"{row['academic_year']} semester {row['semester_number']} "
            f"{row['subject_code']} section {row['section'] or 'unspecified'}"
            for row in open_offerings
        )
        blockers.append(
            {
                "code": "open_feedback_period",
                "message": (
                    "The faculty member has offerings in a feedback period that is currently open: "
                    f"{scopes}. Wait for the period to close before permanent deletion."
                ),
            }
        )
    return blockers


def _history(cur, entity_type: str, entity_id: str | int, limit: int = 20) -> list[dict]:
    cur.execute(
        """
        SELECT action, actor_role, actor_id, details, created_at
        FROM audit_logs
        WHERE entity_type = %s AND entity_id = %s
        ORDER BY created_at DESC
        LIMIT %s
        """,
        (entity_type, str(entity_id), limit),
    )
    rows = list(cur.fetchall())
    for row in rows:
        row["created_at"] = _iso(row["created_at"])
    return rows


def _verify_export(
    cur,
    actor: Principal,
    entity_type: str,
    entity_id: str | int,
    export_id: str,
) -> None:
    """Require a recent, audited export by this same administrator."""
    cur.execute(
        """
        SELECT 1
        FROM audit_logs
        WHERE actor_role = 'admin'
          AND actor_id = %s
          AND action = 'lifecycle.export'
          AND entity_type = %s
          AND entity_id = %s
          AND details->>'export_id' = %s
          AND created_at > CURRENT_TIMESTAMP - make_interval(mins => %s)
        LIMIT 1
        """,
        (actor.id, entity_type, str(entity_id), export_id, EXPORT_WINDOW_MINUTES),
    )
    if cur.fetchone() is None:
        raise HTTPException(
            status_code=409,
            detail=(
                "A successful export from this administrator account is required before "
                f"permanent deletion. Export the data and confirm within {EXPORT_WINDOW_MINUTES} minutes."
            ),
        )


def _allocate_former_faculty(cur, department_id: int | None) -> dict:
    """Allocate a stable, unique, non-identifying historical faculty label.

    The advisory lock and the sequence together keep the labels unique even when
    two administrators delete faculty members at the same time.
    """
    cur.execute("SELECT pg_advisory_xact_lock(hashtext('former_faculty_label'))")
    cur.execute(
        "SELECT nextval(pg_get_serial_sequence('former_faculty', 'former_faculty_id'))::int AS next_id"
    )
    next_id = cur.fetchone()["next_id"]
    label = f"{FORMER_FACULTY_LABEL} {next_id:03d}"
    cur.execute(
        """
        INSERT INTO former_faculty (former_faculty_id, label, department_id)
        VALUES (%s, %s, %s)
        RETURNING former_faculty_id, label
        """,
        (next_id, label, department_id),
    )
    return cur.fetchone()


def _next_former_label(cur) -> str:
    """Preview the label the next deletion will receive (without consuming it)."""
    cur.execute(
        """
        SELECT COALESCE(
            (
                SELECT CASE WHEN last_value IS NULL THEN 1 ELSE last_value + 1 END
                FROM pg_sequences
                WHERE format('%I.%I', schemaname, sequencename) =
                      pg_get_serial_sequence('former_faculty', 'former_faculty_id')
            ),
            (SELECT COALESCE(MAX(former_faculty_id), 0) + 1 FROM former_faculty)
        ) AS next_id
        """
    )
    row = cur.fetchone()
    next_id = int(row["next_id"]) if row and row["next_id"] is not None else 1
    return f"{FORMER_FACULTY_LABEL} {next_id:03d}"


def _redact(text: str, identifiers: list[str | None]) -> str:
    """Redact known identifiers from a free-text audit reason.

    Matching is case-insensitive and boundary-aware for names (internal runs of
    whitespace are tolerated), while short/common tokens and values containing
    e-mail/identifier punctuation are still redacted rather than skipped. Empty
    or whitespace-only values are ignored so an empty recovery email cannot
    match arbitrary text.
    """
    if text is None:
        return ""
    values: list[str] = []
    seen: set[str] = set()
    for value in identifiers:
        if value is None:
            continue
        token = str(value).strip()
        if not token:
            continue
        folded = token.casefold()
        if folded in seen:
            continue
        seen.add(folded)
        values.append(token)
    # Replace longer tokens first so a full name/email is not split by a
    # shorter overlapping identifier.
    values.sort(key=len, reverse=True)

    cleaned = str(text)
    for token in values:
        escaped_parts = [re.escape(part) for part in token.split()]
        if not escaped_parts:
            continue
        pattern = r"(?<![A-Za-z0-9])" + r"\s+".join(escaped_parts) + r"(?![A-Za-z0-9])"
        cleaned = re.sub(pattern, "[redacted]", cleaned, flags=re.IGNORECASE)
    return cleaned


def _sanitize_former_report_snapshot(
    snapshot: Any,
    label: str,
    *,
    academic_year: Any,
    semester_number: Any,
    section: Any,
    generated_at: str | None = None,
) -> dict:
    """Return a report snapshot safe to keep on a former-faculty report.

    Unknown top-level fields are dropped via an allow-list, the faculty block is
    replaced by the historical label, and each comment keeps only report-safe
    fields (no per-comment submission timestamp or submission identifiers).
    Non-object/malformed snapshots are replaced with a minimal safe object so an
    unsanitized payload can never remain attached to a former-faculty report.
    Verbatim comment text is intentionally preserved per the retention policy.
    """
    cleaned: dict[str, Any] = {
        "faculty": {"name": label, "former_faculty_label": label},
        "academic_year": academic_year,
        "semester_number": semester_number,
        "section": section,
        "comments": [],
        "privacy_notice": FORMER_REPORT_PRIVACY_NOTICE,
    }
    if not isinstance(snapshot, dict):
        if generated_at:
            cleaned["generated_at"] = generated_at
        return cleaned

    if isinstance(snapshot.get("generated_at"), str):
        cleaned["generated_at"] = snapshot["generated_at"]
    elif generated_at:
        cleaned["generated_at"] = generated_at

    for key in _SAFE_REPORT_SECTION_KEYS:
        if key in snapshot:
            cleaned[key] = snapshot[key]

    comments = snapshot.get("comments")
    if isinstance(comments, list):
        safe_comments: list[dict] = []
        for item in comments:
            if not isinstance(item, dict):
                continue
            safe_comments.append(
                {
                    "subject_code": item.get("subject_code"),
                    "subject_name": item.get("subject_name"),
                    "comment": item.get("comment"),
                    "sentiment": item.get("sentiment"),
                }
            )
        cleaned["comments"] = safe_comments
    return cleaned


def _verify_fk_integrity(cur) -> None:
    """Verify referential integrity inside the deletion transaction.

    The foreign keys already enforce these rules, but an explicit check makes a
    failure roll back the whole deletion instead of silently leaving orphans.
    """
    cur.execute(
        """
        SELECT
            (SELECT COUNT(*) FROM feedback fb
               LEFT JOIN course_offerings co ON co.offering_id = fb.offering_id
              WHERE co.offering_id IS NULL)::int AS feedback_offering_orphans,
            (SELECT COUNT(*) FROM feedback fb
               LEFT JOIN students s ON s.student_id = fb.student_id
              WHERE fb.student_id IS NOT NULL AND s.student_id IS NULL)::int
                AS feedback_student_orphans,
            (SELECT COUNT(*) FROM feedback_answer fa
               LEFT JOIN feedback fb ON fb.feedback_id = fa.feedback_id
              WHERE fb.feedback_id IS NULL)::int AS answer_feedback_orphans,
            (SELECT COUNT(*) FROM student_enrollments se
               LEFT JOIN students s ON s.student_id = se.student_id
              WHERE s.student_id IS NULL)::int AS enrollment_student_orphans,
            (SELECT COUNT(*) FROM course_offerings co
               LEFT JOIN faculty f ON f.faculty_id = co.faculty_id
              WHERE co.faculty_id IS NOT NULL AND f.faculty_id IS NULL)::int
                AS offering_faculty_orphans,
            (SELECT COUNT(*) FROM course_offerings co
               LEFT JOIN former_faculty ff
                 ON ff.former_faculty_id = co.former_faculty_id
              WHERE co.former_faculty_id IS NOT NULL
                AND ff.former_faculty_id IS NULL)::int AS offering_former_orphans,
            (SELECT COUNT(*) FROM course_offerings co
              WHERE co.faculty_id IS NULL AND co.former_faculty_id IS NULL)::int
                AS offering_unowned,
            (SELECT COUNT(*) FROM course_offerings co
              WHERE co.faculty_id IS NOT NULL
                AND co.former_faculty_id IS NOT NULL)::int
                AS offering_multiple_owners,
            (SELECT COUNT(*) FROM faculty_subject_selections fss
               LEFT JOIN faculty f ON f.faculty_id = fss.faculty_id
              WHERE f.faculty_id IS NULL)::int AS selection_faculty_orphans,
            (SELECT COUNT(*) FROM subject_requests sr
               LEFT JOIN faculty f ON f.faculty_id = sr.faculty_id
              WHERE f.faculty_id IS NULL)::int AS request_faculty_orphans,
            (SELECT COUNT(*) FROM faculty_performance_reports r
               LEFT JOIN faculty f ON f.faculty_id = r.faculty_id
              WHERE r.faculty_id IS NOT NULL AND f.faculty_id IS NULL)::int
                AS report_faculty_orphans,
            (SELECT COUNT(*) FROM faculty_performance_reports r
               LEFT JOIN former_faculty ff
                 ON ff.former_faculty_id = r.former_faculty_id
              WHERE r.former_faculty_id IS NOT NULL
                AND ff.former_faculty_id IS NULL)::int AS report_former_orphans,
            (SELECT COUNT(*) FROM faculty_performance_reports r
              WHERE r.faculty_id IS NULL
                AND r.former_faculty_id IS NULL)::int AS report_unowned,
            (SELECT COUNT(*) FROM faculty_performance_reports r
              WHERE r.faculty_id IS NOT NULL
                AND r.former_faculty_id IS NOT NULL)::int
                AS report_multiple_owners,
            (SELECT COUNT(*) FROM completion_history ch
               LEFT JOIN faculty f ON f.faculty_id = ch.faculty_id
              WHERE ch.faculty_id IS NOT NULL AND f.faculty_id IS NULL)::int
                AS completion_faculty_orphans,
            (SELECT COUNT(*) FROM completion_history ch
               LEFT JOIN former_faculty ff
                 ON ff.former_faculty_id = ch.former_faculty_id
              WHERE ch.former_faculty_id IS NOT NULL
                AND ff.former_faculty_id IS NULL)::int
                AS completion_former_orphans,
            (SELECT COUNT(*) FROM completion_history ch
              WHERE ch.faculty_id IS NULL
                AND ch.former_faculty_id IS NULL)::int
                AS completion_unowned,
            (SELECT COUNT(*) FROM completion_history ch
              WHERE ch.faculty_id IS NOT NULL
                AND ch.former_faculty_id IS NOT NULL)::int
                AS completion_multiple_owners,
            (SELECT COUNT(*) FROM password_reset_tokens t
              WHERE (t.student_id IS NOT NULL AND NOT EXISTS (
                        SELECT 1 FROM students s WHERE s.student_id = t.student_id))
                 OR (t.faculty_id IS NOT NULL AND NOT EXISTS (
                        SELECT 1 FROM faculty f WHERE f.faculty_id = t.faculty_id))
                 OR (t.admin_id IS NOT NULL AND NOT EXISTS (
                        SELECT 1 FROM admins a WHERE a.admin_id = t.admin_id)))::int
                AS token_owner_orphans
        """
    )
    counts = dict(cur.fetchone())
    if any(counts.values()):
        raise HTTPException(
            status_code=500,
            detail=(
                "Deletion aborted: referential integrity verification failed "
                f"({counts})."
            ),
        )


def _scrub_student_audit(
    cur,
    *,
    student_id: str,
    name: str | None = None,
    recovery_email: str | None = None,
) -> int:
    """Delete audit rows bound to the student by structured identifiers.

    ``name`` is accepted for caller compatibility but is deliberately never
    substring-matched against free-text audit details: common or short names
    would otherwise erase unrelated audit history. Actor, entity and exact
    structured JSON identifier fields are authoritative. Empty recovery e-mail
    values are ignored rather than matching every row.
    """
    recovery = (recovery_email or "").strip()
    cur.execute(
        """
        DELETE FROM audit_logs
        WHERE (actor_role = 'student' AND actor_id = %s)
           OR (entity_type = 'student' AND entity_id = %s)
           OR lower(COALESCE(details->>'student_id', '')) = lower(%s)
           OR lower(COALESCE(details->>'usn', '')) = lower(%s)
           OR (
                %s::text <> ''
                AND lower(COALESCE(details->>'recovery_email', '')) = lower(%s)
           )
        """,
        (
            student_id,
            student_id,
            student_id,
            student_id,
            recovery,
            recovery,
        ),
    )
    return cur.rowcount


def _scrub_faculty_audit(
    cur,
    *,
    faculty_id: int,
    email: str,
    name: str | None = None,
) -> int:
    """Delete audit rows bound to the faculty member by structured identifiers.

    Names/emails in free-text details are never substring-matched; only the
    actor/entity reference and exact structured JSON fields are used.
    """
    faculty_key = str(faculty_id)
    email_value = (email or "").strip().lower()
    cur.execute(
        """
        DELETE FROM audit_logs
        WHERE (actor_role = 'faculty' AND actor_id = %s)
           OR (entity_type = 'faculty' AND entity_id = %s)
           OR details->>'faculty_id' = %s
           OR (
                %s::text <> ''
                AND lower(COALESCE(details->>'email', '')) = %s
           )
        """,
        (
            faculty_key,
            faculty_key,
            faculty_key,
            email_value,
            email_value,
        ),
    )
    return cur.rowcount


# ---------------------------------------------------------------------------
# Cleanup history
# ---------------------------------------------------------------------------


def cleanup_history(conn: Connection, *, limit: int = 50) -> dict:
    """Completed deletion operations with no personal identifiers."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT action, actor_role, actor_id, entity_type, entity_id, details, created_at
            FROM audit_logs
            WHERE action IN ('student.delete', 'faculty.delete')
            ORDER BY created_at DESC, log_id DESC
            LIMIT %s
            """,
            (limit,),
        )
        items = list(cur.fetchall())
    for item in items:
        item["created_at"] = _iso(item["created_at"])
    return {"items": items}


# ---------------------------------------------------------------------------
# Legacy Phase 1 cleanup workflow
# ---------------------------------------------------------------------------


def legacy_cleanup_preview(conn: Connection) -> dict:
    """Read-only inventory of legacy Phase 1 pseudonymised rows.

    Nothing is changed or deleted by this endpoint. For every row it reports the
    personal/identifying fields and dependency links that still exist, the
    current deletion blockers, and whether cleanup can proceed. An administrator
    must still export the record and explicitly confirm the cleanup, including
    dependency acknowledgement, before anything is removed.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT s.student_id, s.name, s.recovery_email, s.department_id,
                   d.name AS department_name, s.section, s.is_active,
                   s.graduated_at, s.deidentified_at,
                   (s.password_hash IS NOT NULL AND trim(s.password_hash) <> '')
                       AS has_password_hash,
                   (SELECT COUNT(*) FROM feedback fb
                     WHERE fb.student_id = s.student_id)::int AS feedback_count,
                   (SELECT COUNT(*) FROM feedback_answer fa
                      JOIN feedback fb ON fb.feedback_id = fa.feedback_id
                     WHERE fb.student_id = s.student_id)::int AS answer_count,
                   (SELECT COUNT(*) FROM student_enrollments se
                     WHERE se.student_id = s.student_id)::int AS enrollment_count,
                   (SELECT COUNT(*) FROM password_reset_tokens t
                     WHERE t.student_id = s.student_id)::int
                       AS password_reset_token_count,
                   (SELECT COUNT(*) FROM audit_logs al
                     WHERE (al.actor_role = 'student' AND al.actor_id = s.student_id)
                        OR (al.entity_type = 'student' AND al.entity_id = s.student_id))::int
                       AS audit_log_count
            FROM students s
            JOIN departments d ON d.id = s.department_id
            WHERE s.deidentified_at IS NOT NULL
            ORDER BY s.deidentified_at, s.student_id
            """
        )
        student_rows = list(cur.fetchall())

        cur.execute(
            """
            SELECT f.faculty_id, f.name, f.email, f.department_id,
                   d.name AS department_name, f.status, f.departed_at,
                   f.deidentified_at,
                   (f.password_hash IS NOT NULL AND trim(f.password_hash) <> '')
                       AS has_password_hash,
                   (SELECT COUNT(*) FROM course_offerings co
                     WHERE co.faculty_id = f.faculty_id)::int AS offering_count,
                   (SELECT COUNT(*) FROM feedback fb
                      JOIN course_offerings co ON co.offering_id = fb.offering_id
                     WHERE co.faculty_id = f.faculty_id)::int AS feedback_count,
                   (SELECT COUNT(*) FROM feedback_answer fa
                      JOIN feedback fb ON fb.feedback_id = fa.feedback_id
                      JOIN course_offerings co ON co.offering_id = fb.offering_id
                     WHERE co.faculty_id = f.faculty_id)::int AS answer_count,
                   (SELECT COUNT(*) FROM faculty_subject_selections fss
                     WHERE fss.faculty_id = f.faculty_id)::int AS selection_count,
                   (SELECT COUNT(*) FROM subject_requests sr
                     WHERE sr.faculty_id = f.faculty_id)::int AS subject_request_count,
                   (SELECT COUNT(*) FROM faculty_performance_reports r
                     WHERE r.faculty_id = f.faculty_id)::int AS performance_report_count,
                   (SELECT COUNT(*) FROM password_reset_tokens t
                     WHERE t.faculty_id = f.faculty_id)::int
                       AS password_reset_token_count,
                   (SELECT COUNT(*) FROM audit_logs al
                     WHERE (al.actor_role = 'faculty' AND al.actor_id = f.faculty_id::text)
                        OR (al.entity_type = 'faculty' AND al.entity_id = f.faculty_id::text))::int
                       AS audit_log_count
            FROM faculty f
            JOIN departments d ON d.id = f.department_id
            WHERE f.deidentified_at IS NOT NULL
            ORDER BY f.deidentified_at, f.faculty_id
            """
        )
        faculty_rows = list(cur.fetchall())

        students: list[dict] = []
        for row in student_rows:
            open_enrollments = _open_period_enrollments(cur, row["student_id"])
            blockers = _student_blockers(row, open_enrollments)
            dependencies = {
                "feedback": row["feedback_count"],
                "answers": row["answer_count"],
                "enrollments": row["enrollment_count"],
                "password_reset_tokens": row["password_reset_token_count"],
                "audit_logs": row["audit_log_count"],
            }
            fields: list[str] = ["student_id"]
            if row["name"]:
                fields.append("name")
            if row["recovery_email"]:
                fields.append("recovery_email")
            if row["has_password_hash"]:
                fields.append("password_hash")
            if row["password_reset_token_count"]:
                fields.append("password_reset_tokens")
            if row["feedback_count"]:
                fields.append("feedback_student_link")
            if row["enrollment_count"]:
                fields.append("student_enrollments")
            if row["audit_log_count"]:
                fields.append("linked_audit_logs")
            students.append(
                {
                    "entity_type": "student",
                    "student_id": row["student_id"],
                    "name": row["name"],
                    "recovery_email": row["recovery_email"],
                    "department_id": row["department_id"],
                    "department_name": row["department_name"],
                    "section": row["section"],
                    "is_active": row["is_active"],
                    "graduated_at": _iso(row["graduated_at"]),
                    "deidentified_at": _iso(row["deidentified_at"]),
                    "remaining_personal_fields": fields,
                    "dependencies": dependencies,
                    "open_period_enrollments": open_enrollments,
                    "blockers": blockers,
                    "can_cleanup": not blockers,
                    "required_confirmation": row["student_id"],
                    "preservation_notice": (
                        "Cleanup removes the student account, roster rows, reset tokens and "
                        "identifying audit entries. Feedback, ratings and verbatim comments "
                        "are preserved without a student link; comments may still identify "
                        "a person. Anonymous completion counts are preserved."
                    ),
                }
            )

        faculty_items: list[dict] = []
        for row in faculty_rows:
            open_offerings = _open_period_offerings(cur, row["faculty_id"])
            blockers = _faculty_blockers(row, open_offerings)
            dependencies = {
                "offerings": row["offering_count"],
                "feedback": row["feedback_count"],
                "answers": row["answer_count"],
                "selections": row["selection_count"],
                "subject_requests": row["subject_request_count"],
                "performance_reports": row["performance_report_count"],
                "password_reset_tokens": row["password_reset_token_count"],
                "audit_logs": row["audit_log_count"],
            }
            fields = ["faculty_id"]
            if row["name"]:
                fields.append("name")
            if row["email"]:
                fields.append("email")
            if row["has_password_hash"]:
                fields.append("password_hash")
            if row["password_reset_token_count"]:
                fields.append("password_reset_tokens")
            if row["subject_request_count"]:
                fields.append("subject_requests")
            if row["offering_count"]:
                fields.append("course_offerings_faculty_link")
            if row["feedback_count"]:
                fields.append("feedback_link")
            if row["performance_report_count"]:
                fields.append("performance_reports_faculty_link")
            if row["selection_count"]:
                fields.append("faculty_subject_selections")
            if row["audit_log_count"]:
                fields.append("linked_audit_logs")
            faculty_items.append(
                {
                    "entity_type": "faculty",
                    "faculty_id": row["faculty_id"],
                    "name": row["name"],
                    "email": row["email"],
                    "department_id": row["department_id"],
                    "department_name": row["department_name"],
                    "status": row["status"],
                    "departed_at": _iso(row["departed_at"]),
                    "deidentified_at": _iso(row["deidentified_at"]),
                    "remaining_personal_fields": fields,
                    "dependencies": dependencies,
                    "open_period_offerings": open_offerings,
                    "blockers": blockers,
                    "can_cleanup": not blockers,
                    "required_confirmation": row["email"],
                    "preservation_notice": (
                        "Cleanup removes the faculty account, selections, subject requests, "
                        "reset tokens and identifying audit entries. Offerings, feedback, "
                        "performance reports and anonymous aggregate completion statistics are "
                        "preserved under a new stable Former Faculty Member label; verbatim "
                        "comments may still identify a person."
                    ),
                }
            )

    return {
        "generated_at": datetime.now().astimezone().isoformat(),
        "summary": {
            "students": len(students),
            "faculty": len(faculty_items),
            "students_ready": sum(1 for item in students if item["can_cleanup"]),
            "faculty_ready": sum(1 for item in faculty_items if item["can_cleanup"]),
        },
        "students": students,
        "faculty": faculty_items,
        "automatic_deletion": False,
        "requires_export_before_cleanup": True,
        "notice": (
            "Read-only preview of legacy Phase 1 pseudonymised records. Nothing is deleted "
            "automatically. For each record, review the remaining personal fields and "
            "dependency counts, resolve any blockers, download the audited JSON export, "
            "then run the explicit legacy cleanup with confirmation and dependency "
            "acknowledgement. The export is your reversible backup of identifying metadata; "
            "the cleanup itself cannot be undone in the database."
        ),
    }


def cleanup_legacy_student(
    conn: Connection,
    actor: Principal,
    student_id: str,
    *,
    export_id: str,
    confirmation: str,
    reason: str,
    request: Request,
) -> dict:
    """Explicit administrator-controlled cleanup for one legacy Phase 1 row."""
    return deidentify_student(
        conn,
        actor,
        student_id,
        export_id=export_id,
        confirmation=confirmation,
        reason=reason,
        request=request,
        legacy_only=True,
    )


def cleanup_legacy_faculty(
    conn: Connection,
    actor: Principal,
    faculty_id: int,
    *,
    export_id: str,
    confirmation: str,
    reason: str,
    request: Request,
) -> dict:
    """Explicit administrator-controlled cleanup for one legacy Phase 1 row."""
    return deidentify_faculty(
        conn,
        actor,
        faculty_id,
        export_id=export_id,
        confirmation=confirmation,
        reason=reason,
        request=request,
        legacy_only=True,
    )


# ---------------------------------------------------------------------------
# Listing
# ---------------------------------------------------------------------------


def list_students(
    conn: Connection,
    *,
    search: str | None = None,
    scope: str = "all",
    page: int = 1,
    page_size: int = 25,
) -> dict:
    clauses = ["TRUE"]
    params: list = []
    if scope == "graduated":
        clauses.append("s.graduated_at IS NOT NULL")
    elif scope == "deidentified":
        # Legacy Phase 1 rows. Phase 2 deletes the row entirely, so newly
        # deleted students never appear here.
        clauses.append("s.deidentified_at IS NOT NULL")
    if search:
        clauses.append("(s.student_id ILIKE %s OR s.name ILIKE %s)")
        params.extend([f"%{search.strip()}%"] * 2)
    where = " AND ".join(clauses)

    with conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*)::int AS total FROM students s WHERE {where}", params)
        total = cur.fetchone()["total"]
        cur.execute(
            f"""
            SELECT s.student_id, s.name, s.department_id, d.name AS department_name,
                   s.section, s.is_active, s.graduated_at, s.deidentified_at,
                   (SELECT COUNT(*) FROM feedback fb
                     WHERE fb.student_id = s.student_id)::int AS feedback_count,
                   EXISTS (
                       SELECT 1
                       FROM student_enrollments se
                       JOIN feedback_periods fp
                         ON fp.academic_year = se.academic_year
                        AND fp.semester_number = se.semester_number
                       WHERE se.student_id = s.student_id
                         AND CURRENT_TIMESTAMP BETWEEN fp.start_date AND fp.end_date
                   ) AS has_open_period_enrollment
            FROM students s
            JOIN departments d ON d.id = s.department_id
            WHERE {where}
            ORDER BY s.deidentified_at NULLS FIRST, s.graduated_at DESC NULLS LAST, s.student_id
            LIMIT %s OFFSET %s
            """,
            params + [page_size, (page - 1) * page_size],
        )
        items = list(cur.fetchall())

    for item in items:
        item["graduated_at"] = _iso(item["graduated_at"])
        item["deidentified_at"] = _iso(item["deidentified_at"])
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def list_faculty(
    conn: Connection,
    *,
    search: str | None = None,
    scope: str = "all",
    page: int = 1,
    page_size: int = 25,
) -> dict:
    clauses = ["TRUE"]
    params: list = []
    if scope == "departed":
        clauses.append("f.departed_at IS NOT NULL")
    elif scope == "deidentified":
        clauses.append("f.deidentified_at IS NOT NULL")
    if search:
        clauses.append("(f.name ILIKE %s OR f.email ILIKE %s)")
        params.extend([f"%{search.strip()}%"] * 2)
    where = " AND ".join(clauses)

    with conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*)::int AS total FROM faculty f WHERE {where}", params)
        total = cur.fetchone()["total"]
        cur.execute(
            f"""
            SELECT f.faculty_id, f.name, f.email, f.department_id,
                   d.name AS department_name, f.status, f.departed_at, f.deidentified_at,
                   (SELECT COUNT(*) FROM course_offerings co
                     WHERE co.faculty_id = f.faculty_id)::int AS offering_count,
                   (SELECT COUNT(*) FROM feedback fb
                      JOIN course_offerings co ON co.offering_id = fb.offering_id
                     WHERE co.faculty_id = f.faculty_id)::int AS response_count,
                   (SELECT COUNT(*) FROM faculty_performance_reports r
                     WHERE r.faculty_id = f.faculty_id)::int AS report_count
            FROM faculty f
            JOIN departments d ON d.id = f.department_id
            WHERE {where}
            ORDER BY f.deidentified_at NULLS FIRST, f.departed_at DESC NULLS LAST, f.name
            LIMIT %s OFFSET %s
            """,
            params + [page_size, (page - 1) * page_size],
        )
        items = list(cur.fetchall())

    for item in items:
        item["departed_at"] = _iso(item["departed_at"])
        item["deidentified_at"] = _iso(item["deidentified_at"])
    return {"items": items, "total": total, "page": page, "page_size": page_size}


# ---------------------------------------------------------------------------
# Graduation / departure confirmation
# ---------------------------------------------------------------------------


def confirm_student_graduation(
    conn: Connection,
    actor: Principal,
    student_id: str,
    *,
    reason: str,
    request: Request,
) -> dict:
    normalized = normalize_usn(student_id)
    with conn.transaction():
        with conn.cursor() as cur:
            student = _student_row(cur, normalized, for_update=True)
            if student is None:
                raise HTTPException(status_code=404, detail="Student not found.")
            already = student["graduated_at"] is not None
            if not already:
                cur.execute(
                    """
                    UPDATE students
                    SET graduated_at = CURRENT_TIMESTAMP, is_active = FALSE
                    WHERE student_id = %s
                    RETURNING graduated_at
                    """,
                    (normalized,),
                )
                graduated_at = cur.fetchone()["graduated_at"]
            else:
                graduated_at = student["graduated_at"]
        write_audit(
            conn,
            actor,
            "student.graduation_confirm",
            entity_type="student",
            entity_id=normalized,
            details={"reason": reason, "already_confirmed": already},
            request=request,
        )
    return {
        "student_id": normalized,
        "graduated_at": _iso(graduated_at),
        "already_confirmed": already,
        "message": "Graduation confirmed. The account is archived and can now be permanently deleted.",
    }


def revoke_student_graduation(
    conn: Connection,
    actor: Principal,
    student_id: str,
    *,
    reason: str,
    request: Request,
) -> dict:
    normalized = normalize_usn(student_id)
    with conn.transaction():
        with conn.cursor() as cur:
            student = _student_row(cur, normalized, for_update=True)
            if student is None:
                raise HTTPException(status_code=404, detail="Student not found.")
            if student["deidentified_at"] is not None:
                raise HTTPException(
                    status_code=409,
                    detail="A legacy de-identified student cannot be restored to a named account.",
                )
            cur.execute(
                "UPDATE students SET graduated_at = NULL WHERE student_id = %s",
                (normalized,),
            )
        write_audit(
            conn,
            actor,
            "student.graduation_revoke",
            entity_type="student",
            entity_id=normalized,
            details={"reason": reason},
            request=request,
        )
    return {
        "student_id": normalized,
        "message": (
            "Graduation confirmation revoked. The account stays archived; restore it "
            "separately if the student is still enrolled."
        ),
    }


def confirm_faculty_departure(
    conn: Connection,
    actor: Principal,
    faculty_id: int,
    *,
    reason: str,
    request: Request,
) -> dict:
    with conn.transaction():
        with conn.cursor() as cur:
            faculty = _faculty_row(cur, faculty_id, for_update=True)
            if faculty is None:
                raise HTTPException(status_code=404, detail="Faculty member not found.")
            already = faculty["departed_at"] is not None
            if not already:
                cur.execute(
                    """
                    UPDATE faculty
                    SET departed_at = CURRENT_TIMESTAMP, status = 'inactive'
                    WHERE faculty_id = %s
                    RETURNING departed_at
                    """,
                    (faculty_id,),
                )
                departed_at = cur.fetchone()["departed_at"]
            else:
                departed_at = faculty["departed_at"]
        write_audit(
            conn,
            actor,
            "faculty.departure_confirm",
            entity_type="faculty",
            entity_id=faculty_id,
            details={"reason": reason, "already_confirmed": already},
            request=request,
        )
    return {
        "faculty_id": faculty_id,
        "departed_at": _iso(departed_at),
        "already_confirmed": already,
        "message": "Departure confirmed. The account is inactive and can now be permanently deleted.",
    }


def revoke_faculty_departure(
    conn: Connection,
    actor: Principal,
    faculty_id: int,
    *,
    reason: str,
    request: Request,
) -> dict:
    with conn.transaction():
        with conn.cursor() as cur:
            faculty = _faculty_row(cur, faculty_id, for_update=True)
            if faculty is None:
                raise HTTPException(status_code=404, detail="Faculty member not found.")
            if faculty["deidentified_at"] is not None:
                raise HTTPException(
                    status_code=409,
                    detail="A legacy de-identified faculty member cannot be restored to a named account.",
                )
            cur.execute(
                "UPDATE faculty SET departed_at = NULL WHERE faculty_id = %s",
                (faculty_id,),
            )
        write_audit(
            conn,
            actor,
            "faculty.departure_revoke",
            entity_type="faculty",
            entity_id=faculty_id,
            details={"reason": reason},
            request=request,
        )
    return {
        "faculty_id": faculty_id,
        "message": (
            "Departure confirmation revoked. The account stays inactive; reactivate it "
            "separately if the faculty member is still teaching."
        ),
    }


# ---------------------------------------------------------------------------
# Impact preview
# ---------------------------------------------------------------------------


def student_impact(conn: Connection, student_id: str) -> dict:
    normalized = normalize_usn(student_id)
    with conn.cursor() as cur:
        student = _student_row(cur, normalized)
        if student is None:
            raise HTTPException(status_code=404, detail="Student not found.")
        counts = _student_counts(cur, normalized)
        open_enrollments = _open_period_enrollments(cur, normalized)
        history = _history(cur, "student", normalized)
    blockers = _student_blockers(student, open_enrollments)
    return {
        "entity_type": "student",
        "student_id": student["student_id"],
        "name": student["name"],
        "department_id": student["department_id"],
        "department_name": student["department_name"],
        "section": student["section"],
        "is_active": student["is_active"],
        "graduated_at": _iso(student["graduated_at"]),
        "deidentified_at": _iso(student["deidentified_at"]),
        "counts": counts,
        "open_period_enrollments": open_enrollments,
        "blockers": blockers,
        "can_delete": not blockers,
        # Kept for callers that still use the Phase 1 field name.
        "can_deidentify": not blockers,
        "required_confirmation": student["student_id"],
        "export_window_minutes": EXPORT_WINDOW_MINUTES,
        "deletion_notice": (
            "Permanent deletion removes the student account, roster rows, reset tokens "
            "and identifying audit entries. Feedback, ratings and verbatim comments are "
            "kept without a student link; comment text may still identify a person."
        ),
        "history": history,
    }


def manual_student_impact(conn: Connection, student_id: str) -> dict:
    """Preview manual permanent deletion from Student Management.

    Returns the same dependency counts and preservation notices as the
    lifecycle preview, plus the safety blockers that apply to manual deletion.
    Graduation/archival state is reported for context but is not a blocker for
    an incorrect or duplicate account being removed from Student Management.
    """
    normalized = normalize_usn(student_id)
    with conn.cursor() as cur:
        student = _student_row(cur, normalized)
        if student is None:
            raise HTTPException(status_code=404, detail="Student not found.")
        counts = _student_counts(cur, normalized)
        open_enrollments = _open_period_enrollments(cur, normalized)
        cur.execute(
            """
            SELECT academic_year, semester_number, section
            FROM student_enrollments
            WHERE student_id = %s
            ORDER BY academic_year DESC, semester_number DESC, subject_code DESC
            LIMIT 1
            """,
            (normalized,),
        )
        latest_enrollment = cur.fetchone()
    blockers = _manual_student_blockers(student, open_enrollments)
    return {
        "entity_type": "student",
        "student_id": student["student_id"],
        "name": student["name"],
        "department_id": student["department_id"],
        "department_name": student["department_name"],
        "section": student["section"],
        "is_active": student["is_active"],
        "graduated_at": _iso(student["graduated_at"]),
        "deidentified_at": _iso(student["deidentified_at"]),
        "latest_enrollment": latest_enrollment,
        "counts": counts,
        "open_period_enrollments": open_enrollments,
        "blockers": blockers,
        "can_delete": not blockers,
        "required_confirmation": student["student_id"],
        "export_window_minutes": EXPORT_WINDOW_MINUTES,
        "deletion_notice": (
            "Permanent deletion removes the student account, roster rows, reset tokens "
            "and identifying audit entries. Feedback, ratings and verbatim comments are "
            "kept without a student link; comment text may still identify a person. "
            "Anonymous completion counts are preserved automatically."
        ),
    }


def faculty_impact(conn: Connection, faculty_id: int) -> dict:
    with conn.cursor() as cur:
        faculty = _faculty_row(cur, faculty_id)
        if faculty is None:
            raise HTTPException(status_code=404, detail="Faculty member not found.")
        counts = _faculty_counts(cur, faculty_id)
        open_offerings = _open_period_offerings(cur, faculty_id)
        history = _history(cur, "faculty", faculty_id)
        next_label = _next_former_label(cur)
    blockers = _faculty_blockers(faculty, open_offerings)
    return {
        "entity_type": "faculty",
        "faculty_id": faculty["faculty_id"],
        "name": faculty["name"],
        "email": faculty["email"],
        "department_id": faculty["department_id"],
        "department_name": faculty["department_name"],
        "status": faculty["status"],
        "departed_at": _iso(faculty["departed_at"]),
        "deidentified_at": _iso(faculty["deidentified_at"]),
        "counts": counts,
        "open_period_offerings": open_offerings,
        "blockers": blockers,
        "can_delete": not blockers,
        "can_deidentify": not blockers,
        "former_faculty_label": next_label,
        "required_confirmation": faculty["email"],
        "export_window_minutes": EXPORT_WINDOW_MINUTES,
        "deletion_notice": (
            "Permanent deletion removes the faculty account, assignments, subject requests, "
            "reset tokens and identifying audit entries. Offerings, feedback and reports stay "
            f"under the stable historical label {next_label}."
        ),
        "history": history,
    }


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------


def export_student(
    conn: Connection,
    actor: Principal,
    student_id: str,
    *,
    request: Request,
) -> dict:
    normalized = normalize_usn(student_id)
    with conn.transaction():
        with conn.cursor() as cur:
            student = _student_row(cur, normalized)
            if student is None:
                raise HTTPException(status_code=404, detail="Student not found.")
            counts = _student_counts(cur, normalized)
            cur.execute(
                """
                SELECT se.enrollment_id, se.subject_code, s.subject_name,
                       se.academic_year, se.semester_number, se.section, se.created_at
                FROM student_enrollments se
                JOIN subjects s ON s.subject_code = se.subject_code
                WHERE se.student_id = %s
                ORDER BY se.academic_year, se.semester_number, se.subject_code
                """,
                (normalized,),
            )
            enrollments = list(cur.fetchall())
            cur.execute(
                """
                SELECT fb.feedback_id, co.offering_id, co.academic_year,
                       co.semester_number, co.subject_code, s.subject_name,
                       co.section,
                       COALESCE(f.name, ff.label, 'Former faculty member') AS faculty_name,
                       fb.submitted_at, fb.updated_at, fb.comment,
                       COALESCE(
                           json_agg(
                               json_build_object(
                                   'question_id', fa.question_id,
                                   'question_text', q.question_text,
                                   'rating', fa.rating
                               )
                               ORDER BY fa.question_id
                           ) FILTER (WHERE fa.answer_id IS NOT NULL),
                           '[]'::json
                       ) AS ratings
                FROM feedback fb
                JOIN course_offerings co ON co.offering_id = fb.offering_id
                JOIN subjects s ON s.subject_code = co.subject_code
                LEFT JOIN faculty f ON f.faculty_id = co.faculty_id
                LEFT JOIN former_faculty ff ON ff.former_faculty_id = co.former_faculty_id
                LEFT JOIN feedback_answer fa ON fa.feedback_id = fb.feedback_id
                LEFT JOIN feedback_questions q ON q.question_id = fa.question_id
                WHERE fb.student_id = %s
                GROUP BY fb.feedback_id, co.offering_id, co.academic_year,
                         co.semester_number, co.subject_code, s.subject_name,
                         co.section, COALESCE(f.name, ff.label, 'Former faculty member'),
                         fb.submitted_at, fb.updated_at, fb.comment
                ORDER BY fb.submitted_at
                """,
                (normalized,),
            )
            feedback = list(cur.fetchall())
            export_id = uuid4().hex
        write_audit(
            conn,
            actor,
            "lifecycle.export",
            entity_type="student",
            entity_id=normalized,
            details={"export_id": export_id, "counts": counts},
            request=request,
        )
    return {
        "export_id": export_id,
        "exported_at": datetime.now().astimezone().isoformat(),
        "entity_type": "student",
        "entity": {
            "student_id": student["student_id"],
            "name": student["name"],
            "department_id": student["department_id"],
            "department_name": student["department_name"],
            "section": student["section"],
            "recovery_email": student["recovery_email"],
            "is_active": student["is_active"],
            "graduated_at": _iso(student["graduated_at"]),
            "deidentified_at": _iso(student["deidentified_at"]),
            "created_at": _iso(student["created_at"]),
        },
        "counts": counts,
        "enrollments": enrollments,
        "feedback": feedback,
        "notice": (
            "This export contains personal data. Store it securely and delete it when it is "
            "no longer required. Permanent deletion cannot be undone."
        ),
    }


def export_faculty(
    conn: Connection,
    actor: Principal,
    faculty_id: int,
    *,
    request: Request,
) -> dict:
    with conn.transaction():
        with conn.cursor() as cur:
            faculty = _faculty_row(cur, faculty_id)
            if faculty is None:
                raise HTTPException(status_code=404, detail="Faculty member not found.")
            counts = _faculty_counts(cur, faculty_id)
            cur.execute(
                """
                SELECT selection_id, subject_code, academic_year, semester_number,
                       section, is_active, origin, created_at, updated_at
                FROM faculty_subject_selections
                WHERE faculty_id = %s
                ORDER BY academic_year, semester_number, subject_code, section
                """,
                (faculty_id,),
            )
            selections = list(cur.fetchall())
            cur.execute(
                """
                SELECT request_id, subject_code, subject_name, semester_number,
                       status, admin_note, reviewed_at, created_at
                FROM subject_requests
                WHERE faculty_id = %s
                ORDER BY created_at
                """,
                (faculty_id,),
            )
            subject_requests = list(cur.fetchall())
            cur.execute(
                """
                SELECT offering_id, academic_year, semester_number, subject_code,
                       section, created_at
                FROM course_offerings
                WHERE faculty_id = %s
                ORDER BY academic_year, semester_number, subject_code, section
                """,
                (faculty_id,),
            )
            offerings = list(cur.fetchall())
            cur.execute(
                """
                SELECT fb.feedback_id, co.offering_id, co.academic_year,
                       co.semester_number, co.subject_code, s.subject_name,
                       co.section, fb.submitted_at, fb.updated_at, fb.comment,
                       COALESCE(
                           json_agg(
                               json_build_object(
                                   'question_id', fa.question_id,
                                   'question_text', q.question_text,
                                   'rating', fa.rating
                               )
                               ORDER BY fa.question_id
                           ) FILTER (WHERE fa.answer_id IS NOT NULL),
                           '[]'::json
                       ) AS ratings
                FROM feedback fb
                JOIN course_offerings co ON co.offering_id = fb.offering_id
                JOIN subjects s ON s.subject_code = co.subject_code
                LEFT JOIN feedback_answer fa ON fa.feedback_id = fb.feedback_id
                LEFT JOIN feedback_questions q ON q.question_id = fa.question_id
                WHERE co.faculty_id = %s
                GROUP BY fb.feedback_id, co.offering_id, co.academic_year,
                         co.semester_number, co.subject_code, s.subject_name,
                         co.section, fb.submitted_at, fb.updated_at, fb.comment
                ORDER BY fb.submitted_at
                """,
                (faculty_id,),
            )
            feedback = list(cur.fetchall())
            cur.execute(
                """
                SELECT report_id, academic_year, semester_number, section, status,
                       snapshot, generated_at, sent_at, updated_at
                FROM faculty_performance_reports
                WHERE faculty_id = %s
                ORDER BY academic_year, semester_number, section
                """,
                (faculty_id,),
            )
            performance_reports = list(cur.fetchall())
            cur.execute(
                """
                SELECT subject_code, academic_year, semester_number, section,
                       archived_eligible_count, archived_submitted_count
                FROM completion_history
                WHERE faculty_id = %s
                ORDER BY academic_year, semester_number, subject_code, section
                """,
                (faculty_id,),
            )
            completion_history = list(cur.fetchall())
            export_id = uuid4().hex
        write_audit(
            conn,
            actor,
            "lifecycle.export",
            entity_type="faculty",
            entity_id=faculty_id,
            details={"export_id": export_id, "counts": counts},
            request=request,
        )
    return {
        "export_id": export_id,
        "exported_at": datetime.now().astimezone().isoformat(),
        "entity_type": "faculty",
        "entity": {
            "faculty_id": faculty["faculty_id"],
            "name": faculty["name"],
            "email": faculty["email"],
            "department_id": faculty["department_id"],
            "department_name": faculty["department_name"],
            "status": faculty["status"],
            "departed_at": _iso(faculty["departed_at"]),
            "deidentified_at": _iso(faculty["deidentified_at"]),
            "created_at": _iso(faculty["created_at"]),
        },
        "counts": counts,
        "selections": selections,
        "subject_requests": subject_requests,
        "offerings": offerings,
        "feedback": feedback,
        "performance_reports": performance_reports,
        "completion_history": completion_history,
        "notice": (
            "This export contains personal data. Store it securely and delete it when it is "
            "no longer required. Permanent deletion cannot be undone."
        ),
    }


# ---------------------------------------------------------------------------
# Permanent deletion
# ---------------------------------------------------------------------------


def _permanently_delete_student(
    conn: Connection,
    actor: Principal,
    student_id: str,
    *,
    export_id: str,
    confirmation: str,
    reason: str,
    request: Request,
    legacy_only: bool = False,
    manual: bool = False,
) -> dict:
    """Shared transactional core for every student permanent-deletion path.

    Both the Data Lifecycle flow and the manual Student Management flow use this
    single implementation so locking, export verification, confirmation,
    preservation, audit scrubbing and rollback behaviour cannot drift apart.
    The only difference is which lifecycle blockers apply: the normal lifecycle
    path additionally requires a confirmed graduation and archived account,
    while the manual path is for incorrect/duplicate/demo accounts that should
    not be marked as graduated.
    """
    normalized = normalize_usn(student_id)
    with conn.transaction():
        with conn.cursor() as cur:
            student = _student_row(cur, normalized, for_update=True)
            if student is None:
                raise HTTPException(status_code=404, detail="Student not found.")
            if legacy_only and student["deidentified_at"] is None:
                raise HTTPException(
                    status_code=400,
                    detail="This student is not a legacy Phase 1 de-identified record.",
                )
            if manual:
                open_enrollments = _open_period_enrollments(cur, normalized)
                blockers = _manual_student_blockers(student, open_enrollments)
                if blockers:
                    raise HTTPException(status_code=409, detail=blockers[0]["message"])
            else:
                if not legacy_only and student["deidentified_at"] is not None:
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            "This is a legacy Phase 1 pseudonymised record. Use the explicit "
                            "legacy cleanup workflow after exporting and reviewing its dependencies."
                        ),
                    )
                open_enrollments = _open_period_enrollments(cur, normalized)
                blockers = _student_blockers(student, open_enrollments)
                if blockers:
                    raise HTTPException(status_code=409, detail=blockers[0]["message"])
            if normalize_usn(confirmation) != normalized:
                raise HTTPException(
                    status_code=400,
                    detail="The confirmation text does not match the student USN.",
                )
            _verify_export(cur, actor, "student", normalized, export_id)
            counts = _student_counts(cur, normalized)

            # Lock historical rows that will be detached so a concurrent write
            # cannot race with the deletion.
            cur.execute(
                "SELECT feedback_id FROM feedback WHERE student_id = %s ORDER BY feedback_id FOR UPDATE",
                (normalized,),
            )
            feedback_ids = [row["feedback_id"] for row in cur.fetchall()]
            answers_before = 0
            if feedback_ids:
                cur.execute(
                    """
                    SELECT COUNT(*)::int AS total
                    FROM feedback_answer
                    WHERE feedback_id = ANY(%s)
                    """,
                    (feedback_ids,),
                )
                answers_before = int(cur.fetchone()["total"])
            cur.execute(
                "SELECT enrollment_id FROM student_enrollments WHERE student_id = %s FOR UPDATE",
                (normalized,),
            )
            cur.execute(
                "SELECT token_id FROM password_reset_tokens WHERE student_id = %s FOR UPDATE",
                (normalized,),
            )

            # Preserve anonymous completion totals before the roster rows and
            # student link disappear. This stores only aggregate counts per
            # faculty scope; it writes no student identifier.
            archived_completion_scopes = archive_student_completion(conn, normalized)

            # Remove every row that can point back to the person. Feedback keeps
            # its ratings/comments and offering context but loses the student id.
            cur.execute("DELETE FROM password_reset_tokens WHERE student_id = %s", (normalized,))
            cur.execute("UPDATE feedback SET student_id = NULL WHERE student_id = %s", (normalized,))
            cur.execute("DELETE FROM student_enrollments WHERE student_id = %s", (normalized,))
            cur.execute("DELETE FROM students WHERE student_id = %s", (normalized,))

            # Refuse to commit if historical feedback or ratings were not
            # preserved exactly. Raising inside the transaction rolls back every
            # change made above, including the account deletion.
            if feedback_ids:
                cur.execute(
                    """
                    SELECT COUNT(*)::int AS total
                    FROM feedback
                    WHERE feedback_id = ANY(%s) AND student_id IS NULL
                    """,
                    (feedback_ids,),
                )
                if int(cur.fetchone()["total"]) != len(feedback_ids):
                    raise HTTPException(
                        status_code=500,
                        detail=(
                            "Deletion aborted: historical feedback could not be detached safely. "
                            "No changes were made."
                        ),
                    )
                cur.execute(
                    """
                    SELECT COUNT(*)::int AS total
                    FROM feedback_answer
                    WHERE feedback_id = ANY(%s)
                    """,
                    (feedback_ids,),
                )
                if int(cur.fetchone()["total"]) != answers_before:
                    raise HTTPException(
                        status_code=500,
                        detail=(
                            "Deletion aborted: historical ratings could not be preserved safely. "
                            "No changes were made."
                        ),
                    )

            audit_logs_removed = _scrub_student_audit(
                cur,
                student_id=normalized,
                name=student["name"],
                recovery_email=student["recovery_email"],
            )
            _verify_fk_integrity(cur)
            safe_reason = _redact(
                reason, [normalized, student["name"], student["recovery_email"]]
            )
            deleted_at = datetime.now().astimezone()
            deletion_id = uuid4().hex
        write_audit(
            conn,
            actor,
            "student.delete",
            entity_type="student_deletion",
            entity_id=deletion_id,
            details={
                "reason": safe_reason,
                "counts": counts,
                "completion_scopes_archived": archived_completion_scopes,
                "audit_logs_removed": audit_logs_removed,
                "legacy_phase1_cleanup": legacy_only,
                "deletion_source": (
                    "manual_student_management"
                    if manual
                    else ("legacy_phase1_cleanup" if legacy_only else "data_lifecycle")
                ),
                "note": (
                    "Account, roster rows, reset tokens and identifying audit entries deleted; "
                    "feedback, ratings and verbatim comments retained without a student link "
                    "(comment text may still be identifying). Anonymous aggregate completion "
                    "counts are preserved."
                ),
            },
            request=request,
        )
    return {
        "entity_type": "student",
        "deleted": True,
        "legacy_phase1_cleanup": legacy_only,
        "deleted_at": _iso(deleted_at),
        "counts": counts,
        "preserved": {
            "feedback": counts["feedback"],
            "answers": counts["answers"],
        },
        "audit_logs_removed": audit_logs_removed,
        "message": (
            "Student personal data was permanently deleted. Historical feedback, ratings "
            "and verbatim comments were preserved without a student link."
        ),
    }


def deidentify_student(
    conn: Connection,
    actor: Principal,
    student_id: str,
    *,
    export_id: str,
    confirmation: str,
    reason: str,
    request: Request,
    legacy_only: bool = False,
) -> dict:
    """Permanently delete a former student's account and personal rows.

    The function name and endpoint are retained for API compatibility; the
    operation now performs true deletion rather than pseudonymisation.
    ``legacy_only`` is used by the explicit legacy Phase 1 cleanup workflow;
    without it, legacy rows are refused so they cannot be deleted by accident
    through the normal Phase 2 path.
    """
    return _permanently_delete_student(
        conn,
        actor,
        student_id,
        export_id=export_id,
        confirmation=confirmation,
        reason=reason,
        request=request,
        legacy_only=legacy_only,
        manual=False,
    )


def delete_student_manually(
    conn: Connection,
    actor: Principal,
    student_id: str,
    *,
    export_id: str,
    confirmation: str,
    reason: str,
    request: Request,
) -> dict:
    """Manual permanent deletion from Administrator -> Student Management.

    Reuses the lifecycle deletion core and its safeguards (administrator-only
    route, row lock, recent same-administrator export, exact typed USN
    confirmation, required reason, open-period blocker, transactional
    preservation checks, audit scrubbing and non-identifying deletion audit).
    """
    return _permanently_delete_student(
        conn,
        actor,
        student_id,
        export_id=export_id,
        confirmation=confirmation,
        reason=reason,
        request=request,
        legacy_only=False,
        manual=True,
    )


def deidentify_faculty(
    conn: Connection,
    actor: Principal,
    faculty_id: int,
    *,
    export_id: str,
    confirmation: str,
    reason: str,
    request: Request,
    legacy_only: bool = False,
) -> dict:
    """Permanently delete a former faculty member and preserve history by label.

    The function name and endpoint are retained for API compatibility; the
    operation now performs true deletion rather than pseudonymisation.
    ``legacy_only`` is used by the explicit legacy Phase 1 cleanup workflow and
    keeps normal Phase 2 deletion from accidentally processing legacy rows.
    """
    with conn.transaction():
        with conn.cursor() as cur:
            faculty = _faculty_row(cur, faculty_id, for_update=True)
            if faculty is None:
                raise HTTPException(status_code=404, detail="Faculty member not found.")
            if legacy_only and faculty["deidentified_at"] is None:
                raise HTTPException(
                    status_code=400,
                    detail="This faculty member is not a legacy Phase 1 de-identified record.",
                )
            if not legacy_only and faculty["deidentified_at"] is not None:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "This is a legacy Phase 1 pseudonymised record. Use the explicit "
                        "legacy cleanup workflow after exporting and reviewing its dependencies."
                    ),
                )
            open_offerings = _open_period_offerings(cur, faculty_id)
            blockers = _faculty_blockers(faculty, open_offerings)
            if blockers:
                raise HTTPException(status_code=409, detail=blockers[0]["message"])
            if normalize_email(confirmation) != normalize_email(faculty["email"]):
                raise HTTPException(
                    status_code=400,
                    detail="The confirmation text does not match the faculty email.",
                )
            _verify_export(cur, actor, "faculty", faculty_id, export_id)
            counts = _faculty_counts(cur, faculty_id)

            # Lock every related row before re-pointing or removing it.
            cur.execute(
                "SELECT offering_id FROM course_offerings WHERE faculty_id = %s FOR UPDATE",
                (faculty_id,),
            )
            cur.execute(
                """
                SELECT report_id, academic_year, semester_number, section,
                       generated_at, snapshot
                FROM faculty_performance_reports
                WHERE faculty_id = %s
                FOR UPDATE
                """,
                (faculty_id,),
            )
            reports = list(cur.fetchall())
            cur.execute(
                "SELECT selection_id FROM faculty_subject_selections WHERE faculty_id = %s FOR UPDATE",
                (faculty_id,),
            )
            cur.execute(
                "SELECT request_id FROM subject_requests WHERE faculty_id = %s FOR UPDATE",
                (faculty_id,),
            )
            cur.execute(
                "SELECT token_id FROM password_reset_tokens WHERE faculty_id = %s FOR UPDATE",
                (faculty_id,),
            )
            cur.execute(
                "SELECT history_id FROM completion_history WHERE faculty_id = %s FOR UPDATE",
                (faculty_id,),
            )

            former = _allocate_former_faculty(cur, faculty["department_id"])
            label = former["label"]
            former_id = former["former_faculty_id"]

            # Snapshot the remaining live roster totals into anonymous
            # completion_history before offerings lose their faculty_id. All
            # archive rows (including totals from previously deleted students)
            # are then moved to the stable label instead of cascading away, so
            # historical completion percentages survive faculty deletion
            # without retaining faculty or student identity.
            archive_faculty_completion(conn, faculty_id)

            # Historical offerings keep subject/year/semester context and move
            # to the stable former-faculty label.
            cur.execute(
                """
                UPDATE course_offerings
                SET former_faculty_id = %s, faculty_id = NULL
                WHERE faculty_id = %s
                """,
                (former_id, faculty_id),
            )
            cur.execute(
                """
                UPDATE completion_history
                SET former_faculty_id = %s,
                    faculty_id = NULL,
                    updated_at = CURRENT_TIMESTAMP
                WHERE faculty_id = %s
                """,
                (former_id, faculty_id),
            )
            # Rebuild every report snapshot from safe fields in Python so
            # malformed/non-object JSON cannot survive and no unsanitized
            # snapshot is left attached to the former-faculty report.
            for report in reports:
                safe_snapshot = _sanitize_former_report_snapshot(
                    report["snapshot"],
                    label,
                    academic_year=report["academic_year"],
                    semester_number=report["semester_number"],
                    section=report["section"],
                    generated_at=_iso(report["generated_at"]),
                )
                cur.execute(
                    """
                    UPDATE faculty_performance_reports
                    SET former_faculty_id = %s,
                        faculty_id = NULL,
                        snapshot = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE report_id = %s
                    """,
                    (former_id, Jsonb(safe_snapshot), report["report_id"]),
                )

            cur.execute("DELETE FROM password_reset_tokens WHERE faculty_id = %s", (faculty_id,))
            cur.execute("DELETE FROM faculty_subject_selections WHERE faculty_id = %s", (faculty_id,))
            cur.execute("DELETE FROM subject_requests WHERE faculty_id = %s", (faculty_id,))
            cur.execute("DELETE FROM faculty WHERE faculty_id = %s", (faculty_id,))

            audit_logs_removed = _scrub_faculty_audit(
                cur,
                faculty_id=faculty_id,
                email=faculty["email"],
                name=faculty["name"],
            )
            _verify_fk_integrity(cur)
            safe_reason = _redact(
                reason,
                [str(faculty_id), faculty["email"], faculty["name"]],
            )
            deleted_at = datetime.now().astimezone()
        write_audit(
            conn,
            actor,
            "faculty.delete",
            entity_type="former_faculty",
            entity_id=label,
            details={
                "reason": safe_reason,
                "counts": counts,
                "audit_logs_removed": audit_logs_removed,
                "legacy_phase1_cleanup": legacy_only,
                "former_faculty_label": label,
                "note": (
                    "Faculty account, assignments, subject requests, reset tokens and "
                    "identifying audit entries deleted; offerings, feedback and reports "
                    "retained under a non-identifying historical label."
                ),
            },
            request=request,
        )
    return {
        "entity_type": "faculty",
        "deleted": True,
        "legacy_phase1_cleanup": legacy_only,
        "deleted_at": _iso(deleted_at),
        "former_faculty_id": former_id,
        "former_faculty_label": label,
        "counts": counts,
        "preserved": {
            "offerings": counts["offerings"],
            "feedback": counts["feedback"],
            "answers": counts["answers"],
            "performance_reports": counts["performance_reports"],
        },
        "audit_logs_removed": audit_logs_removed,
        "message": (
            "Faculty personal data was permanently deleted. Historical feedback, offerings "
            f"and reports were preserved under the label {label}."
        ),
    }
