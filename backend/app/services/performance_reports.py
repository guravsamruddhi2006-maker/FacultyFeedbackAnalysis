"""End-of-semester individual faculty performance reports.

Reports are generated per faculty member from the same aggregated feedback used
by ``faculty_dashboard`` so there is a single source of truth. The generated
body is stored as a JSON snapshot and is never recalculated after it is sent.

Lifecycle:

* ``pending``   - no row exists for the faculty/year/semester.
* ``generated`` - an administrator created (or refreshed) the report.
* ``sent``      - the report is visible to, and downloadable by, the faculty
                  member. Sent snapshots are immutable.

Student identifiers and internal feedback IDs are never stored in a snapshot.
"""

from __future__ import annotations

import io
import logging
import re
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import psycopg
from psycopg.types.json import Jsonb
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.analytics.service import faculty_dashboard
from app.core.config import settings
from app.core.deps import Principal
from app.services.audit import write_audit
from app.services.lifecycle_service import FORMER_REPORT_PRIVACY_NOTICE
from app.services.report_service import (
    _footer,
    _safe,
    _sentiment_display_label,
    _styles,
    _table,
)


logger = logging.getLogger("facultyinsight.performance_reports")

MAX_SNAPSHOT_COMMENTS = 25


class PerformanceReportError(Exception):
    """Base class for report lifecycle errors."""


class ReportNotFound(PerformanceReportError):
    """No report matches the requested id (or owner scope)."""


class FacultyNotFound(PerformanceReportError):
    """The faculty member does not exist or is not approved."""


class ScopeNotFound(PerformanceReportError):
    """The academic year or semester does not exist."""


class ReportAlreadySent(PerformanceReportError):
    """A sent report is immutable and cannot be regenerated."""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _format_timestamp(value: Any) -> str:
    if not value:
        return "-"
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return str(value)
    try:
        zone = ZoneInfo(settings.app_timezone)
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    return moment.astimezone(zone).strftime("%d %b %Y, %H:%M")


def _faculty_meta(conn: psycopg.Connection, faculty_id: int) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT f.faculty_id, f.name, f.email, f.status, f.department_id,
                   d.name AS department_name
            FROM faculty f
            JOIN departments d ON d.id = f.department_id
            WHERE f.faculty_id = %s
            """,
            (faculty_id,),
        )
        return cur.fetchone()


def _former_faculty_meta(
    conn: psycopg.Connection, former_faculty_id: int
) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT ff.former_faculty_id, ff.label, ff.department_id,
                   d.name AS department_name
            FROM former_faculty ff
            LEFT JOIN departments d ON d.id = ff.department_id
            WHERE ff.former_faculty_id = %s
            """,
            (former_faculty_id,),
        )
        return cur.fetchone()


def _validate_scope(conn: psycopg.Connection, academic_year: str, semester_number: int) -> None:
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM academic_years WHERE academic_year = %s", (academic_year,))
        if cur.fetchone() is None:
            raise ScopeNotFound("Academic year is not available.")
        cur.execute("SELECT 1 FROM semesters WHERE semester_number = %s", (semester_number,))
        if cur.fetchone() is None:
            raise ScopeNotFound("Semester is not available.")


def _snapshot_dict(row: dict) -> dict:
    snapshot = row.get("snapshot")
    return snapshot if isinstance(snapshot, dict) else {}


def _subject_count(snapshot: dict) -> int:
    """Count unique subject codes across subject/section summary rows."""
    rows = snapshot.get("subject_summary")
    if not isinstance(rows, list):
        return 0
    codes = {
        row.get("subject_code")
        for row in rows
        if isinstance(row, dict) and row.get("subject_code")
    }
    return len(codes)


def _report_public(row: dict) -> dict:
    snapshot = _snapshot_dict(row)
    faculty = snapshot.get("faculty")
    faculty = faculty if isinstance(faculty, dict) else {}
    is_former = row.get("faculty_id") is None
    return {
        "report_id": row["report_id"],
        "faculty_id": row.get("faculty_id"),
        "former_faculty_id": row.get("former_faculty_id"),
        "faculty_name": faculty.get("name") or faculty.get("former_faculty_label"),
        "is_former": is_former,
        "academic_year": row["academic_year"],
        "semester_number": row["semester_number"],
        "section": row.get("section"),
        "status": row["status"],
        "generated_at": _iso(row.get("generated_at")),
        "sent_at": _iso(row.get("sent_at")),
        "updated_at": _iso(row.get("updated_at")),
        "overall": snapshot.get("overall"),
        "subject_count": _subject_count(snapshot),
    }


def _report_detail(row: dict) -> dict:
    detail = _report_public(row)
    detail["snapshot"] = _snapshot_dict(row)
    return detail


def _comment_snapshot(
    comments: list[dict], *, include_submitted_at: bool = True
) -> list[dict]:
    """Keep report-safe comment fields.

    ``feedback_id`` is intentionally dropped so the snapshot cannot be joined
    back to a student submission. Comment text is retained verbatim and may
    mention a person. Former-faculty snapshots also omit per-comment submission
    timestamps to match the scrubbed historical-report privacy policy.
    """
    items: list[dict] = []
    for row in comments[:MAX_SNAPSHOT_COMMENTS]:
        sentiment = row.get("sentiment") or {}
        item = {
            "subject_code": row.get("subject_code"),
            "subject_name": row.get("subject_name"),
            "comment": row.get("comment"),
            "sentiment": sentiment.get("label", "neutral"),
        }
        if include_submitted_at:
            item["submitted_at"] = _iso(row.get("submitted_at"))
        items.append(item)
    return items


# ---------------------------------------------------------------------------
# Snapshot + lifecycle
# ---------------------------------------------------------------------------


def build_snapshot(
    conn: psycopg.Connection,
    faculty_id: int | None = None,
    *,
    former_faculty_id: int | None = None,
    academic_year: str,
    semester_number: int,
    section: str | None = None,
) -> dict:
    """Build a JSON-safe report body from the existing analytics pipeline."""
    if (faculty_id is None) == (former_faculty_id is None):
        raise ValueError("Provide exactly one of faculty_id or former_faculty_id.")

    if former_faculty_id is not None:
        former = _former_faculty_meta(conn, former_faculty_id)
        if former is None:
            raise FacultyNotFound("Former faculty member is not available.")
        data = faculty_dashboard(
            conn,
            None,
            former_faculty_id=former_faculty_id,
            academic_year=academic_year,
            semester_number=semester_number,
            subject_code=None,
            section=section,
        )
        faculty_block = {
            "name": former["label"],
            "former_faculty_label": former["label"],
        }
        comments = _comment_snapshot(data["comments"], include_submitted_at=False)
        privacy_notice = FORMER_REPORT_PRIVACY_NOTICE
    else:
        faculty = _faculty_meta(conn, int(faculty_id))
        if faculty is None or faculty["status"] != "approved":
            raise FacultyNotFound("Faculty member is not available or not approved.")
        data = faculty_dashboard(
            conn,
            faculty_id,
            academic_year=academic_year,
            semester_number=semester_number,
            subject_code=None,
            section=section,
        )
        faculty_block = {
            "faculty_id": faculty["faculty_id"],
            "name": faculty["name"],
            "email": faculty["email"],
            "department": faculty["department_name"],
        }
        comments = _comment_snapshot(data["comments"])
        privacy_notice = data["privacy_notice"]

    insights = data.get("insights") or {}
    sentiment = data.get("sentiment") or {}

    return {
        "faculty": faculty_block,
        "academic_year": academic_year,
        "semester_number": semester_number,
        "section": section,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "overall": data["overall"],
        "subject_summary": data["subject_summary"],
        "question_stats": data["question_stats"],
        "rating_distribution": data["rating_distribution"],
        "trend": data["trend"],
        "strengths": data["strengths"],
        "improvement_areas": data["improvement_areas"],
        "recommendations": insights.get("recommendations", []),
        "sentiment": {
            "summary": sentiment.get("summary", {}),
            "topics": sentiment.get("topics", []),
        },
        "comments": comments,
        "methodology": insights.get("methodology", {}),
        "privacy_notice": privacy_notice,
    }


def generate_report(
    conn: psycopg.Connection,
    actor: Principal,
    *,
    faculty_id: int | None = None,
    former_faculty_id: int | None = None,
    academic_year: str,
    semester_number: int,
    section: str | None = None,
    request=None,
) -> dict:
    """Create or refresh a generated (not yet sent) report."""
    if (faculty_id is None) == (former_faculty_id is None):
        raise ValueError("Provide exactly one of faculty_id or former_faculty_id.")
    _validate_scope(conn, academic_year, semester_number)

    if former_faculty_id is not None:
        former = _former_faculty_meta(conn, former_faculty_id)
        if former is None:
            raise FacultyNotFound("Former faculty member is not available.")
        owner_column = "former_faculty_id"
        owner_id = former_faculty_id
        lock_key = (
            f"former_report:{former_faculty_id}:{academic_year}:"
            f"{semester_number}:{section or 'all'}"
        )
    else:
        faculty = _faculty_meta(conn, int(faculty_id))
        if faculty is None or faculty["status"] != "approved":
            raise FacultyNotFound("Faculty member is not available or not approved.")
        owner_column = "faculty_id"
        owner_id = int(faculty_id)
        lock_key = (
            f"faculty_report:{faculty_id}:{academic_year}:"
            f"{semester_number}:{section or 'all'}"
        )

    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (lock_key,))
            cur.execute(
                f"""
                SELECT report_id, status
                FROM faculty_performance_reports
                WHERE {owner_column} = %s
                  AND academic_year = %s AND semester_number = %s
                  AND section IS NOT DISTINCT FROM %s
                FOR UPDATE
                """,
                (owner_id, academic_year, semester_number, section),
            )
            existing = cur.fetchone()

        if existing is not None and existing["status"] == "sent":
            raise ReportAlreadySent(
                "This report has already been sent. Sent reports are immutable."
            )

        snapshot = build_snapshot(
            conn,
            faculty_id,
            former_faculty_id=former_faculty_id,
            academic_year=academic_year,
            semester_number=semester_number,
            section=section,
        )

        with conn.cursor() as cur:
            if existing is None:
                cur.execute(
                    """
                    INSERT INTO faculty_performance_reports
                        (faculty_id, former_faculty_id, academic_year, semester_number,
                         section, status, snapshot, generated_by, generated_at, updated_at)
                    VALUES (%s, %s, %s, %s, %s, 'generated', %s, %s,
                            CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                    RETURNING *
                    """,
                    (
                        faculty_id,
                        former_faculty_id,
                        academic_year,
                        semester_number,
                        section,
                        Jsonb(snapshot),
                        int(actor.id),
                    ),
                )
            else:
                cur.execute(
                    """
                    UPDATE faculty_performance_reports
                    SET status = 'generated',
                        snapshot = %s,
                        generated_by = %s,
                        generated_at = CURRENT_TIMESTAMP,
                        sent_by = NULL,
                        sent_at = NULL,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE report_id = %s
                    RETURNING *
                    """,
                    (Jsonb(snapshot), int(actor.id), existing["report_id"]),
                )
            row = cur.fetchone()

        audit_details: dict[str, Any] = {
            "academic_year": academic_year,
            "semester_number": semester_number,
            "section": section,
            "response_count": snapshot["overall"]["response_count"],
        }
        if faculty_id is not None:
            audit_details["faculty_id"] = faculty_id
        else:
            audit_details["is_former"] = True

        write_audit(
            conn,
            actor,
            "faculty_report.generate",
            entity_type="faculty_performance_report",
            entity_id=row["report_id"],
            details=audit_details,
            request=request,
        )

    # Application logs record only the report identifier and scope, never the
    # faculty name, email or internal faculty id.
    logger.info(
        "Generated performance report %s (%s, semester %s, section %s).",
        row["report_id"],
        academic_year,
        semester_number,
        section or "all",
    )
    return _report_detail(row)


def send_report(
    conn: psycopg.Connection,
    actor: Principal,
    report_id: int,
    *,
    request=None,
) -> tuple[dict, bool]:
    """Publish a generated report to its faculty member.

    Returns ``(report, already_sent)``. Sending an already sent report is an
    idempotent no-op so a double click cannot produce an error.
    """
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM faculty_performance_reports WHERE report_id = %s FOR UPDATE",
                (report_id,),
            )
            row = cur.fetchone()
            if row is None:
                raise ReportNotFound("Performance report not found.")

            if row["faculty_id"] is None:
                raise FacultyNotFound(
                    "This faculty member has been permanently deleted; the report can no longer be sent."
                )

            if row["status"] == "sent":
                return _report_public(row), True

            cur.execute(
                """
                UPDATE faculty_performance_reports
                SET status = 'sent',
                    sent_by = %s,
                    sent_at = CURRENT_TIMESTAMP,
                    updated_at = CURRENT_TIMESTAMP
                WHERE report_id = %s
                RETURNING *
                """,
                (int(actor.id), report_id),
            )
            row = cur.fetchone()

        write_audit(
            conn,
            actor,
            "faculty_report.send",
            entity_type="faculty_performance_report",
            entity_id=report_id,
            details={
                "faculty_id": row["faculty_id"],
                "academic_year": row["academic_year"],
                "semester_number": row["semester_number"],
                "section": row.get("section"),
            },
            request=request,
        )

    logger.info("Sent performance report %s.", report_id)
    return _report_public(row), False


def list_report_status(
    conn: psycopg.Connection,
    *,
    academic_year: str,
    semester_number: int,
    section: str | None = None,
) -> dict:
    """One row per faculty member who teaches (or has a report) in the scope.

    Report-link scope rules:

    * All sections (``section is None``) only links aggregate reports
      (``section IS NULL``); a section-specific report can never drive the
      aggregate row's Preview/PDF/Send actions.
    * A section filter prefers the exact-section report. When none exists it
      falls back to the aggregate report for that faculty member so a generated
      or sent aggregate is not shown as Pending; the row's ``section`` remains
      ``None`` so the aggregate scope stays explicit. Faculty without an
      offering in the filtered section are not added solely by the fallback.
    """
    _validate_scope(conn, academic_year, semester_number)
    offering_section = "AND co.section = %s" if section else ""
    if section:
        report_join = "AND (r.section = %s OR r.section IS NULL)"
        report_order = "CASE WHEN r.section = %s THEN 0 ELSE 1 END,"
        report_scope_params: list[Any] = [academic_year, semester_number, section]
        ordering_params: list[Any] = [section]
        report_present_condition = "(r.report_id IS NOT NULL AND r.section IS NOT NULL)"
    else:
        report_join = "AND r.section IS NULL"
        report_order = ""
        report_scope_params = [academic_year, semester_number]
        ordering_params = []
        report_present_condition = "r.report_id IS NOT NULL"

    offering_scope_params = [academic_year, semester_number] + (
        [section] if section else []
    )
    branch_params = (
        offering_scope_params  # offering_count
        + offering_scope_params  # response_count
        + report_scope_params  # LEFT JOIN report
        + offering_scope_params  # EXISTS offering / WHERE report
        + ordering_params  # ORDER BY exact-section preference
    )
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT * FROM (
                SELECT * FROM (
                    SELECT DISTINCT ON (f.faculty_id)
                           f.faculty_id, NULL::integer AS former_faculty_id,
                           f.name, f.email, d.name AS department_name,
                           FALSE AS is_former,
                           (
                               SELECT COUNT(*)::int
                               FROM course_offerings co
                               WHERE co.faculty_id = f.faculty_id
                                 AND co.academic_year = %s
                                 AND co.semester_number = %s
                                 {offering_section}
                           ) AS offering_count,
                           (
                               SELECT COUNT(DISTINCT fb.feedback_id)::int
                               FROM course_offerings co
                               JOIN feedback fb ON fb.offering_id = co.offering_id
                               WHERE co.faculty_id = f.faculty_id
                                 AND co.academic_year = %s
                                 AND co.semester_number = %s
                                 {offering_section}
                           ) AS response_count,
                           r.report_id, r.status, r.generated_at, r.sent_at, r.section
                    FROM faculty f
                    JOIN departments d ON d.id = f.department_id
                    LEFT JOIN faculty_performance_reports r
                      ON r.faculty_id = f.faculty_id
                     AND r.academic_year = %s
                     AND r.semester_number = %s
                     {report_join}
                    WHERE f.status = 'approved'
                      AND (
                          EXISTS (
                              SELECT 1 FROM course_offerings co
                              WHERE co.faculty_id = f.faculty_id
                                AND co.academic_year = %s
                                AND co.semester_number = %s
                                {offering_section}
                          )
                          OR {report_present_condition}
                      )
                    ORDER BY f.faculty_id, {report_order}
                             r.updated_at DESC NULLS LAST, r.report_id DESC
                ) active

                UNION ALL

                SELECT * FROM (
                    SELECT DISTINCT ON (ff.former_faculty_id)
                           NULL::integer AS faculty_id, ff.former_faculty_id,
                           ff.label AS name, NULL::varchar AS email,
                           COALESCE(d.name, '') AS department_name,
                           TRUE AS is_former,
                           (
                               SELECT COUNT(*)::int
                               FROM course_offerings co
                               WHERE co.former_faculty_id = ff.former_faculty_id
                                 AND co.academic_year = %s
                                 AND co.semester_number = %s
                                 {offering_section}
                           ) AS offering_count,
                           (
                               SELECT COUNT(DISTINCT fb.feedback_id)::int
                               FROM course_offerings co
                               JOIN feedback fb ON fb.offering_id = co.offering_id
                               WHERE co.former_faculty_id = ff.former_faculty_id
                                 AND co.academic_year = %s
                                 AND co.semester_number = %s
                                 {offering_section}
                           ) AS response_count,
                           r.report_id, r.status, r.generated_at, r.sent_at, r.section
                    FROM former_faculty ff
                    LEFT JOIN departments d ON d.id = ff.department_id
                    LEFT JOIN faculty_performance_reports r
                      ON r.former_faculty_id = ff.former_faculty_id
                     AND r.academic_year = %s
                     AND r.semester_number = %s
                     {report_join}
                    WHERE EXISTS (
                              SELECT 1 FROM course_offerings co
                              WHERE co.former_faculty_id = ff.former_faculty_id
                                AND co.academic_year = %s
                                AND co.semester_number = %s
                                {offering_section}
                          )
                       OR {report_present_condition}
                    ORDER BY ff.former_faculty_id, {report_order}
                             r.updated_at DESC NULLS LAST, r.report_id DESC
                ) former
            ) ranked
            ORDER BY ranked.name
            """,
            tuple(branch_params * 2),
        )
        rows = list(cur.fetchall())

    items: list[dict] = []
    counts = {"total": 0, "pending": 0, "generated": 0, "sent": 0}
    for row in rows:
        status = row["status"] or "pending"
        counts["total"] += 1
        counts[status] = counts.get(status, 0) + 1
        items.append(
            {
                "faculty_id": row["faculty_id"],
                "former_faculty_id": row["former_faculty_id"],
                "is_former": row["is_former"],
                "name": row["name"],
                "email": row["email"],
                "department_name": row["department_name"],
                "offering_count": row["offering_count"],
                "response_count": row["response_count"],
                "report_id": row["report_id"],
                "section": row["section"],
                "status": status,
                "generated_at": _iso(row["generated_at"]),
                "sent_at": _iso(row["sent_at"]),
            }
        )

    return {
        "academic_year": academic_year,
        "semester_number": semester_number,
        "section": section,
        "counts": counts,
        "faculty": items,
    }


def get_report_for_admin(conn: psycopg.Connection, report_id: int) -> dict:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM faculty_performance_reports WHERE report_id = %s",
            (report_id,),
        )
        row = cur.fetchone()
    if row is None:
        raise ReportNotFound("Performance report not found.")
    return _report_detail(row)


def get_report_for_faculty(
    conn: psycopg.Connection, report_id: int, faculty_id: int
) -> dict:
    """Only the owner can read a report, and only after it has been sent."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT * FROM faculty_performance_reports
            WHERE report_id = %s AND faculty_id = %s AND status = 'sent'
            """,
            (report_id, faculty_id),
        )
        row = cur.fetchone()
    if row is None:
        # Deliberately indistinguishable from a missing report so a faculty
        # member cannot probe another person's generated reports.
        raise ReportNotFound("Performance report not found.")
    return _report_detail(row)


def list_sent_for_faculty(conn: psycopg.Connection, faculty_id: int) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT report_id, faculty_id, academic_year, semester_number, section,
                   status, generated_at, sent_at, updated_at, snapshot
            FROM faculty_performance_reports
            WHERE faculty_id = %s AND status = 'sent'
            ORDER BY sent_at DESC NULLS LAST, report_id DESC
            """,
            (faculty_id,),
        )
        return [_report_public(row) for row in cur.fetchall()]


# ---------------------------------------------------------------------------
# PDF rendering
# ---------------------------------------------------------------------------


def _kv_table(rows: list[tuple[str, Any]]) -> Table:
    styles = _styles()
    body = [
        [
            Paragraph(_safe(label), styles["SmallMuted"]),
            Paragraph(_safe(value), styles["Normal"]),
        ]
        for label, value in rows
    ]
    table = Table(body, colWidths=[38 * mm, 120 * mm])
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#e2e8f0")),
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f8fafc")),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return table


def _bullets(items: Any, key: str, label: str) -> list[Paragraph]:
    styles = _styles()
    output: list[Paragraph] = []
    if not isinstance(items, list):
        items = []
    if not items:
        output.append(
            Paragraph(
                f"No {label} reached the reporting threshold for this semester.",
                styles["SmallMuted"],
            )
        )
        return output
    for item in items:
        if not isinstance(item, dict):
            continue
        title = item.get("title") or item.get("area") or "Observation"
        evidence = item.get("evidence") or item.get("recommendation") or ""
        output.append(
            Paragraph(_safe(f"<b>{title}</b> - {evidence}"), styles["SmallMuted"])
        )
    return output


def render_pdf(snapshot: dict) -> bytes:
    """Render a stored snapshot as a self-contained A4 PDF."""
    if not isinstance(snapshot, dict):
        snapshot = {}
    styles = _styles()
    styles.add(
        ParagraphStyle(
            name="MetaLine",
            parent=styles["Normal"],
            fontSize=9,
            textColor=colors.HexColor("#475569"),
        )
    )
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=20 * mm,
    )
    faculty = snapshot.get("faculty")
    faculty = faculty if isinstance(faculty, dict) else {}
    overall = snapshot.get("overall")
    overall = overall if isinstance(overall, dict) else {}
    sentiment_block = snapshot.get("sentiment")
    sentiment_block = sentiment_block if isinstance(sentiment_block, dict) else {}
    sentiment = sentiment_block.get("summary")
    sentiment = sentiment if isinstance(sentiment, dict) else {}
    topics = sentiment_block.get("topics")
    topics = topics if isinstance(topics, list) else []

    faculty_name = faculty.get("former_faculty_label") or faculty.get("name", "")
    meta_rows: list[tuple[str, Any]] = [("Faculty", faculty_name)]
    if faculty.get("faculty_id") is not None:
        meta_rows.append(("Faculty ID", faculty.get("faculty_id")))
    if faculty.get("department"):
        meta_rows.append(("Department", faculty.get("department")))
    if faculty.get("email"):
        meta_rows.append(("Email", faculty.get("email")))
    meta_rows.extend(
        [
            ("Academic year", snapshot.get("academic_year", "")),
            ("Semester", f"Semester {snapshot.get('semester_number', '')}"),
            ("Section", snapshot.get("section") or "All sections"),
            ("Generated", _format_timestamp(snapshot.get("generated_at"))),
        ]
    )

    story: list[Any] = [
        Paragraph("FacultyInsight", styles["Title"]),
        Paragraph("End-of-Semester Faculty Performance Report", styles["Heading1"]),
        Spacer(1, 8),
        _kv_table(meta_rows),
        Spacer(1, 10),
    ]

    summary = Table(
        [
            ["Overall average", "Responses", "Subjects"],
            [
                f"{float(overall.get('average_rating') or 0):.2f} / 5",
                str(overall.get("response_count") or 0),
                str(_subject_count(snapshot)),
            ],
        ],
        colWidths=[55 * mm, 45 * mm, 58 * mm],
    )
    summary.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#ccfbf1")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 10),
                ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#99f6e4")),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    story.append(summary)

    story.append(Paragraph("Subject performance", styles["SectionTitle"]))
    subject_rows = snapshot.get("subject_summary") or []
    subject_rows = subject_rows if isinstance(subject_rows, list) else []
    if subject_rows:
        report_section = snapshot.get("section")
        story.append(
            _table(
                [["Code", "Subject", "Section", "Average", "Responses"]]
                + [
                    [
                        row.get("subject_code", ""),
                        row.get("subject_name", ""),
                        row.get("section")
                        or report_section
                        or "All sections",
                        f"{float(row.get('average_rating') or 0):.2f}",
                        row.get("response_count", 0),
                    ]
                    for row in subject_rows
                    if isinstance(row, dict)
                ],
                [22 * mm, 72 * mm, 26 * mm, 24 * mm, 26 * mm],
            )
        )
    else:
        story.append(
            Paragraph("No offerings were recorded for this semester.", styles["SmallMuted"])
        )

    story.append(Paragraph("Question-wise ratings", styles["SectionTitle"]))
    question_rows = snapshot.get("question_stats") or []
    question_rows = question_rows if isinstance(question_rows, list) else []
    if question_rows:
        story.append(
            _table(
                [["Question", "Average", "Ratings"]]
                + [
                    [
                        row.get("question_text", ""),
                        f"{float(row.get('average_rating') or 0):.2f}",
                        row.get("response_count", 0),
                    ]
                    for row in question_rows
                    if isinstance(row, dict)
                ],
                [112 * mm, 24 * mm, 22 * mm],
            )
        )
    else:
        story.append(Paragraph("No question ratings are available.", styles["SmallMuted"]))

    rating_rows = snapshot.get("rating_distribution") or []
    rating_rows = rating_rows if isinstance(rating_rows, list) else []
    if rating_rows:
        story.append(Paragraph("Rating distribution", styles["SectionTitle"]))
        story.append(
            _table(
                [["Rating", "Label", "Count", "Share"]]
                + [
                    [
                        row.get("rating", ""),
                        row.get("label", ""),
                        row.get("count", 0),
                        f"{float(row.get('percentage') or 0):.1f}%",
                    ]
                    for row in rating_rows
                    if isinstance(row, dict)
                ],
                [22 * mm, 60 * mm, 30 * mm, 30 * mm],
            )
        )

    story.append(Paragraph("Strengths", styles["SectionTitle"]))
    story.extend(_bullets(snapshot.get("strengths") or [], "evidence", "strength"))

    story.append(Paragraph("Areas for improvement", styles["SectionTitle"]))
    story.extend(
        _bullets(snapshot.get("improvement_areas") or [], "evidence", "improvement area")
    )

    recommendations = snapshot.get("recommendations") or []
    recommendations = recommendations if isinstance(recommendations, list) else []
    if recommendations:
        story.append(Paragraph("Recommended actions", styles["SectionTitle"]))
        for item in recommendations:
            if not isinstance(item, dict):
                continue
            story.append(
                Paragraph(
                    _safe(
                        f"<b>{item.get('area', 'Area')}</b> - {item.get('recommendation', '')}"
                    ),
                    styles["SmallMuted"],
                )
            )

    story.append(Paragraph("Student sentiment overview", styles["SectionTitle"]))
    story.append(
        _table(
            [
                ["Positive", "Neutral", "Needs Improvement", "Total comments"],
                [
                    sentiment.get("positive", 0),
                    sentiment.get("neutral", 0),
                    sentiment.get("negative", 0),
                    sentiment.get("total_comments", 0),
                ],
            ],
            [36 * mm, 30 * mm, 44 * mm, 40 * mm],
        )
    )
    if topics:
        story.append(Paragraph("Recurring topics", styles["SectionTitle"]))
        story.append(
            _table(
                [["Topic", "Mentions", "Positive", "Neutral", "Needs Improvement"]]
                + [
                    [
                        row.get("topic", ""),
                        row.get("mentions", 0),
                        row.get("positive", 0),
                        row.get("neutral", 0),
                        row.get("negative", 0),
                    ]
                    for row in topics
                    if isinstance(row, dict)
                ],
                [62 * mm, 20 * mm, 24 * mm, 24 * mm, 30 * mm],
            )
        )

    comments = snapshot.get("comments") or []
    comments = comments if isinstance(comments, list) else []
    if comments:
        story.append(Paragraph("Selected comments", styles["SectionTitle"]))
        story.append(
            Paragraph(
                "Comments are retained verbatim and may mention a person; student "
                "names, USNs and submission identifiers are not stored in the snapshot.",
                styles["SmallMuted"],
            )
        )
        for row in comments:
            if not isinstance(row, dict):
                continue
            label = _sentiment_display_label(str(row.get("sentiment", "")))
            story.append(
                Paragraph(
                    _safe(
                        f"<b>{row.get('subject_code', '')} - {label}</b>"
                    ),
                    styles["SmallMuted"],
                )
            )
            story.append(Paragraph(_safe(row.get("comment", "")), styles["Normal"]))
            story.append(Spacer(1, 5))

    methodology = snapshot.get("methodology") or {}
    methodology = methodology if isinstance(methodology, dict) else {}
    story.append(Paragraph("Method and privacy", styles["SectionTitle"]))
    if methodology:
        story.append(
            Paragraph(
                _safe(
                    "Ratings: "
                    + str(methodology.get("rating_averaging", ""))
                    + ". Strength threshold: "
                    + str(methodology.get("strength_threshold", ""))
                    + ". Improvement threshold: "
                    + str(methodology.get("improvement_threshold", ""))
                    + "."
                ),
                styles["SmallMuted"],
            )
        )
    sentiment_snapshot = snapshot.get("sentiment")
    sentiment_snapshot = sentiment_snapshot if isinstance(sentiment_snapshot, dict) else {}
    summary_text = sentiment_snapshot.get("summary")
    summary_text = summary_text if isinstance(summary_text, dict) else {}
    if summary_text:
        story.append(
            Paragraph(
                _safe(
                    "Sentiment method: "
                    + str(summary_text.get("method", "lexicon-v1"))
                    + ". "
                    + str(summary_text.get("limitations", ""))
                ),
                styles["SmallMuted"],
            )
        )
    story.append(
        Paragraph(
            _safe(
                snapshot.get("privacy_notice")
                or (
                    "Report aggregates and verbatim comments only; student account "
                    "identifiers are not included, but comment text may mention a person."
                )
            ),
            styles["SmallMuted"],
        )
    )

    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buffer.getvalue()


def report_filename(snapshot: dict) -> str:
    if not isinstance(snapshot, dict):
        snapshot = {}
    faculty = snapshot.get("faculty")
    faculty = faculty if isinstance(faculty, dict) else {}
    faculty_id = faculty.get("faculty_id")
    if faculty_id is None:
        label = faculty.get("former_faculty_label") or faculty.get("name") or "report"
        faculty_id = re.sub(r"[^A-Za-z0-9]+", "-", str(label)).strip("-").lower() or "report"
    year = snapshot.get("academic_year", "year")
    semester = snapshot.get("semester_number", "sem")
    section = snapshot.get("section")
    suffix = f"-sec-{section}" if section else ""
    return f"faculty-performance-{faculty_id}-{year}-sem-{semester}{suffix}.pdf"
