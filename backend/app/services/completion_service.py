"""Faculty feedback-completion tracking.

Completion is computed only from the administrator-maintained class roster in
``student_enrollments``. Registered students are never treated as eligible by
default, and the result contains no ratings, comments, sentiment or feedback
identifiers. Faculty ownership is enforced by requiring an active selection for
the exact subject, academic year and semester.
"""

from __future__ import annotations

from typing import Any

from psycopg import Connection


class CompletionScopeNotFound(Exception):
    """The authenticated faculty member does not teach the requested scope."""


class RosterUnavailable(Exception):
    """No verified roster exists, so a pending list cannot be produced."""


PRIVACY_NOTICE = (
    "Completion status is derived from the administrator-maintained class roster. "
    "It never reveals which student submitted ratings or comments, and it contains "
    "no feedback content or feedback identifiers. Deleted students are represented "
    "only by anonymous historical counts that cannot be linked to a person."
)

METHODOLOGY = (
    "Only students explicitly enrolled by an administrator for this subject, "
    "academic year and semester are counted. Registered students are not assumed to "
    "be enrolled. Archived students remain in the historical eligible and submitted "
    "totals but are never listed as pending, and deleted student accounts leave only "
    "anonymous aggregate counts without any student identity."
)


def _scope(
    conn: Connection,
    faculty_id: int,
    subject_code: str,
    academic_year: str,
    semester_number: int,
    section: str | None,
) -> dict[str, Any]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT fss.selection_id, fss.subject_code, s.subject_name,
                   fss.academic_year, fss.semester_number, fss.section
            FROM faculty_subject_selections fss
            JOIN subjects s ON s.subject_code = fss.subject_code
            WHERE fss.faculty_id = %s
              AND fss.subject_code = %s
              AND fss.academic_year = %s
              AND fss.semester_number = %s
              AND fss.is_active = TRUE
              AND (%s::varchar IS NULL OR fss.section = %s)
            ORDER BY fss.section NULLS FIRST
            """,
            (faculty_id, subject_code, academic_year, semester_number, section, section),
        )
        selection = cur.fetchone()
    if selection is None:
        raise CompletionScopeNotFound(
            "No active subject selection matches this academic year, semester, subject and section."
        )
    return selection


def _period(conn: Connection, academic_year: str, semester_number: int) -> dict[str, Any] | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT start_date, end_date,
                   (CURRENT_TIMESTAMP BETWEEN start_date AND end_date) AS is_open
            FROM feedback_periods
            WHERE academic_year = %s AND semester_number = %s
            """,
            (academic_year, semester_number),
        )
        row = cur.fetchone()
    if row is None:
        return None
    return {
        "start_date": row["start_date"].isoformat() if row.get("start_date") else None,
        "end_date": row["end_date"].isoformat() if row.get("end_date") else None,
        "is_open": bool(row.get("is_open")),
    }


def _roster(
    conn: Connection,
    subject_code: str,
    academic_year: str,
    semester_number: int,
    section: str | None,
) -> list[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT se.student_id, st.name, st.department_id, se.section,
                   d.name AS department_name, st.is_active
            FROM student_enrollments se
            JOIN students st ON st.student_id = se.student_id
            JOIN departments d ON d.id = st.department_id
            WHERE se.subject_code = %s
              AND se.academic_year = %s
              AND se.semester_number = %s
              AND (%s::varchar IS NULL OR se.section = %s)
            ORDER BY se.student_id
            """,
            (subject_code, academic_year, semester_number, section, section),
        )
        return list(cur.fetchall())


def _archived_counts(
    conn: Connection,
    faculty_id: int,
    subject_code: str,
    academic_year: str,
    semester_number: int,
    section: str | None,
) -> tuple[int, int]:
    """Anonymous historical totals left behind by permanently deleted students."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT archived_eligible_count, archived_submitted_count
            FROM completion_history
            WHERE faculty_id = %s
              AND subject_code = %s
              AND academic_year = %s
              AND semester_number = %s
              AND section IS NOT DISTINCT FROM %s
            """,
            (faculty_id, subject_code, academic_year, semester_number, section),
        )
        row = cur.fetchone()
    if row is None:
        return (0, 0)
    return (int(row["archived_eligible_count"]), int(row["archived_submitted_count"]))


def _upsert_archive(
    cur,
    *,
    faculty_id: int,
    subject_code: str,
    academic_year: str,
    semester_number: int,
    section: str | None,
    eligible: int,
    submitted: int,
) -> None:
    cur.execute(
        """
        SELECT history_id, archived_eligible_count, archived_submitted_count
        FROM completion_history
        WHERE faculty_id = %s
          AND subject_code = %s
          AND academic_year = %s
          AND semester_number = %s
          AND section IS NOT DISTINCT FROM %s
        FOR UPDATE
        """,
        (faculty_id, subject_code, academic_year, semester_number, section),
    )
    existing = cur.fetchone()
    if existing is None:
        cur.execute(
            """
            INSERT INTO completion_history
                (faculty_id, subject_code, academic_year, semester_number, section,
                 archived_eligible_count, archived_submitted_count)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                faculty_id,
                subject_code,
                academic_year,
                semester_number,
                section,
                eligible,
                submitted,
            ),
        )
        return
    cur.execute(
        """
        UPDATE completion_history
        SET archived_eligible_count = archived_eligible_count + %s,
            archived_submitted_count = archived_submitted_count + %s,
            updated_at = CURRENT_TIMESTAMP
        WHERE history_id = %s
        """,
        (eligible, submitted, existing["history_id"]),
    )


def archive_student_completion(
    conn: Connection,
    student_id: str,
    *,
    faculty_id: int | None = None,
) -> int:
    """Preserve anonymous completion totals before deleting a student account.

    Called inside the deletion transaction before roster rows are removed and
    ``feedback.student_id`` is cleared. Only aggregate eligible/submitted counts
    are stored per faculty scope; no student identifier is written to the archive.
    ``faculty_id`` optionally limits the archive to one faculty member (used by
    callers that already know the affected scope); otherwise every live faculty
    member teaching a matching subject/year/semester is covered.
    """
    archived_scopes = 0
    with conn.cursor() as cur:
        params: list[Any] = [student_id, student_id]
        faculty_clause = ""
        if faculty_id is not None:
            faculty_clause = " AND co.faculty_id = %s"
            params = [student_id, faculty_id, student_id, faculty_id]
        cur.execute(
            f"""
            SELECT DISTINCT co.faculty_id, se.subject_code, se.academic_year,
                   se.semester_number
            FROM student_enrollments se
            JOIN course_offerings co
              ON co.subject_code = se.subject_code
             AND co.academic_year = se.academic_year
             AND co.semester_number = se.semester_number
             AND co.faculty_id IS NOT NULL
            WHERE se.student_id = %s{faculty_clause}

            UNION

            SELECT DISTINCT co.faculty_id, co.subject_code, co.academic_year,
                   co.semester_number
            FROM feedback fb
            JOIN course_offerings co ON co.offering_id = fb.offering_id
            WHERE fb.student_id = %s AND co.faculty_id IS NOT NULL{faculty_clause}
            """,
            tuple(params),
        )
        scopes = list(cur.fetchall())

        for scope in scopes:
            cur.execute(
                """
                SELECT DISTINCT se.section
                FROM student_enrollments se
                WHERE se.student_id = %s
                  AND se.subject_code = %s
                  AND se.academic_year = %s
                  AND se.semester_number = %s
                ORDER BY se.section NULLS FIRST
                """,
                (
                    student_id,
                    scope["subject_code"],
                    scope["academic_year"],
                    scope["semester_number"],
                ),
            )
            section_keys: list[str | None] = [None]
            for row in cur.fetchall():
                if row["section"] not in section_keys:
                    section_keys.append(row["section"])

            for section in section_keys:
                cur.execute(
                    """
                    SELECT COUNT(*)::int AS eligible
                    FROM student_enrollments se
                    WHERE se.student_id = %s
                      AND se.subject_code = %s
                      AND se.academic_year = %s
                      AND se.semester_number = %s
                      AND (%s::varchar IS NULL OR se.section = %s)
                    """,
                    (
                        student_id,
                        scope["subject_code"],
                        scope["academic_year"],
                        scope["semester_number"],
                        section,
                        section,
                    ),
                )
                eligible = int(cur.fetchone()["eligible"])
                if eligible <= 0:
                    continue
                cur.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1
                        FROM feedback fb
                        JOIN course_offerings co ON co.offering_id = fb.offering_id
                        JOIN student_enrollments se
                          ON se.student_id = fb.student_id
                         AND se.subject_code = co.subject_code
                         AND se.academic_year = co.academic_year
                         AND se.semester_number = co.semester_number
                         AND (se.section IS NULL OR co.section IS NULL
                              OR se.section = co.section)
                        WHERE fb.student_id = %s
                          AND co.faculty_id = %s
                          AND co.subject_code = %s
                          AND co.academic_year = %s
                          AND co.semester_number = %s
                          AND (%s::varchar IS NULL OR co.section = %s)
                    ) AS submitted
                    """,
                    (
                        student_id,
                        scope["faculty_id"],
                        scope["subject_code"],
                        scope["academic_year"],
                        scope["semester_number"],
                        section,
                        section,
                    ),
                )
                submitted = 1 if cur.fetchone()["submitted"] else 0
                _upsert_archive(
                    cur,
                    faculty_id=scope["faculty_id"],
                    subject_code=scope["subject_code"],
                    academic_year=scope["academic_year"],
                    semester_number=scope["semester_number"],
                    section=section,
                    eligible=eligible,
                    submitted=submitted,
                )
                archived_scopes += 1
    return archived_scopes


def archive_faculty_completion(conn: Connection, faculty_id: int) -> int:
    """Snapshot remaining live completion totals before a faculty member is deleted.

    ``completion_history`` already holds anonymous aggregates for students who
    were permanently deleted earlier. Those rows only cover deleted students;
    the still-live roster of the faculty member being retired would otherwise
    disappear from the historical totals. This function adds the remaining
    live roster's aggregate eligible/submitted counts for every owned
    subject/year/semester/section scope (including the combined "all sections"
    view) so the former-faculty history represents the complete historical
    completion percentage. No student identifier is written.

    Called inside the faculty-deletion transaction before the faculty row is
    removed and the archive rows are re-pointed to the stable former-faculty
    label.
    """
    archived_scopes = 0
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT subject_code, academic_year, semester_number
            FROM (
                SELECT subject_code, academic_year, semester_number
                FROM course_offerings
                WHERE faculty_id = %s
                UNION
                SELECT subject_code, academic_year, semester_number
                FROM faculty_subject_selections
                WHERE faculty_id = %s
            ) AS scopes
            ORDER BY academic_year, semester_number, subject_code
            """,
            (faculty_id, faculty_id),
        )
        base_scopes = list(cur.fetchall())
        cur.execute(
            """
            SELECT DISTINCT section
            FROM (
                SELECT section FROM course_offerings WHERE faculty_id = %s
                UNION
                SELECT section FROM faculty_subject_selections WHERE faculty_id = %s
            ) AS sections
            WHERE section IS NOT NULL
            ORDER BY section
            """,
            (faculty_id, faculty_id),
        )
        section_keys: list[str | None] = [None] + [
            row["section"] for row in cur.fetchall()
        ]

    for base in base_scopes:
        for section in section_keys:
            roster = _roster(
                conn,
                base["subject_code"],
                base["academic_year"],
                base["semester_number"],
                section,
            )
            eligible = len(roster)
            if eligible <= 0:
                continue
            roster_ids = {row["student_id"] for row in roster}
            submitted_ids = (
                _submitted_student_ids(
                    conn,
                    faculty_id,
                    base["subject_code"],
                    base["academic_year"],
                    base["semester_number"],
                    section,
                )
                & roster_ids
            )
            with conn.cursor() as upsert_cur:
                _upsert_archive(
                    upsert_cur,
                    faculty_id=faculty_id,
                    subject_code=base["subject_code"],
                    academic_year=base["academic_year"],
                    semester_number=base["semester_number"],
                    section=section,
                    eligible=eligible,
                    submitted=len(submitted_ids),
                )
            archived_scopes += 1
    return archived_scopes


def _submitted_student_ids(
    conn: Connection,
    faculty_id: int,
    subject_code: str,
    academic_year: str,
    semester_number: int,
    section: str | None,
) -> set[str]:
    """Students on this scope's roster who have submitted to this faculty member.

    The join is deliberately limited to the authenticated faculty member's own
    offering, so another faculty member teaching the same subject cannot change
    this result.
    """

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT fb.student_id
            FROM feedback fb
            JOIN course_offerings co ON co.offering_id = fb.offering_id
            JOIN student_enrollments se
              ON se.student_id = fb.student_id
             AND se.subject_code = co.subject_code
             AND se.academic_year = co.academic_year
             AND se.semester_number = co.semester_number
             AND (se.section IS NULL OR co.section IS NULL OR se.section = co.section)
            WHERE co.faculty_id = %s
              AND co.subject_code = %s
              AND co.academic_year = %s
              AND co.semester_number = %s
              AND (%s::varchar IS NULL OR co.section = %s)
            """,
            (faculty_id, subject_code, academic_year, semester_number, section, section),
        )
        return {row["student_id"] for row in cur.fetchall()}


def get_completion(
    conn: Connection,
    faculty_id: int,
    *,
    subject_code: str,
    academic_year: str,
    semester_number: int,
    section: str | None = None,
) -> dict[str, Any]:
    """Return completion counts and the pending list for one owned scope.

    Raises ``CompletionScopeNotFound`` when the faculty member does not teach the
    scope. The pending list is always empty when no verified roster exists; callers
    that need a report must check ``roster_available`` first.
    """

    scope = _scope(
        conn, faculty_id, subject_code, academic_year, semester_number, section
    )
    roster = _roster(conn, subject_code, academic_year, semester_number, section)
    submitted_ids = _submitted_student_ids(
        conn, faculty_id, subject_code, academic_year, semester_number, section
    )

    roster_ids = {row["student_id"] for row in roster}
    submitted_ids &= roster_ids
    # Archived students stay in the historical eligible/submitted totals but are
    # not chased as pending.
    pending = [
        row
        for row in roster
        if row["is_active"] and row["student_id"] not in submitted_ids
    ]

    archived_eligible, archived_submitted = _archived_counts(
        conn, faculty_id, subject_code, academic_year, semester_number, section
    )
    eligible_count = len(roster) + archived_eligible
    submitted_count = len(submitted_ids) + archived_submitted
    pending_count = len(pending)
    percentage = round((submitted_count / eligible_count) * 100, 1) if eligible_count else 0.0

    return {
        "subject_code": scope["subject_code"],
        "subject_name": scope["subject_name"],
        "academic_year": scope["academic_year"],
        "semester_number": scope["semester_number"],
        "section": scope["section"],
        "period": _period(conn, academic_year, semester_number),
        "roster_available": eligible_count > 0,
        "eligible_count": eligible_count,
        "submitted_count": submitted_count,
        "pending_count": pending_count,
        "completion_percentage": percentage,
        "pending_students": pending,
        "privacy_notice": PRIVACY_NOTICE,
        "methodology": METHODOLOGY,
    }
