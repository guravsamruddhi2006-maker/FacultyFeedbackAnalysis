from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.analytics.service import admin_dashboard, faculty_dashboard
from app.services.completion_service import RosterUnavailable, get_completion


class PendingListEmpty(Exception):
    """Every registered student has submitted, so no pending PDF is produced."""


def _safe(value: Any) -> str:
    return str(value if value is not None else "").encode("latin-1", "replace").decode("latin-1")


def _filter_text(filters: dict[str, Any]) -> str:
    parts = []
    for key, label in (
        ("academic_year", "Academic year"),
        ("semester_number", "Semester"),
        ("section", "Section"),
        ("subject_code", "Subject"),
        ("faculty_id", "Faculty ID"),
    ):
        if filters.get(key):
            parts.append(f"{label}: {filters[key]}")
    if filters.get("former_faculty_label"):
        parts.append(f"Former faculty: {filters['former_faculty_label']}")
    elif filters.get("former_faculty_id"):
        parts.append(f"Former faculty ID: {filters['former_faculty_id']}")
    return "; ".join(parts) if parts else "All available data"


_SENTIMENT_DISPLAY_LABELS = {
    "positive": "Positive",
    "neutral": "Neutral",
    "negative": "Needs Improvement",
    "positive_pct": "Positive %",
    "neutral_pct": "Neutral %",
    "negative_pct": "Needs Improvement %",
    "total": "Total",
    "method": "Method",
    "limitations": "Limitations",
}


def _sentiment_display_label(value: str) -> str:
    """Return the user-facing label for an internal sentiment value.

    The analytics pipeline keeps using ``positive``/``neutral``/``negative``;
    this mapping only changes what appears in exported reports.
    """
    return _SENTIMENT_DISPLAY_LABELS.get(value, value.replace("_", " ").title())


def build_faculty_report(
    conn,
    faculty_id: int,
    *,
    academic_year: str | None,
    semester_number: int | None,
    subject_code: str | None,
    fmt: str,
    section: str | None = None,
) -> tuple[bytes, str, str]:
    data = faculty_dashboard(
        conn,
        faculty_id,
        academic_year=academic_year,
        semester_number=semester_number,
        subject_code=subject_code,
        section=section,
    )
    faculty = dict(data.get("faculty") or {})
    if not faculty:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT faculty_id, name, email FROM faculty WHERE faculty_id = %s",
                (faculty_id,),
            )
            faculty = dict(cur.fetchone() or {})
    if faculty.get("faculty_id") is None:
        faculty["faculty_id"] = faculty_id
    name = faculty.get("name", "Faculty")
    filters = data["filters"]
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    filename = f"faculty-performance-{faculty_id}-{stamp}.{fmt}"
    if fmt == "csv":
        return _faculty_csv(data, faculty), "text/csv; charset=utf-8", filename
    return _faculty_pdf(data, faculty), "application/pdf", filename


def build_admin_report(
    conn,
    *,
    academic_year: str | None,
    semester_number: int | None,
    subject_code: str | None,
    faculty_id: int | None,
    former_faculty_id: int | None = None,
    fmt: str,
    section: str | None = None,
) -> tuple[bytes, str, str]:
    data = admin_dashboard(
        conn,
        academic_year=academic_year,
        semester_number=semester_number,
        subject_code=subject_code,
        faculty_id=faculty_id,
        former_faculty_id=former_faculty_id,
        section=section,
    )
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    filters = data["filters"]
    filename = f"department-analytics-{stamp}.{fmt}"
    if fmt == "csv":
        return _admin_csv(data, filters), "text/csv; charset=utf-8", filename
    return _admin_pdf(data, filters), "application/pdf", filename


def build_completion_report(
    conn,
    faculty_id: int,
    *,
    subject_code: str,
    academic_year: str,
    semester_number: int,
    fmt: str = "pdf",
    section: str | None = None,
) -> tuple[bytes, str, str]:
    """Build the pending-student PDF or CSV from the verified roster only."""
    data = get_completion(
        conn,
        faculty_id,
        subject_code=subject_code,
        academic_year=academic_year,
        semester_number=semester_number,
        section=section,
    )
    if not data["roster_available"]:
        raise RosterUnavailable(
            "No verified class roster exists for this subject, academic year and semester. "
            "An administrator must add the enrolled students before a pending list can be exported."
        )

    with conn.cursor() as cur:
        cur.execute("SELECT name FROM faculty WHERE faculty_id = %s", (faculty_id,))
        faculty = cur.fetchone() or {}
    faculty_name = faculty.get("name") or "Faculty"

    period = data.get("period")
    if period and period.get("start_date") and period.get("end_date"):
        period_text = f"{period['start_date'][:10]} to {period['end_date'][:10]}"
        period_text += " (open)" if period.get("is_open") else " (closed)"
    else:
        period_text = "Not configured"

    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    section_slug = f"-sec-{data['section']}" if data.get("section") else ""
    filename = (
        f"feedback-completion-{data['subject_code']}-{academic_year}-"
        f"sem-{semester_number}{section_slug}-{stamp}.{fmt}"
    )

    if fmt == "csv":
        return _completion_csv(data, faculty_name, period_text), "text/csv; charset=utf-8", filename

    styles = _styles()
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=20 * mm,
    )
    story: list[Any] = [
        Paragraph("FacultyInsight", styles["Title"]),
        Paragraph("Student Feedback Completion Report", styles["Heading1"]),
        Paragraph(_safe(f"Faculty: {faculty_name}"), styles["Normal"]),
        Paragraph(
            _safe(f"Subject: {data['subject_code']} - {data['subject_name']}"),
            styles["Normal"],
        ),
        Paragraph(
            _safe(
                f"Academic year: {data['academic_year']} | Semester: {data['semester_number']}"
                + (f" | Section: {data['section']}" if data.get("section") else "")
            ),
            styles["Normal"],
        ),
        Paragraph(_safe(f"Feedback period: {period_text}"), styles["SmallMuted"]),
        Paragraph(
            _safe(f"Generated: {datetime.now().strftime('%d %b %Y, %H:%M')}"),
            styles["SmallMuted"],
        ),
        Spacer(1, 8),
    ]

    summary = Table(
        [
            ["Eligible students", "Submitted", "Pending", "Completion"],
            [
                data["eligible_count"],
                data["submitted_count"],
                data["pending_count"],
                f"{data['completion_percentage']:.1f}%",
            ],
        ],
        colWidths=[45 * mm, 38 * mm, 38 * mm, 45 * mm],
    )
    summary.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f766e")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 10),
                ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#99f6e4")),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    story.extend(
        [
            summary,
            Paragraph("Students Who Have Not Submitted Feedback", styles["SectionTitle"]),
            Paragraph(
                _safe(
                    "The students below are on the verified roster and have not submitted "
                    "feedback for this subject and period."
                ),
                styles["SmallMuted"],
            ),
        ]
    )
    if data["pending_students"]:
        story.append(
            _table(
                [["USN", "Student name", "Department"]]
                + [
                    [
                        row["student_id"],
                        row["name"],
                        row.get("department_name", ""),
                    ]
                    for row in data["pending_students"]
                ],
                [40 * mm, 55 * mm, 65 * mm],
            )
        )
    else:
        story.append(
            Paragraph(
                "All students on the verified roster have submitted feedback for this scope.",
                styles["Normal"],
            )
        )

    story.append(Paragraph("Privacy and scope", styles["SectionTitle"]))
    story.append(Paragraph(_safe(data["privacy_notice"]), styles["SmallMuted"]))
    story.append(Paragraph(_safe(data["methodology"]), styles["SmallMuted"]))
    story.append(
        Paragraph(
            "This report contains completion status only. It contains no ratings, comments, "
            "sentiment results or internal feedback identifiers.",
            styles["SmallMuted"],
        )
    )

    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buffer.getvalue(), "application/pdf", filename


def build_pending_students_report(
    conn,
    faculty_id: int,
    *,
    subject_code: str,
    academic_year: str,
    semester_number: int,
    section: str | None = None,
) -> tuple[bytes, str, str]:
    """Build the two-column pending-student PDF for one owned subject.

    This report is deliberately narrower than the completion report: it lists
    only the student name and student ID, with no status or department columns.
    It is produced only when the verified roster has at least one pending student.
    """
    data = get_completion(
        conn,
        faculty_id,
        subject_code=subject_code,
        academic_year=academic_year,
        semester_number=semester_number,
        section=section,
    )
    if not data["roster_available"]:
        raise RosterUnavailable(
            "No verified class roster exists for this subject, academic year, semester and section. "
            "An administrator must add the enrolled students before a pending list can be exported."
        )
    if not data["pending_students"]:
        raise PendingListEmpty(
            "All registered students have submitted their feedback for this subject."
        )

    with conn.cursor() as cur:
        cur.execute("SELECT name FROM faculty WHERE faculty_id = %s", (faculty_id,))
        faculty = cur.fetchone() or {}
    faculty_name = faculty.get("name") or "Faculty"

    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    section_slug = f"-sec-{data['section']}" if data.get("section") else ""
    filename = (
        f"pending-students-{data['subject_code']}-{academic_year}-"
        f"sem-{semester_number}{section_slug}-{stamp}.pdf"
    )

    styles = _styles()
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=20 * mm,
    )
    story: list[Any] = [
        Paragraph("FacultyInsight", styles["Title"]),
        Paragraph("Students Who Have Not Submitted Feedback", styles["Heading1"]),
        Paragraph(_safe(f"Faculty: {faculty_name}"), styles["Normal"]),
        Paragraph(
            _safe(f"Subject: {data['subject_code']} - {data['subject_name']}"),
            styles["Normal"],
        ),
        Paragraph(_safe(f"Subject code: {data['subject_code']}"), styles["Normal"]),
        Paragraph(
            _safe(
                f"Academic year: {data['academic_year']} | Semester: {data['semester_number']}"
                + (f" | Section: {data['section']}" if data.get("section") else "")
            ),
            styles["Normal"],
        ),
        Paragraph(
            _safe(f"Generated: {datetime.now().strftime('%d %b %Y, %H:%M')}"),
            styles["SmallMuted"],
        ),
        Spacer(1, 8),
    ]

    story.append(
        _table(
            [["Student Name", "Student ID"]]
            + [
                [row["name"], row["student_id"]]
                for row in data["pending_students"]
            ],
            [104 * mm, 56 * mm],
        )
    )
    story.append(Spacer(1, 10))
    story.append(
        Paragraph(
            _safe(
                "This report lists only students on the verified class roster who have "
                "not submitted feedback for this subject and period. It contains no "
                "ratings, comments or internal feedback identifiers."
            ),
            styles["SmallMuted"],
        )
    )

    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buffer.getvalue(), "application/pdf", filename


def _completion_csv(
    data: dict[str, Any], faculty_name: str, period_text: str
) -> bytes:
    """CSV twin of the pending-student PDF.

    Only pending students are listed. Submitted identities, ratings and comments
    are never included.
    """
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["FacultyInsight - Student Feedback Completion Report"])
    writer.writerow(["Faculty", faculty_name])
    writer.writerow(["Subject", f"{data['subject_code']} - {data['subject_name']}"])
    writer.writerow(["Academic year", data["academic_year"]])
    writer.writerow(["Semester", data["semester_number"]])
    writer.writerow(["Section", data.get("section") or "Not assigned"])
    writer.writerow(["Feedback period", period_text])
    writer.writerow(["Generated", datetime.now().strftime("%d %b %Y, %H:%M")])
    writer.writerow(["Eligible students", data["eligible_count"]])
    writer.writerow(["Submitted", data["submitted_count"]])
    writer.writerow(["Pending", data["pending_count"]])
    writer.writerow(["Completion %", f"{data['completion_percentage']:.1f}"])
    writer.writerow([])
    writer.writerow(["Students Who Have Not Submitted Feedback"])
    writer.writerow(["S.No", "USN", "Student name", "Department", "Semester", "Subject"])
    for index, row in enumerate(data["pending_students"], start=1):
        writer.writerow(
            [
                index,
                row["student_id"],
                row["name"],
                row.get("department_name", ""),
                data["semester_number"],
                data["subject_code"],
            ]
        )
    writer.writerow([])
    writer.writerow(["Privacy", data["privacy_notice"]])
    writer.writerow(["Methodology", data["methodology"]])
    return output.getvalue().encode("utf-8")


def _faculty_csv(data: dict[str, Any], faculty: dict[str, Any]) -> bytes:
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["FacultyInsight - Faculty Performance Report"])
    writer.writerow(["Faculty", faculty.get("name", "")])
    writer.writerow(["Faculty ID", faculty.get("faculty_id", "")])
    writer.writerow(["Filters", _filter_text(data["filters"])])
    writer.writerow(["Overall average", data["overall"]["average_rating"]])
    writer.writerow(["Responses", data["overall"]["response_count"]])
    writer.writerow([
        "Privacy",
        "No student account identifiers are included; comments are verbatim and may mention a person.",
    ])
    writer.writerow([])
    writer.writerow(["Question-wise ratings"])
    writer.writerow(["Question", "Average", "Ratings"])
    for row in data["question_stats"]:
        writer.writerow([row["question_text"], row["average_rating"], row["response_count"]])
    writer.writerow([])
    writer.writerow(["Subject summary"])
    writer.writerow([
        "Subject code",
        "Subject",
        "Academic year",
        "Semester",
        "Section",
        "Average",
        "Responses",
    ])
    for row in data["subject_summary"]:
        writer.writerow([
            row["subject_code"],
            row["subject_name"],
            row.get("academic_year") or "",
            row["semester_number"],
            row.get("section") or "",
            row["average_rating"],
            row["response_count"],
        ])
    writer.writerow([])
    writer.writerow(["Rating distribution"])
    writer.writerow(["Rating", "Label", "Count", "Percent"])
    for row in data["rating_distribution"]:
        writer.writerow([row["rating"], row["label"], row["count"], row["percentage"]])
    writer.writerow([])
    writer.writerow(["Academic-year trend (same faculty only)"])
    writer.writerow(["Academic year", "Average", "Responses"])
    for row in data["trend"]:
        writer.writerow([row["academic_year"], row["average_rating"], row["response_count"]])
    writer.writerow([])
    writer.writerow(["Evidence-based strengths"])
    for row in data["strengths"]:
        writer.writerow([row["title"], row["evidence"]])
    writer.writerow(["Evidence-based improvement areas"])
    for row in data["improvement_areas"]:
        writer.writerow([row["title"], row["evidence"]])
    writer.writerow([])
    writer.writerow(["Student comments (verbatim)"])
    writer.writerow(["Subject", "Academic year", "Section", "Comment", "Sentiment", "Confidence"])
    for row in data["comments"]:
        writer.writerow([
            row["subject_code"],
            row["academic_year"],
            row.get("section") or "",
            row["comment"],
            _sentiment_display_label(row["sentiment"]["label"]),
            row["sentiment"]["confidence"],
        ])
    writer.writerow([])
    writer.writerow(["Sentiment method", data["sentiment"]["summary"]["method"]])
    writer.writerow(["Sentiment limitation", data["sentiment"]["summary"]["limitations"]])
    return output.getvalue().encode("utf-8")


def _admin_csv(data: dict[str, Any], filters: dict[str, Any]) -> bytes:
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["FacultyInsight - Department Analytics Report"])
    writer.writerow(["Filters", _filter_text(filters)])
    writer.writerow(["Privacy", "Aggregated data only. Student identities are excluded."])
    writer.writerow([])
    writer.writerow(["Department summary"])
    writer.writerow(["Metric", "Value"])
    for key, value in data["counts"].items():
        writer.writerow([key.replace("_", " ").title(), value])
    writer.writerow(["Department average rating", data["counts"].get("average_rating", 0)])
    writer.writerow(["Feedback submission coverage %", data["submission_rate"]])
    writer.writerow([])
    writer.writerow(["Faculty performance"])
    writer.writerow(["Faculty", "Offerings", "Responses", "Average"])
    for row in data["faculty_performance"]:
        writer.writerow([row["name"], row["offering_count"], row["response_count"], row["average_rating"]])
    writer.writerow([])
    writer.writerow(["Semester analytics"])
    writer.writerow(["Semester", "Responses", "Average"])
    for row in data["semester_analytics"]:
        writer.writerow([row["semester_number"], row["response_count"], row["average_rating"]])
    writer.writerow([])
    writer.writerow(["Academic year comparison"])
    writer.writerow(["Academic year", "Responses", "Average"])
    for row in data["academic_year_comparison"]:
        writer.writerow([row["academic_year"], row["response_count"], row["average_rating"]])
    writer.writerow([])
    writer.writerow(["Most frequent improvement areas"])
    for row in data["improvement_areas"]:
        writer.writerow([row["title"], row["evidence"]])
    writer.writerow([])
    writer.writerow(["Sentiment summary"])
    for key, value in data["sentiment"]["summary"].items():
        writer.writerow([_sentiment_display_label(key), value])
    writer.writerow([])
    writer.writerow(["Topics"])
    writer.writerow(["Topic", "Mentions", "Positive", "Neutral", "Needs Improvement"])
    for row in data["sentiment"]["topics"]:
        writer.writerow([row["topic"], row["mentions"], row["positive"], row["neutral"], row["negative"]])
    return output.getvalue().encode("utf-8")


def _styles():
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="SmallMuted", parent=styles["Normal"], fontSize=8, textColor=colors.HexColor("#64748b"), leading=11))
    styles.add(ParagraphStyle(name="SectionTitle", parent=styles["Heading2"], fontSize=13, textColor=colors.HexColor("#0f172a"), spaceBefore=10, spaceAfter=6))
    return styles


def _footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.HexColor("#64748b"))
    canvas.drawString(18 * mm, 12 * mm, "FacultyInsight - Turning Student Feedback into Better Teaching")
    canvas.drawRightString(192 * mm, 12 * mm, f"Page {doc.page}")
    canvas.restoreState()


def _table(rows: list[list[Any]], widths: list[float] | None = None) -> Table:
    table = Table([[Paragraph(_safe(cell), _styles()["SmallMuted"]) for cell in row] for row in rows], colWidths=widths, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f766e")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cbd5e1")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return table


def _faculty_pdf(data: dict[str, Any], faculty: dict[str, Any]) -> bytes:
    styles = _styles()
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=18 * mm, bottomMargin=20 * mm)
    story: list[Any] = [
        Paragraph("FacultyInsight", styles["Title"]),
        Paragraph("Faculty Performance Report", styles["Heading1"]),
        Paragraph(_safe(f"Faculty: {faculty.get('name', '')}"), styles["Normal"]),
        Paragraph(_safe(f"Filters: {_filter_text(data['filters'])}"), styles["SmallMuted"]),
        Paragraph(
            "No student account identifiers are included; comments are verbatim and may mention a person.",
            styles["SmallMuted"],
        ),
        Spacer(1, 8),
    ]
    summary = Table(
        [
            ["Overall average", "Responses", "Subject areas"],
            [f"{data['overall']['average_rating']:.2f} / 5", str(data["overall"]["response_count"]), str(len(data["subject_summary"]))],
        ],
        colWidths=[58 * mm, 45 * mm, 65 * mm],
    )
    summary.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#ccfbf1")),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#99f6e4")),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    story.extend([summary, Paragraph("Question-wise ratings", styles["SectionTitle"])])
    story.append(_table([["Question", "Average", "Ratings"]] + [[r["question_text"], f"{r['average_rating']:.2f}", r["response_count"]] for r in data["question_stats"]], [112, 28, 28]))
    story.append(Paragraph("Evidence-based strengths", styles["SectionTitle"]))
    if data["strengths"]:
        for item in data["strengths"]:
            story.append(Paragraph(_safe(f"<b>{item['title']}</b> - {item['evidence']}"), styles["SmallMuted"]))
    else:
        story.append(Paragraph("No strength reached the reporting threshold (3+ responses and 4.0+ average).", styles["SmallMuted"]))
    story.append(Paragraph("Evidence-based improvement areas", styles["SectionTitle"]))
    if data["improvement_areas"]:
        for item in data["improvement_areas"]:
            story.append(Paragraph(_safe(f"<b>{item['title']}</b> - {item['evidence']}"), styles["SmallMuted"]))
    else:
        story.append(Paragraph("No improvement area reached the reporting threshold (3+ responses and 3.0 or lower average).", styles["SmallMuted"]))
    story.append(Paragraph("Academic-year trend", styles["SectionTitle"]))
    story.append(_table([["Academic year", "Average", "Responses"]] + [[r["academic_year"], f"{r['average_rating']:.2f}", r["response_count"]] for r in data["trend"]], [58, 45, 45]))
    story.append(PageBreak())
    story.append(Paragraph("Student comments (verbatim)", styles["SectionTitle"]))
    story.append(
        Paragraph(
            "Comments may mention a person; student account identifiers are not included.",
            styles["SmallMuted"],
        )
    )
    story.append(Paragraph("Sentiment is produced by an explainable baseline unless a validated trained model is installed. Confidence is heuristic.", styles["SmallMuted"]))
    for row in data["comments"][:40]:
        story.append(Paragraph(_safe(f"<b>{row['subject_code']} ({row['academic_year']}) - {_sentiment_display_label(row['sentiment']['label'])}</b>"), styles["SmallMuted"]))
        story.append(Paragraph(_safe(row["comment"]), styles["Normal"]))
        story.append(Spacer(1, 5))
    story.append(Paragraph("NLP limitations", styles["SectionTitle"]))
    story.append(Paragraph(_safe(data["sentiment"]["summary"]["limitations"]), styles["SmallMuted"]))
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buffer.getvalue()


def _admin_pdf(data: dict[str, Any], filters: dict[str, Any]) -> bytes:
    styles = _styles()
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=18 * mm, bottomMargin=20 * mm)
    counts = data["counts"]
    story: list[Any] = [
        Paragraph("FacultyInsight", styles["Title"]),
        Paragraph("Department Analytics Report", styles["Heading1"]),
        Paragraph(_safe(f"Filters: {_filter_text(filters)}"), styles["SmallMuted"]),
        Paragraph("Aggregated data only. Student identities are excluded.", styles["SmallMuted"]),
        Spacer(1, 8),
    ]
    story.append(_table([
        ["Students", "Faculty", "Subjects", "Offerings", "Feedback"],
        [counts.get("total_students", 0), counts.get("total_faculty", 0), counts.get("total_subjects", 0), counts.get("offering_count", 0), counts.get("feedback_count", 0)],
    ], [34, 34, 34, 34, 34]))
    story.append(Paragraph(_safe(f"Department average rating: {counts.get('average_rating', 0):.2f}/5. Submission coverage: {data['submission_rate']}%."), styles["Normal"]))
    story.append(Paragraph("Faculty performance", styles["SectionTitle"]))
    story.append(_table([["Faculty", "Offerings", "Responses", "Average"]] + [[r["name"], r["offering_count"], r["response_count"], f"{r['average_rating']:.2f}"] for r in data["faculty_performance"]], [82, 25, 28, 28]))
    story.append(Paragraph("Semester analytics", styles["SectionTitle"]))
    story.append(_table([["Semester", "Responses", "Average"]] + [[r["semester_number"], r["response_count"], f"{r['average_rating']:.2f}"] for r in data["semester_analytics"]], [50, 40, 40]))
    story.append(Paragraph("Academic-year comparison", styles["SectionTitle"]))
    story.append(_table([["Academic year", "Responses", "Average"]] + [[r["academic_year"], r["response_count"], f"{r['average_rating']:.2f}"] for r in data["academic_year_comparison"]], [54, 38, 38]))
    story.append(Paragraph("Improvement areas with evidence", styles["SectionTitle"]))
    if data["improvement_areas"]:
        story.append(_table([["Area", "Evidence"]] + [[r["title"], r["evidence"]] for r in data["improvement_areas"]], [78, 85]))
    else:
        story.append(Paragraph("No improvement area reached the reporting threshold.", styles["SmallMuted"]))
    story.append(Paragraph("Sentiment overview", styles["SectionTitle"]))
    summary = data["sentiment"]["summary"]
    story.append(_table([["Positive", "Neutral", "Needs Improvement", "Method"], [summary["positive"], summary["neutral"], summary["negative"], summary["method"]]], [30, 30, 45, 55]))
    story.append(Paragraph(_safe(summary["limitations"]), styles["SmallMuted"]))
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buffer.getvalue()
