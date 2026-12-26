from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from psycopg import Connection

from app.core.deps import Principal, admin_required, faculty_required
from app.core.sections import normalize_section
from app.db import get_db
from app.schemas.reports import FacultyReportGenerate
from app.services.completion_service import CompletionScopeNotFound, RosterUnavailable
from app.services.performance_reports import (
    FacultyNotFound,
    ReportAlreadySent,
    ReportNotFound,
    ScopeNotFound,
    generate_report,
    get_report_for_admin,
    get_report_for_faculty,
    list_report_status,
    list_sent_for_faculty,
    render_pdf,
    report_filename,
    send_report,
)
from app.services.report_service import (
    PendingListEmpty,
    build_admin_report,
    build_completion_report,
    build_faculty_report,
    build_pending_students_report,
)


router = APIRouter(prefix="/reports", tags=["Reports"])


def _response(content: bytes, media_type: str, filename: str) -> Response:
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.get("/faculty/me")
def faculty_report(
    format: str = Query(default="pdf", pattern="^(csv|pdf)$"),
    academic_year: str | None = None,
    semester_number: int | None = Query(default=None, ge=1, le=8),
    subject_code: str | None = None,
    section: str | None = Query(default=None, pattern="^(A|B)$"),
    current_user: Principal = Depends(faculty_required),
    conn: Connection = Depends(get_db),
):
    with conn.cursor() as cur:
        cur.execute("SELECT faculty_id, name, email FROM faculty WHERE faculty_id = %s", (current_user.id,))
        faculty = cur.fetchone() or {"faculty_id": int(current_user.id), "name": current_user.name}
    content, media_type, filename = build_faculty_report(
        conn,
        int(current_user.id),
        academic_year=academic_year,
        semester_number=semester_number,
        subject_code=subject_code,
        fmt=format,
        section=normalize_section(section),
    )
    # The report builder re-queries the profile for the heading; ensure a name is present.
    _ = faculty
    return _response(content, media_type, filename)


@router.get("/faculty/me/completion")
def faculty_completion_report(
    format: str = Query(default="pdf", pattern="^(csv|pdf)$"),
    subject_code: str = Query(min_length=2, max_length=20),
    academic_year: str = Query(pattern=r"^[0-9]{4}-[0-9]{2}$"),
    semester_number: int = Query(ge=1, le=8),
    section: str | None = Query(default=None, pattern="^(A|B)$"),
    current_user: Principal = Depends(faculty_required),
    conn: Connection = Depends(get_db),
):
    """Download the pending-student PDF or CSV for one owned subject and period."""
    try:
        content, media_type, filename = build_completion_report(
            conn,
            int(current_user.id),
            subject_code=subject_code.strip().upper(),
            academic_year=academic_year,
            semester_number=semester_number,
            fmt=format,
            section=normalize_section(section),
        )
    except CompletionScopeNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RosterUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _response(content, media_type, filename)


@router.get("/faculty/me/pending-students")
def faculty_pending_students_report(
    subject_code: str = Query(min_length=2, max_length=20),
    academic_year: str = Query(pattern=r"^[0-9]{4}-[0-9]{2}$"),
    semester_number: int = Query(ge=1, le=8),
    section: str | None = Query(default=None, pattern="^(A|B)$"),
    current_user: Principal = Depends(faculty_required),
    conn: Connection = Depends(get_db),
):
    """Download the two-column pending-student PDF for one owned subject."""
    try:
        content, media_type, filename = build_pending_students_report(
            conn,
            int(current_user.id),
            subject_code=subject_code.strip().upper(),
            academic_year=academic_year,
            semester_number=semester_number,
            section=normalize_section(section),
        )
    except CompletionScopeNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RosterUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PendingListEmpty as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _response(content, media_type, filename)


@router.get("/admin")
def admin_report(
    format: str = Query(default="pdf", pattern="^(csv|pdf)$"),
    academic_year: str | None = None,
    semester_number: int | None = Query(default=None, ge=1, le=8),
    subject_code: str | None = None,
    faculty_id: int | None = None,
    former_faculty_id: int | None = None,
    section: str | None = Query(default=None, pattern="^(A|B)$"),
    _: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    if faculty_id is not None and former_faculty_id is not None:
        raise HTTPException(
            status_code=400,
            detail="Choose either faculty_id or former_faculty_id, not both.",
        )
    content, media_type, filename = build_admin_report(
        conn,
        academic_year=academic_year,
        semester_number=semester_number,
        subject_code=subject_code,
        faculty_id=faculty_id,
        former_faculty_id=former_faculty_id,
        fmt=format,
        section=normalize_section(section),
    )
    return _response(content, media_type, filename)


# ---------------------------------------------------------------------------
# End-of-semester faculty performance reports
# ---------------------------------------------------------------------------


def _raise_report_error(exc: Exception) -> None:
    if isinstance(exc, ScopeNotFound):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if isinstance(exc, (FacultyNotFound, ReportNotFound)):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if isinstance(exc, ReportAlreadySent):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    raise exc


@router.get("/admin/faculty-performance")
def admin_faculty_performance_status(
    academic_year: str = Query(pattern=r"^[0-9]{4}-[0-9]{2}$"),
    semester_number: int = Query(ge=1, le=8),
    section: str | None = Query(default=None, pattern="^(A|B)$"),
    _: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    """List faculty in scope with pending/generated/sent report status."""
    try:
        return list_report_status(
            conn,
            academic_year=academic_year,
            semester_number=semester_number,
            section=normalize_section(section),
        )
    except Exception as exc:  # noqa: BLE001 - mapped to stable HTTP errors
        _raise_report_error(exc)
        raise


@router.post("/admin/faculty-performance/generate")
def admin_generate_faculty_report(
    payload: FacultyReportGenerate,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    """Generate (or refresh) one faculty member's semester report."""
    try:
        return generate_report(
            conn,
            current_user,
            faculty_id=payload.faculty_id,
            former_faculty_id=payload.former_faculty_id,
            academic_year=payload.academic_year,
            semester_number=payload.semester_number,
            section=normalize_section(payload.section),
            request=request,
        )
    except Exception as exc:  # noqa: BLE001
        _raise_report_error(exc)
        raise


@router.get("/admin/faculty-performance/{report_id}")
def admin_faculty_report_detail(
    report_id: int,
    _: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    try:
        return get_report_for_admin(conn, report_id)
    except Exception as exc:  # noqa: BLE001
        _raise_report_error(exc)
        raise


@router.get("/admin/faculty-performance/{report_id}/pdf")
def admin_faculty_report_pdf(
    report_id: int,
    _: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    try:
        report = get_report_for_admin(conn, report_id)
    except Exception as exc:  # noqa: BLE001
        _raise_report_error(exc)
        raise
    snapshot = report["snapshot"]
    return _response(render_pdf(snapshot), "application/pdf", report_filename(snapshot))


@router.post("/admin/faculty-performance/{report_id}/send")
def admin_send_faculty_report(
    report_id: int,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    """Publish the report to its faculty member's dashboard."""
    try:
        report, already_sent = send_report(
            conn, current_user, report_id, request=request
        )
    except Exception as exc:  # noqa: BLE001
        _raise_report_error(exc)
        raise
    return {
        "report": report,
        "already_sent": already_sent,
        "message": (
            "This report was already sent."
            if already_sent
            else "Report sent to the faculty member."
        ),
    }


@router.get("/faculty/me/performance-reports")
def my_performance_reports(
    current_user: Principal = Depends(faculty_required),
    conn: Connection = Depends(get_db),
):
    """Only reports an administrator has explicitly sent are visible here."""
    return {"items": list_sent_for_faculty(conn, int(current_user.id))}


@router.get("/faculty/me/performance-reports/{report_id}")
def my_performance_report_detail(
    report_id: int,
    current_user: Principal = Depends(faculty_required),
    conn: Connection = Depends(get_db),
):
    try:
        return get_report_for_faculty(conn, report_id, int(current_user.id))
    except Exception as exc:  # noqa: BLE001
        _raise_report_error(exc)
        raise


@router.get("/faculty/me/performance-reports/{report_id}/pdf")
def my_performance_report_pdf(
    report_id: int,
    current_user: Principal = Depends(faculty_required),
    conn: Connection = Depends(get_db),
):
    try:
        report = get_report_for_faculty(conn, report_id, int(current_user.id))
    except Exception as exc:  # noqa: BLE001
        _raise_report_error(exc)
        raise
    snapshot = report["snapshot"]
    return _response(render_pdf(snapshot), "application/pdf", report_filename(snapshot))
