"""Administrator data lifecycle endpoints (graduation, departure, de-identification).

All routes are administrator-only and live under ``/api/admin/lifecycle`` so the
existing admin router and its authorization surface stay unchanged.
"""

from __future__ import annotations

import json
from datetime import datetime
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request, Response
from psycopg import Connection

from app.core.deps import Principal, admin_required
from app.db import get_db
from app.schemas.lifecycle import DeidentifyRequest, LegacyCleanupRequest, LifecycleReason
from app.services import lifecycle_service as service

router = APIRouter(prefix="/admin/lifecycle", tags=["Admin Data Lifecycle"])


def _download(payload: dict, filename: str) -> Response:
    body = json.dumps(payload, default=str).encode("utf-8")
    return Response(
        content=body,
        media_type="application/json",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------


@router.get("/history")
def lifecycle_history(
    limit: int = Query(default=50, ge=1, le=200),
    _: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    return service.cleanup_history(conn, limit=limit)


# ---------------------------------------------------------------------------
# Legacy Phase 1 cleanup workflow
# ---------------------------------------------------------------------------


@router.get("/legacy/preview")
def legacy_cleanup_preview(
    _: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    """Read-only preview of legacy Phase 1 rows, remaining PII and dependencies."""
    return service.legacy_cleanup_preview(conn)


@router.delete("/legacy/students/{student_id}")
def cleanup_legacy_student(
    student_id: str,
    payload: LegacyCleanupRequest,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    return service.cleanup_legacy_student(
        conn,
        current_user,
        student_id,
        export_id=payload.export_id,
        confirmation=payload.confirmation,
        reason=payload.reason,
        request=request,
    )


@router.delete("/legacy/faculty/{faculty_id}")
def cleanup_legacy_faculty(
    faculty_id: int,
    payload: LegacyCleanupRequest,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    return service.cleanup_legacy_faculty(
        conn,
        current_user,
        faculty_id,
        export_id=payload.export_id,
        confirmation=payload.confirmation,
        reason=payload.reason,
        request=request,
    )


# ---------------------------------------------------------------------------
# Students
# ---------------------------------------------------------------------------


@router.get("/students/candidates")
def list_student_candidates(
    search: str | None = None,
    scope: str = Query(default="all", pattern="^(all|graduated|deidentified)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    _: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    return service.list_students(
        conn, search=search, scope=scope, page=page, page_size=page_size
    )


@router.post("/students/{student_id}/graduation")
def confirm_student_graduation(
    student_id: str,
    payload: LifecycleReason,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    return service.confirm_student_graduation(
        conn, current_user, student_id, reason=payload.reason, request=request
    )


@router.delete("/students/{student_id}/graduation")
def revoke_student_graduation(
    student_id: str,
    payload: LifecycleReason,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    return service.revoke_student_graduation(
        conn, current_user, student_id, reason=payload.reason, request=request
    )


@router.get("/students/{student_id}/impact")
def student_impact(
    student_id: str,
    _: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    return service.student_impact(conn, student_id)


@router.get("/students/{student_id}/export")
def export_student(
    student_id: str,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    payload = service.export_student(conn, current_user, student_id, request=request)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    filename = f"lifecycle-student-{student_id}-{stamp}.json"
    return _download(payload, filename)


@router.delete("/students/{student_id}")
def deidentify_student(
    student_id: str,
    payload: DeidentifyRequest,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    return service.deidentify_student(
        conn,
        current_user,
        student_id,
        export_id=payload.export_id,
        confirmation=payload.confirmation,
        reason=payload.reason,
        request=request,
    )


# ---------------------------------------------------------------------------
# Faculty
# ---------------------------------------------------------------------------


@router.get("/faculty/candidates")
def list_faculty_candidates(
    search: str | None = None,
    scope: str = Query(default="all", pattern="^(all|departed|deidentified)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    _: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    return service.list_faculty(
        conn, search=search, scope=scope, page=page, page_size=page_size
    )


@router.post("/faculty/{faculty_id}/departure")
def confirm_faculty_departure(
    faculty_id: int,
    payload: LifecycleReason,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    return service.confirm_faculty_departure(
        conn, current_user, faculty_id, reason=payload.reason, request=request
    )


@router.delete("/faculty/{faculty_id}/departure")
def revoke_faculty_departure(
    faculty_id: int,
    payload: LifecycleReason,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    return service.revoke_faculty_departure(
        conn, current_user, faculty_id, reason=payload.reason, request=request
    )


@router.get("/faculty/{faculty_id}/impact")
def faculty_impact(
    faculty_id: int,
    _: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    return service.faculty_impact(conn, faculty_id)


@router.get("/faculty/{faculty_id}/export")
def export_faculty(
    faculty_id: int,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    payload = service.export_faculty(conn, current_user, faculty_id, request=request)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    filename = f"lifecycle-faculty-{faculty_id}-{stamp}.json"
    return _download(payload, filename)


@router.delete("/faculty/{faculty_id}")
def deidentify_faculty(
    faculty_id: int,
    payload: DeidentifyRequest,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    return service.deidentify_faculty(
        conn,
        current_user,
        faculty_id,
        export_id=payload.export_id,
        confirmation=payload.confirmation,
        reason=payload.reason,
        request=request,
    )
