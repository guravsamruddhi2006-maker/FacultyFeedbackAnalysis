from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from psycopg import Connection
from psycopg.errors import UniqueViolation

from app.analytics.service import admin_dashboard, admin_faculty_comparison, faculty_analytics_for_admin
from app.core.deps import Principal, admin_required
from app.core.security import hash_password, normalize_email, normalize_usn
from app.core.sections import normalize_section
from app.db import get_db
from app.schemas.admin import (
    AdminStatusUpdate,
    FacultyAdminCreate,
    FacultyStatusUpdate,
    StudentAdminCreate,
    StudentAdminUpdate,
    StudentPermanentDeleteRequest,
    StudentStatusUpdate,
    SubjectRequestReview,
)
from app.schemas.common import MessageResponse
from app.schemas.completion import EnrollmentBulkCreate, EnrollmentCreate
from app.schemas.faculty import (
    FacultySelectionAdminCreate,
    FacultySelectionAdminUpdate,
    FacultySelectionSectionUpdate,
)
from app.services import lifecycle_service
from app.services.audit import write_audit
from app.services.audit_cleanup import next_month_start, previous_month_bounds, resolve_timezone


router = APIRouter(prefix="/admin", tags=["Admin"])


def _validate_enrollment_scope(cur, subject_code: str, academic_year: str, semester_number: int) -> dict:
    """Validate the catalog scope before touching the roster.

    A roster row must always describe a real subject in its own semester and a
    real academic year. This keeps completion tracking aligned with the catalog
    and prevents typos from creating orphan scopes.
    """
    cur.execute(
        "SELECT subject_code, subject_name, semester_number FROM subjects WHERE subject_code = %s",
        (subject_code,),
    )
    subject = cur.fetchone()
    if subject is None:
        raise HTTPException(status_code=404, detail="Subject not found in the catalog.")
    if subject["semester_number"] != semester_number:
        raise HTTPException(
            status_code=400,
            detail=(
                f"{subject_code} belongs to semester {subject['semester_number']}; "
                f"use semester {subject['semester_number']} for its roster."
            ),
        )
    cur.execute("SELECT 1 FROM academic_years WHERE academic_year = %s", (academic_year,))
    if cur.fetchone() is None:
        raise HTTPException(status_code=400, detail="Academic year is not available.")
    return subject


@router.get("/dashboard")
def get_admin_dashboard(
    academic_year: str | None = None,
    semester_number: int | None = Query(default=None, ge=1, le=8),
    subject_code: str | None = None,
    faculty_id: int | None = None,
    section: str | None = Query(default=None, pattern="^(A|B)$"),
    _: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    return admin_dashboard(
        conn,
        academic_year=academic_year,
        semester_number=semester_number,
        subject_code=subject_code,
        faculty_id=faculty_id,
        section=normalize_section(section),
    )


@router.get("/faculty")
def list_faculty(
    status_filter: str | None = Query(default=None, alias="status"),
    search: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    _: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    clauses = ["TRUE"]
    params: list = []
    if status_filter:
        clauses.append("f.status = %s")
        params.append(status_filter)
    if search:
        clauses.append("(f.name ILIKE %s OR f.email ILIKE %s)")
        params.extend([f"%{search.strip()}%"] * 2)
    where = " AND ".join(clauses)
    with conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*)::int AS total FROM faculty f WHERE {where}", params)
        total = cur.fetchone()["total"]
        cur.execute(
            f"""
            SELECT f.faculty_id, f.name, f.email, f.department_id, d.name AS department_name,
                   f.status, f.created_at,
                   COUNT(DISTINCT co.offering_id)::int AS offering_count,
                   COUNT(DISTINCT fb.feedback_id)::int AS response_count
            FROM faculty f
            JOIN departments d ON d.id = f.department_id
            LEFT JOIN course_offerings co ON co.faculty_id = f.faculty_id
            LEFT JOIN feedback fb ON fb.offering_id = co.offering_id
            WHERE {where}
            GROUP BY f.faculty_id, f.name, f.email, f.department_id, d.name, f.status, f.created_at
            ORDER BY CASE f.status WHEN 'pending' THEN 0 ELSE 1 END, f.name
            LIMIT %s OFFSET %s
            """,
            params + [page_size, (page - 1) * page_size],
        )
        items = list(cur.fetchall())
    for item in items:
        item["created_at"] = item["created_at"].isoformat()
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.post("/faculty", status_code=status.HTTP_201_CREATED)
def create_faculty_as_admin(
    payload: FacultyAdminCreate,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    try:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM departments WHERE id = %s", (payload.department_id,))
                if cur.fetchone() is None:
                    raise HTTPException(status_code=404, detail="Department not found.")
                cur.execute(
                    """
                    INSERT INTO faculty (name, email, password_hash, department_id, status)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING faculty_id, name, email, department_id, status
                    """,
                    (
                        payload.name.strip(),
                        normalize_email(payload.email),
                        hash_password(payload.password),
                        payload.department_id,
                        payload.status,
                    ),
                )
                row = cur.fetchone()
            write_audit(conn, current_user, "faculty.create", entity_type="faculty", entity_id=row["faculty_id"], details={"email": row["email"]}, request=request)
            return row
    except UniqueViolation as exc:
        raise HTTPException(status_code=409, detail="A faculty account with this email already exists.") from exc


@router.patch("/faculty/{faculty_id}/status")
def update_faculty_status(
    faculty_id: int,
    payload: FacultyStatusUpdate,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                "SELECT deidentified_at FROM faculty WHERE faculty_id = %s FOR UPDATE",
                (faculty_id,),
            )
            existing = cur.fetchone()
            if existing is None:
                raise HTTPException(status_code=404, detail="Faculty account not found.")
            if existing["deidentified_at"] is not None:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "This faculty account has been de-identified. Its status cannot be "
                        "changed and the identity cannot be restored."
                    ),
                )
            cur.execute(
                "UPDATE faculty SET status = %s WHERE faculty_id = %s RETURNING faculty_id, name, email, status",
                (payload.status, faculty_id),
            )
            row = cur.fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Faculty account not found.")
        write_audit(conn, current_user, "faculty.status_update", entity_type="faculty", entity_id=faculty_id, details={"status": payload.status}, request=request)
    return {**row, "message": f"Faculty account {payload.status}."}


@router.get("/students")
def list_students(
    search: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    _: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    clauses = ["TRUE"]
    params: list = []
    if search:
        clauses.append("(s.student_id ILIKE %s OR s.name ILIKE %s)")
        params.extend([f"%{search.strip()}%"] * 2)
    where = " AND ".join(clauses)
    with conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*)::int AS total FROM students s WHERE {where}", params)
        total = cur.fetchone()["total"]
        cur.execute(
            f"""
            SELECT s.student_id, s.name, s.section, s.department_id,
                   d.name AS department_name,
                   s.created_at, s.is_active, s.recovery_email,
                   COUNT(fb.feedback_id)::int AS feedback_count
            FROM students s
            JOIN departments d ON d.id = s.department_id
            LEFT JOIN feedback fb ON fb.student_id = s.student_id
            WHERE {where}
            GROUP BY s.student_id, s.name, s.section, s.department_id, d.name, s.created_at,
                     s.is_active, s.recovery_email
            ORDER BY s.student_id
            LIMIT %s OFFSET %s
            """,
            params + [page_size, (page - 1) * page_size],
        )
        items = list(cur.fetchall())
    for item in items:
        item["created_at"] = item["created_at"].isoformat()
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.post("/students", status_code=status.HTTP_201_CREATED)
def create_student_as_admin(
    payload: StudentAdminCreate,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    try:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM departments WHERE id = %s", (payload.department_id,))
                if cur.fetchone() is None:
                    raise HTTPException(status_code=404, detail="Department not found.")
                if payload.recovery_email:
                    cur.execute(
                        "SELECT 1 FROM students WHERE recovery_email = %s",
                        (payload.recovery_email,),
                    )
                    if cur.fetchone() is not None:
                        raise HTTPException(
                            status_code=409,
                            detail="That recovery email is already linked to another student account.",
                        )
                cur.execute(
                    """
                    INSERT INTO students
                        (student_id, name, department_id, password_hash, recovery_email, section)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING student_id, name, department_id, recovery_email, section
                    """,
                    (
                        normalize_usn(payload.student_id),
                        payload.name.strip(),
                        payload.department_id,
                        hash_password(payload.password),
                        payload.recovery_email,
                        normalize_section(payload.section),
                    ),
                )
                row = cur.fetchone()
            write_audit(conn, current_user, "student.create", entity_type="student", entity_id=row["student_id"], request=request)
            return row
    except UniqueViolation as exc:
        raise HTTPException(status_code=409, detail="A student with this USN already exists.") from exc


@router.patch("/students/{student_id}")
def update_student_as_admin(
    student_id: str,
    payload: StudentAdminUpdate,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    normalized_id = normalize_usn(student_id)
    try:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM departments WHERE id = %s", (payload.department_id,))
                if cur.fetchone() is None:
                    raise HTTPException(status_code=404, detail="Department not found.")
                cur.execute(
                    "SELECT deidentified_at FROM students WHERE student_id = %s FOR UPDATE",
                    (normalized_id,),
                )
                existing = cur.fetchone()
                if existing is None:
                    raise HTTPException(status_code=404, detail="Student not found.")
                if existing["deidentified_at"] is not None:
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            "This student account has been de-identified. Its details cannot be "
                            "edited and the identity cannot be restored."
                        ),
                    )
                cur.execute(
                    """
                    UPDATE students
                    SET name = %s, department_id = %s, recovery_email = %s,
                        section = COALESCE(%s::varchar, section)
                    WHERE student_id = %s
                    RETURNING student_id, name, department_id, recovery_email, section
                    """,
                    (
                        payload.name.strip(),
                        payload.department_id,
                        payload.recovery_email,
                        normalize_section(payload.section),
                        normalized_id,
                    ),
                )
                row = cur.fetchone()
                if row is None:
                    raise HTTPException(status_code=404, detail="Student not found.")
            write_audit(
                conn,
                current_user,
                "student.update",
                entity_type="student",
                entity_id=normalized_id,
                details={
                    "fields": ["name", "department_id", "recovery_email", "section"],
                    "section": row["section"],
                    "section_supplied": payload.section is not None,
                },
                request=request,
            )
    except UniqueViolation as exc:
        raise HTTPException(
            status_code=409,
            detail="That recovery email is already linked to another student account.",
        ) from exc
    return row


@router.patch("/students/{student_id}/status")
def update_student_status(
    student_id: str,
    payload: StudentStatusUpdate,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    """Archive or restore a student account without deleting history.

    Archiving only flips ``is_active``: feedback, audit logs and foreign-key
    relationships are preserved, and every protected request re-checks the flag,
    so existing tokens stop working immediately.
    """
    normalized_id = normalize_usn(student_id)
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                "SELECT deidentified_at FROM students WHERE student_id = %s FOR UPDATE",
                (normalized_id,),
            )
            existing = cur.fetchone()
            if existing is None:
                raise HTTPException(status_code=404, detail="Student not found.")
            if existing["deidentified_at"] is not None:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "This student account has been de-identified. It cannot be restored "
                        "or reactivated."
                    ),
                )
            cur.execute(
                """
                UPDATE students
                SET is_active = %s
                WHERE student_id = %s
                RETURNING student_id, name, is_active
                """,
                (payload.is_active, normalized_id),
            )
            row = cur.fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Student not found.")
        write_audit(
            conn,
            current_user,
            "student.status_update",
            entity_type="student",
            entity_id=normalized_id,
            details={"is_active": payload.is_active},
            request=request,
        )
    return {
        **row,
        "message": (
            "Student account restored."
            if payload.is_active
            else "Student account archived. Existing sessions were invalidated."
        ),
    }


@router.get("/students/{student_id}/deletion-impact")
def get_student_deletion_impact(
    student_id: str,
    _: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    """Preview manual permanent deletion from Student Management.

    Administrator-only. Reports dependent records, safety blockers and the
    historical-feedback preservation notice before the admin exports data and
    types the exact USN to confirm deletion.
    """
    return lifecycle_service.manual_student_impact(conn, student_id)


@router.delete("/students/{student_id}")
def delete_student_permanently(
    student_id: str,
    payload: StudentPermanentDeleteRequest,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    """Permanently delete a student account from Student Management.

    Administrator-only. Delegates to the shared lifecycle permanent-deletion
    core, which requires a recent same-administrator export, exact typed USN
    confirmation, a reason, transactional row locking, preservation of
    historical feedback and audit creation.
    """
    return lifecycle_service.delete_student_manually(
        conn,
        current_user,
        student_id,
        export_id=payload.export_id,
        confirmation=payload.confirmation,
        reason=payload.reason,
        request=request,
    )


@router.get("/students/{student_id}")
def get_student_detail(
    student_id: str,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT s.student_id, s.name, s.section, s.department_id,
                   d.name AS department_name, s.created_at, s.is_active, s.recovery_email
            FROM students s JOIN departments d ON d.id = s.department_id
            WHERE s.student_id = %s
            """,
            (normalize_usn(student_id),),
        )
        student = cur.fetchone()
        if student is None:
            raise HTTPException(status_code=404, detail="Student not found.")
        cur.execute(
            """
            SELECT fb.feedback_id, fb.submitted_at, co.academic_year, co.semester_number,
                   co.section, co.subject_code, s.subject_name,
                   COALESCE(f.name, ff.label, 'Former faculty member') AS faculty_name
            FROM feedback fb
            JOIN course_offerings co ON co.offering_id = fb.offering_id
            JOIN subjects s ON s.subject_code = co.subject_code
            LEFT JOIN faculty f ON f.faculty_id = co.faculty_id
            LEFT JOIN former_faculty ff ON ff.former_faculty_id = co.former_faculty_id
            WHERE fb.student_id = %s
            ORDER BY fb.submitted_at DESC
            """,
            (student["student_id"],),
        )
        submissions = list(cur.fetchall())
    for item in submissions:
        item["submitted_at"] = item["submitted_at"].isoformat()
    student["created_at"] = student["created_at"].isoformat()
    with conn.transaction():
        write_audit(
            conn,
            current_user,
            "student.identity_access",
            entity_type="student",
            entity_id=student["student_id"],
            details={"reason": "Admin viewed student-linked submission status"},
            request=request,
        )
    return {**student, "submissions": submissions, "audit_notice": "This access was recorded in the audit log."}


@router.get("/enrollments")
def list_enrollments(
    subject_code: str = Query(min_length=2, max_length=20),
    academic_year: str = Query(pattern=r"^[0-9]{4}-[0-9]{2}$"),
    semester_number: int = Query(ge=1, le=8),
    section: str | None = Query(default=None, pattern="^(A|B)$"),
    _: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    """List the verified roster for one subject, year, semester and section."""
    code = subject_code.strip().upper()
    clean_section = normalize_section(section)
    with conn.cursor() as cur:
        subject = _validate_enrollment_scope(cur, code, academic_year, semester_number)
        cur.execute(
            """
            SELECT se.enrollment_id, se.student_id, st.name, se.section,
                   st.section AS student_section, st.department_id,
                   d.name AS department_name, st.is_active, se.created_at
            FROM student_enrollments se
            JOIN students st ON st.student_id = se.student_id
            JOIN departments d ON d.id = st.department_id
            WHERE se.subject_code = %s
              AND se.academic_year = %s
              AND se.semester_number = %s
              AND (%s::varchar IS NULL OR se.section = %s)
            ORDER BY se.section NULLS FIRST, se.student_id
            """,
            (code, academic_year, semester_number, clean_section, clean_section),
        )
        items = list(cur.fetchall())
    for item in items:
        item["created_at"] = item["created_at"].isoformat() if item["created_at"] else None
    return {
        "scope": {
            "subject_code": subject["subject_code"],
            "subject_name": subject["subject_name"],
            "academic_year": academic_year,
            "semester_number": semester_number,
            "section": clean_section,
        },
        "items": items,
        "total": len(items),
        "methodology": (
            "Only these students count as eligible for completion tracking. "
            "Registered students are never assumed to be enrolled."
        ),
    }


@router.post("/enrollments", status_code=status.HTTP_201_CREATED)
def add_enrollment(
    payload: EnrollmentCreate,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    """Add one verified student to a class roster (idempotent)."""
    created = False
    section = normalize_section(payload.section)
    with conn.transaction():
        with conn.cursor() as cur:
            _validate_enrollment_scope(
                cur, payload.subject_code, payload.academic_year, payload.semester_number
            )
            cur.execute(
                "SELECT student_id, name, is_active, section FROM students WHERE student_id = %s",
                (payload.student_id,),
            )
            student = cur.fetchone()
            if student is None:
                raise HTTPException(status_code=404, detail="Student not found.")
            if not student["is_active"]:
                raise HTTPException(
                    status_code=400,
                    detail="This student account is archived. Restore it before adding it to a roster.",
                )
            student_section = normalize_section(student["section"])
            if section and student_section and section != student_section:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"This student is assigned to section {student_section}. "
                        f"Enroll them in section {student_section} or update the student's section first."
                    ),
                )
            # When the administrator omits the section, use the student's own
            # verified section so new roster rows are always section-specific.
            effective_section = section or student_section
            cur.execute(
                """
                SELECT enrollment_id, created_at FROM student_enrollments
                WHERE student_id = %s AND subject_code = %s AND academic_year = %s
                  AND semester_number = %s AND section IS NOT DISTINCT FROM %s
                """,
                (
                    payload.student_id,
                    payload.subject_code,
                    payload.academic_year,
                    payload.semester_number,
                    effective_section,
                ),
            )
            row = cur.fetchone()
            created = row is None
            if created:
                cur.execute(
                    """
                    INSERT INTO student_enrollments
                        (student_id, subject_code, academic_year, semester_number, section)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING enrollment_id, created_at
                    """,
                    (
                        payload.student_id,
                        payload.subject_code,
                        payload.academic_year,
                        payload.semester_number,
                        effective_section,
                    ),
                )
                row = cur.fetchone()
        if created:
            write_audit(
                conn,
                current_user,
                "student_enrollment.add",
                entity_type="student_enrollment",
                entity_id=row["enrollment_id"],
                details={
                    "student_id": payload.student_id,
                    "subject_code": payload.subject_code,
                    "academic_year": payload.academic_year,
                    "semester_number": payload.semester_number,
                    "section": effective_section,
                },
                request=request,
            )
    return {
        "message": (
            "Student added to the verified roster."
            if created
            else "This student is already on the roster for this subject, year and semester."
        ),
        "created": created,
        "student_id": payload.student_id,
        "student_name": student["name"],
    }


@router.post("/enrollments/bulk", status_code=status.HTTP_201_CREATED)
def bulk_add_enrollments(
    payload: EnrollmentBulkCreate,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    """Add up to 500 verified students at once.

    Unknown and archived accounts are reported back instead of being silently
    enrolled. Duplicate USNs in the request are collapsed before insertion.
    """
    requested = list(dict.fromkeys(payload.student_ids))
    section = normalize_section(payload.section)
    added: list[str] = []
    with conn.transaction():
        with conn.cursor() as cur:
            _validate_enrollment_scope(
                cur, payload.subject_code, payload.academic_year, payload.semester_number
            )
            cur.execute(
                "SELECT student_id, is_active, section FROM students WHERE student_id = ANY(%s)",
                (requested,),
            )
            found = {
                row["student_id"]: (row["is_active"], normalize_section(row["section"]))
                for row in cur.fetchall()
            }
            unknown = [student_id for student_id in requested if student_id not in found]
            inactive = [
                student_id
                for student_id in requested
                if student_id in found and found[student_id][0] is False
            ]
            section_mismatch = [
                student_id
                for student_id in requested
                if found.get(student_id, (False, None))[0] is True
                and section
                and found[student_id][1]
                and found[student_id][1] != section
            ]
            skipped = set(unknown) | set(inactive) | set(section_mismatch)
            for student_id in requested:
                if student_id in skipped:
                    continue
                effective_section = section or found[student_id][1]
                cur.execute(
                    """
                    SELECT enrollment_id FROM student_enrollments
                    WHERE student_id = %s AND subject_code = %s AND academic_year = %s
                      AND semester_number = %s AND section IS NOT DISTINCT FROM %s
                    """,
                    (
                        student_id,
                        payload.subject_code,
                        payload.academic_year,
                        payload.semester_number,
                        effective_section,
                    ),
                )
                if cur.fetchone() is not None:
                    continue
                cur.execute(
                    """
                    INSERT INTO student_enrollments
                        (student_id, subject_code, academic_year, semester_number, section)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING student_id
                    """,
                    (
                        student_id,
                        payload.subject_code,
                        payload.academic_year,
                        payload.semester_number,
                        effective_section,
                    ),
                )
                row = cur.fetchone()
                if row is not None:
                    added.append(row["student_id"])
        skipped_existing = len(requested) - len(added) - len(unknown) - len(inactive) - len(section_mismatch)
        if added:
            write_audit(
                conn,
                current_user,
                "student_enrollment.bulk_add",
                entity_type="student_enrollment",
                entity_id=f"{payload.subject_code}:{payload.academic_year}:{payload.semester_number}:{section or 'all'}",
                details={
                    "added": len(added),
                    "skipped_existing": skipped_existing,
                    "unknown": len(unknown),
                    "inactive": len(inactive),
                    "section_mismatch": len(section_mismatch),
                    "section": section,
                },
                request=request,
            )
    return {
        "message": f"{len(added)} student(s) added to the verified roster.",
        "added": added,
        "added_count": len(added),
        "skipped_existing": skipped_existing,
        "unknown": unknown,
        "inactive": inactive,
        "section_mismatch": section_mismatch,
    }


@router.delete("/enrollments/{enrollment_id}", response_model=MessageResponse)
def remove_enrollment(
    enrollment_id: int,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    """Remove one student from a roster without touching any feedback."""
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM student_enrollments
                WHERE enrollment_id = %s
                RETURNING enrollment_id, student_id, subject_code, academic_year,
                          semester_number, section
                """,
                (enrollment_id,),
            )
            row = cur.fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Roster entry not found.")
        write_audit(
            conn,
            current_user,
            "student_enrollment.remove",
            entity_type="student_enrollment",
            entity_id=enrollment_id,
            details={
                "student_id": row["student_id"],
                "subject_code": row["subject_code"],
                "academic_year": row["academic_year"],
                "semester_number": row["semester_number"],
                "section": row.get("section"),
            },
            request=request,
        )
    return MessageResponse(message="Student removed from the verified roster. Feedback was not changed.")


# ---------------------------------------------------------------------------
# Faculty / subject / section assignments
# ---------------------------------------------------------------------------

ASSIGNMENT_SQL = """
    SELECT fss.selection_id, fss.faculty_id, f.name AS faculty_name,
           f.email AS faculty_email, fss.subject_code, s.subject_name,
           fss.academic_year, fss.semester_number, fss.section, fss.is_active,
           fss.origin, fss.created_at, fss.updated_at, co.offering_id,
           COALESCE((
               SELECT COUNT(*) FROM feedback fb WHERE fb.offering_id = co.offering_id
           ), 0)::int AS response_count
    FROM faculty_subject_selections fss
    JOIN subjects s ON s.subject_code = fss.subject_code
    JOIN faculty f ON f.faculty_id = fss.faculty_id
    LEFT JOIN course_offerings co
      ON co.faculty_id = fss.faculty_id
     AND co.subject_code = fss.subject_code
     AND co.academic_year = fss.academic_year
     AND co.semester_number = fss.semester_number
     AND co.section IS NOT DISTINCT FROM fss.section
"""


def _validate_assignment_target(
    cur,
    faculty_id: int,
    subject_code: str,
    academic_year: str,
    semester_number: int,
) -> dict:
    cur.execute(
        "SELECT faculty_id, name, status FROM faculty WHERE faculty_id = %s",
        (faculty_id,),
    )
    faculty = cur.fetchone()
    if faculty is None:
        raise HTTPException(status_code=404, detail="Faculty member not found.")
    if faculty["status"] != "approved":
        raise HTTPException(
            status_code=400,
            detail="Only approved faculty members can be assigned to subjects.",
        )
    cur.execute(
        "SELECT subject_code, subject_name, semester_number FROM subjects WHERE subject_code = %s",
        (subject_code,),
    )
    subject = cur.fetchone()
    if subject is None:
        raise HTTPException(status_code=404, detail="Subject not found in the catalog.")
    if subject["semester_number"] != semester_number:
        raise HTTPException(
            status_code=400,
            detail=(
                f"{subject_code} belongs to semester {subject['semester_number']}; "
                f"select semester {subject['semester_number']} instead."
            ),
        )
    cur.execute("SELECT 1 FROM academic_years WHERE academic_year = %s", (academic_year,))
    if cur.fetchone() is None:
        raise HTTPException(status_code=400, detail="Academic year is not available.")
    return subject


def _ensure_offering(
    cur,
    faculty_id: int,
    subject_code: str,
    academic_year: str,
    semester_number: int,
    section: str | None,
) -> int:
    cur.execute(
        """
        SELECT offering_id FROM course_offerings
        WHERE academic_year = %s AND semester_number = %s AND subject_code = %s
          AND faculty_id = %s AND section IS NOT DISTINCT FROM %s
        """,
        (academic_year, semester_number, subject_code, faculty_id, section),
    )
    row = cur.fetchone()
    if row is not None:
        return row["offering_id"]
    cur.execute(
        """
        INSERT INTO course_offerings
            (academic_year, semester_number, subject_code, faculty_id, section)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING offering_id
        """,
        (academic_year, semester_number, subject_code, faculty_id, section),
    )
    return cur.fetchone()["offering_id"]


def _find_offering(
    cur,
    faculty_id: int,
    subject_code: str,
    academic_year: str,
    semester_number: int,
    section: str | None,
) -> int | None:
    cur.execute(
        """
        SELECT offering_id FROM course_offerings
        WHERE academic_year = %s AND semester_number = %s AND subject_code = %s
          AND faculty_id = %s AND section IS NOT DISTINCT FROM %s
        """,
        (academic_year, semester_number, subject_code, faculty_id, section),
    )
    row = cur.fetchone()
    return row["offering_id"] if row else None


def _offering_has_feedback(cur, offering_id: int | None) -> bool:
    if offering_id is None:
        return False
    cur.execute(
        "SELECT COUNT(*)::int AS count FROM feedback WHERE offering_id = %s",
        (offering_id,),
    )
    return cur.fetchone()["count"] > 0


def _delete_offering_if_unused(cur, offering_id: int | None) -> bool:
    if offering_id is None or _offering_has_feedback(cur, offering_id):
        return False
    cur.execute("DELETE FROM course_offerings WHERE offering_id = %s", (offering_id,))
    return True


def _assignment_row(conn: Connection, selection_id: int) -> dict:
    with conn.cursor() as cur:
        cur.execute(f"{ASSIGNMENT_SQL} WHERE fss.selection_id = %s", (selection_id,))
        row = cur.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Faculty assignment not found.")
    return row


def _scope_key(
    faculty_id: int,
    subject_code: str,
    academic_year: str,
    semester_number: int,
    section: str | None,
) -> tuple:
    return (faculty_id, subject_code, academic_year, semester_number, section or "")


@router.get("/faculty-selections")
def list_faculty_selections(
    faculty_id: int | None = None,
    subject_code: str | None = None,
    academic_year: str | None = None,
    semester_number: int | None = Query(default=None, ge=1, le=8),
    section: str | None = Query(default=None, pattern="^(A|B)$"),
    include_inactive: bool = False,
    _: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    """List faculty/subject/section assignments for administrator review."""
    clauses = ["TRUE"]
    params: list = []
    if faculty_id:
        clauses.append("fss.faculty_id = %s")
        params.append(faculty_id)
    if subject_code:
        clauses.append("fss.subject_code = %s")
        params.append(subject_code.strip().upper())
    if academic_year:
        clauses.append("fss.academic_year = %s")
        params.append(academic_year)
    if semester_number:
        clauses.append("fss.semester_number = %s")
        params.append(semester_number)
    if section:
        clauses.append("fss.section = %s")
        params.append(normalize_section(section))
    if not include_inactive:
        clauses.append("fss.is_active = TRUE")
    with conn.cursor() as cur:
        cur.execute(
            f"""
            {ASSIGNMENT_SQL}
            WHERE {' AND '.join(clauses)}
            ORDER BY f.name, fss.academic_year DESC, fss.semester_number,
                     fss.section NULLS FIRST, fss.subject_code
            """,
            params,
        )
        return list(cur.fetchall())


@router.post("/faculty-selections", status_code=status.HTTP_201_CREATED)
def create_faculty_selection(
    payload: FacultySelectionAdminCreate,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    """Create one validated faculty/subject/section assignment (idempotent)."""
    section = normalize_section(payload.section)
    if section is None:
        raise HTTPException(
            status_code=400,
            detail="Select section A or B. A section belongs to every faculty subject assignment.",
        )
    created = False
    reactivated = False
    with conn.transaction():
        with conn.cursor() as cur:
            _validate_assignment_target(
                cur,
                payload.faculty_id,
                payload.subject_code,
                payload.academic_year,
                payload.semester_number,
            )
            cur.execute(
                """
                SELECT selection_id, is_active
                FROM faculty_subject_selections
                WHERE faculty_id = %s AND subject_code = %s AND academic_year = %s
                  AND semester_number = %s AND section IS NOT DISTINCT FROM %s
                FOR UPDATE
                """,
                (
                    payload.faculty_id,
                    payload.subject_code,
                    payload.academic_year,
                    payload.semester_number,
                    section,
                ),
            )
            existing = cur.fetchone()
            if existing is not None and existing["is_active"]:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "This faculty member already teaches this subject in this "
                        "academic year, semester and section."
                    ),
                )
            if existing is not None:
                selection_id = existing["selection_id"]
                cur.execute(
                    """
                    UPDATE faculty_subject_selections
                    SET is_active = TRUE, origin = 'admin', updated_at = CURRENT_TIMESTAMP
                    WHERE selection_id = %s
                    """,
                    (selection_id,),
                )
                reactivated = True
            else:
                cur.execute(
                    """
                    INSERT INTO faculty_subject_selections
                        (faculty_id, subject_code, academic_year, semester_number,
                         section, is_active, origin)
                    VALUES (%s, %s, %s, %s, %s, TRUE, 'admin')
                    RETURNING selection_id
                    """,
                    (
                        payload.faculty_id,
                        payload.subject_code,
                        payload.academic_year,
                        payload.semester_number,
                        section,
                    ),
                )
                selection_id = cur.fetchone()["selection_id"]
                created = True
            _ensure_offering(
                cur,
                payload.faculty_id,
                payload.subject_code,
                payload.academic_year,
                payload.semester_number,
                section,
            )
        write_audit(
            conn,
            current_user,
            "faculty_selection.admin_create" if created else "faculty_selection.admin_restore",
            entity_type="faculty_selection",
            entity_id=selection_id,
            details={
                "faculty_id": payload.faculty_id,
                "subject_code": payload.subject_code,
                "academic_year": payload.academic_year,
                "semester_number": payload.semester_number,
                "section": section,
            },
            request=request,
        )
    return {
        "message": (
            "Assignment created."
            if created
            else ("Assignment restored." if reactivated else "Assignment already exists.")
        ),
        "created": created,
        "reactivated": reactivated,
        "assignment": _assignment_row(conn, selection_id),
    }


@router.patch("/faculty-selections/{selection_id}")
def update_faculty_selection(
    selection_id: int,
    payload: FacultySelectionAdminUpdate,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    """Edit one assignment, refusing changes that would rewrite feedback history."""
    section = normalize_section(payload.section)
    if section is None:
        raise HTTPException(
            status_code=400,
            detail="Select section A or B. A section belongs to every faculty subject assignment.",
        )
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT selection_id, faculty_id, subject_code, academic_year,
                       semester_number, section, is_active
                FROM faculty_subject_selections
                WHERE selection_id = %s
                FOR UPDATE
                """,
                (selection_id,),
            )
            selection = cur.fetchone()
            if selection is None or not selection["is_active"]:
                raise HTTPException(status_code=404, detail="Faculty assignment not found.")
            _validate_assignment_target(
                cur,
                selection["faculty_id"],
                payload.subject_code,
                payload.academic_year,
                payload.semester_number,
            )
            key_changed = (
                selection["subject_code"],
                selection["academic_year"],
                selection["semester_number"],
                normalize_section(selection["section"]),
            ) != (
                payload.subject_code,
                payload.academic_year,
                payload.semester_number,
                section,
            )
            if key_changed:
                cur.execute(
                    """
                    SELECT selection_id FROM faculty_subject_selections
                    WHERE faculty_id = %s AND subject_code = %s AND academic_year = %s
                      AND semester_number = %s AND section IS NOT DISTINCT FROM %s
                      AND selection_id <> %s
                    FOR UPDATE
                    """,
                    (
                        selection["faculty_id"],
                        payload.subject_code,
                        payload.academic_year,
                        payload.semester_number,
                        section,
                        selection_id,
                    ),
                )
                if cur.fetchone() is not None:
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            "This faculty member already teaches this subject, "
                            "academic year, semester and section."
                        ),
                    )
                old_offering = _find_offering(
                    cur,
                    selection["faculty_id"],
                    selection["subject_code"],
                    selection["academic_year"],
                    selection["semester_number"],
                    normalize_section(selection["section"]),
                )
                if _offering_has_feedback(cur, old_offering):
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            "This assignment already has feedback. Remove it without "
                            "changing its subject, year, semester or section to preserve history."
                        ),
                    )
                _delete_offering_if_unused(cur, old_offering)

            cur.execute(
                """
                UPDATE faculty_subject_selections
                SET subject_code = %s, academic_year = %s, semester_number = %s,
                    section = %s, is_active = TRUE, origin = 'admin',
                    updated_at = CURRENT_TIMESTAMP
                WHERE selection_id = %s
                """,
                (
                    payload.subject_code,
                    payload.academic_year,
                    payload.semester_number,
                    section,
                    selection_id,
                ),
            )
            _ensure_offering(
                cur,
                selection["faculty_id"],
                payload.subject_code,
                payload.academic_year,
                payload.semester_number,
                section,
            )
        write_audit(
            conn,
            current_user,
            "faculty_selection.admin_update",
            entity_type="faculty_selection",
            entity_id=selection_id,
            details={
                "faculty_id": selection["faculty_id"],
                "subject_code": payload.subject_code,
                "academic_year": payload.academic_year,
                "semester_number": payload.semester_number,
                "section": section,
            },
            request=request,
        )
    return {
        "message": "Assignment updated.",
        "assignment": _assignment_row(conn, selection_id),
    }


@router.patch("/faculty-selections/{selection_id}/section")
def correct_faculty_selection_section(
    selection_id: int,
    payload: FacultySelectionSectionUpdate,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    """Correct the section on an existing assignment without losing feedback.

    The offering row is updated in place, so every existing feedback record
    keeps pointing at the same offering and remains anonymous.
    """
    section = normalize_section(payload.section)
    if section is None:
        raise HTTPException(
            status_code=400,
            detail="Select section A or B. A section cannot be cleared once set.",
        )
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT selection_id, faculty_id, subject_code, academic_year,
                       semester_number, section, is_active
                FROM faculty_subject_selections
                WHERE selection_id = %s
                FOR UPDATE
                """,
                (selection_id,),
            )
            selection = cur.fetchone()
            if selection is None or not selection["is_active"]:
                raise HTTPException(status_code=404, detail="Faculty assignment not found.")
            current_section = normalize_section(selection["section"])
            if current_section == section:
                return {
                    "message": f"Section is already {section}.",
                    "assignment": _assignment_row(conn, selection_id),
                }
            cur.execute(
                """
                SELECT selection_id FROM faculty_subject_selections
                WHERE faculty_id = %s AND subject_code = %s AND academic_year = %s
                  AND semester_number = %s AND section = %s
                  AND selection_id <> %s
                FOR UPDATE
                """,
                (
                    selection["faculty_id"],
                    selection["subject_code"],
                    selection["academic_year"],
                    selection["semester_number"],
                    section,
                    selection_id,
                ),
            )
            if cur.fetchone() is not None:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "This faculty member already has an assignment for this "
                        f"subject, year, semester and section {section}."
                    ),
                )
            offering_id = _find_offering(
                cur,
                selection["faculty_id"],
                selection["subject_code"],
                selection["academic_year"],
                selection["semester_number"],
                current_section,
            )
            if offering_id is not None:
                cur.execute(
                    "UPDATE course_offerings SET section = %s WHERE offering_id = %s",
                    (section, offering_id),
                )
            else:
                _ensure_offering(
                    cur,
                    selection["faculty_id"],
                    selection["subject_code"],
                    selection["academic_year"],
                    selection["semester_number"],
                    section,
                )
            cur.execute(
                """
                UPDATE faculty_subject_selections
                SET section = %s, origin = 'admin', updated_at = CURRENT_TIMESTAMP
                WHERE selection_id = %s
                """,
                (section, selection_id),
            )
        write_audit(
            conn,
            current_user,
            "faculty_selection.section_update",
            entity_type="faculty_selection",
            entity_id=selection_id,
            details={
                "faculty_id": selection["faculty_id"],
                "subject_code": selection["subject_code"],
                "academic_year": selection["academic_year"],
                "semester_number": selection["semester_number"],
                "from_section": current_section,
                "to_section": section,
            },
            request=request,
        )
    return {
        "message": f"Section corrected to {section}.",
        "assignment": _assignment_row(conn, selection_id),
    }


@router.delete("/faculty-selections/{selection_id}", response_model=MessageResponse)
def remove_faculty_selection(
    selection_id: int,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    """Deactivate an assignment while preserving any feedback it already has."""
    feedback_preserved = False
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT selection_id, faculty_id, subject_code, academic_year,
                       semester_number, section, is_active
                FROM faculty_subject_selections
                WHERE selection_id = %s
                FOR UPDATE
                """,
                (selection_id,),
            )
            selection = cur.fetchone()
            if selection is None or not selection["is_active"]:
                raise HTTPException(status_code=404, detail="Faculty assignment not found.")
            offering_id = _find_offering(
                cur,
                selection["faculty_id"],
                selection["subject_code"],
                selection["academic_year"],
                selection["semester_number"],
                normalize_section(selection["section"]),
            )
            deleted = _delete_offering_if_unused(cur, offering_id)
            feedback_preserved = offering_id is not None and not deleted
            cur.execute(
                """
                UPDATE faculty_subject_selections
                SET is_active = FALSE, updated_at = CURRENT_TIMESTAMP
                WHERE selection_id = %s
                """,
                (selection_id,),
            )
        write_audit(
            conn,
            current_user,
            "faculty_selection.admin_remove",
            entity_type="faculty_selection",
            entity_id=selection_id,
            details={
                "faculty_id": selection["faculty_id"],
                "subject_code": selection["subject_code"],
                "academic_year": selection["academic_year"],
                "semester_number": selection["semester_number"],
                "section": normalize_section(selection["section"]),
                "feedback_preserved": feedback_preserved,
            },
            request=request,
        )
    return MessageResponse(
        message=(
            "Assignment removed. Existing feedback was preserved."
            if feedback_preserved
            else "Assignment removed."
        )
    )


@router.get("/analytics/faculty/{faculty_id}")
def admin_view_faculty_analytics(
    faculty_id: int,
    academic_year: str | None = None,
    semester_number: int | None = Query(default=None, ge=1, le=8),
    subject_code: str | None = None,
    section: str | None = Query(default=None, pattern="^(A|B)$"),
    _: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    try:
        return faculty_analytics_for_admin(
            conn,
            faculty_id,
            academic_year=academic_year,
            semester_number=semester_number,
            subject_code=subject_code,
            section=normalize_section(section),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Faculty not found.") from exc


@router.get("/analytics/faculty-comparison")
def admin_compare_faculty(
    subject_code: str,
    academic_year: str | None = None,
    semester_number: int | None = Query(default=None, ge=1, le=8),
    section: str | None = Query(default=None, pattern="^(A|B)$"),
    _: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    return {
        "subject_code": subject_code,
        "section": normalize_section(section),
        "faculty": admin_faculty_comparison(
            conn,
            subject_code=subject_code,
            academic_year=academic_year,
            semester_number=semester_number,
            section=normalize_section(section),
        ),
        "note": "Distinct faculty members are shown side by side; they are never merged as the same person.",
    }


@router.get("/subject-requests")
def list_subject_requests(
    status_filter: str | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=100),
    _: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    clauses = ["TRUE"]
    params: list = []
    if status_filter:
        if status_filter not in {"pending", "approved", "rejected"}:
            raise HTTPException(status_code=422, detail="Unknown subject request status.")
        clauses.append("sr.status = %s")
        params.append(status_filter)
    where = " AND ".join(clauses)
    with conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*)::int AS total FROM subject_requests sr WHERE {where}", params)
        total = cur.fetchone()["total"]
        cur.execute(
            f"""
            SELECT sr.request_id, sr.faculty_id, f.name AS faculty_name, f.email AS faculty_email,
                   sr.subject_code, sr.subject_name, sr.semester_number, sr.status,
                   sr.admin_note, sr.reviewed_by, a.name AS reviewed_by_name,
                   sr.reviewed_at, sr.created_at,
                   EXISTS (SELECT 1 FROM subjects s WHERE s.subject_code = sr.subject_code) AS in_catalog
            FROM subject_requests sr
            JOIN faculty f ON f.faculty_id = sr.faculty_id
            LEFT JOIN admins a ON a.admin_id = sr.reviewed_by
            WHERE {where}
            ORDER BY CASE sr.status WHEN 'pending' THEN 0 ELSE 1 END,
                     sr.created_at DESC, sr.request_id DESC
            LIMIT %s OFFSET %s
            """,
            params + [page_size, (page - 1) * page_size],
        )
        items = list(cur.fetchall())
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.patch("/subject-requests/{request_id}")
def review_subject_request(
    request_id: int,
    payload: SubjectRequestReview,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    """Approve or reject a faculty subject request.

    Approval only adds the subject to the official catalog. It never assigns the
    subject to the requesting faculty member; they select it themselves.
    """
    try:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT request_id, faculty_id, subject_code, subject_name, semester_number, status
                    FROM subject_requests WHERE request_id = %s FOR UPDATE
                    """,
                    (request_id,),
                )
                subject_request = cur.fetchone()
                if subject_request is None:
                    raise HTTPException(status_code=404, detail="Subject request not found.")
                if subject_request["status"] != "pending":
                    raise HTTPException(
                        status_code=409,
                        detail="This subject request has already been reviewed.",
                    )

                if payload.status == "approved":
                    cur.execute(
                        "SELECT subject_name, semester_number FROM subjects WHERE subject_code = %s",
                        (subject_request["subject_code"],),
                    )
                    existing = cur.fetchone()
                    if existing is not None:
                        same_name = existing["subject_name"].strip().lower() == subject_request["subject_name"].strip().lower()
                        same_semester = existing["semester_number"] == subject_request["semester_number"]
                        if not (same_name and same_semester):
                            raise HTTPException(
                                status_code=409,
                                detail="A different catalog subject already uses this subject code.",
                            )
                    else:
                        cur.execute(
                            """
                            INSERT INTO subjects (subject_code, subject_name, semester_number)
                            VALUES (%s, %s, %s)
                            """,
                            (
                                subject_request["subject_code"],
                                subject_request["subject_name"],
                                subject_request["semester_number"],
                            ),
                        )

                cur.execute(
                    """
                    UPDATE subject_requests
                    SET status = %s, admin_note = %s, reviewed_by = %s,
                        reviewed_at = CURRENT_TIMESTAMP
                    WHERE request_id = %s
                    RETURNING request_id, faculty_id, subject_code, subject_name,
                              semester_number, status, admin_note, reviewed_by,
                              reviewed_at, created_at
                    """,
                    (payload.status, payload.admin_note, int(current_user.id), request_id),
                )
                row = cur.fetchone()
            write_audit(
                conn,
                current_user,
                "subject_request.review",
                entity_type="subject_request",
                entity_id=request_id,
                details={
                    "status": payload.status,
                    "subject_code": row["subject_code"],
                },
                request=request,
            )
    except UniqueViolation as exc:
        raise HTTPException(
            status_code=409,
            detail="The catalog changed while this request was being approved. Review it again.",
        ) from exc
    return {
        **row,
        "message": (
            "Subject approved and added to the official catalog. The faculty member can now select it."
            if payload.status == "approved"
            else "Subject request rejected."
        ),
    }


@router.get("/admins")
def list_admins(
    _: Principal = Depends(admin_required), conn: Connection = Depends(get_db)
):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT admin_id, name, email, is_active, created_at FROM admins ORDER BY admin_id"
        )
        rows = list(cur.fetchall())
    for row in rows:
        row["created_at"] = row["created_at"].isoformat()
    return rows


@router.patch("/admins/{admin_id}/status")
def update_admin_status(
    admin_id: int,
    payload: AdminStatusUpdate,
    request: Request,
    current_user: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    if current_user.id == str(admin_id) and not payload.is_active:
        raise HTTPException(status_code=400, detail="You cannot deactivate your own account.")
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE admins SET is_active = %s WHERE admin_id = %s RETURNING admin_id, name, email, is_active",
                (payload.is_active, admin_id),
            )
            row = cur.fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Admin account not found.")
        write_audit(conn, current_user, "admin.status_update", entity_type="admin", entity_id=admin_id, details={"is_active": payload.is_active}, request=request)
    return row


@router.get("/audit-logs")
def list_audit_logs(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    action: str | None = None,
    _: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    clause = "WHERE action = %s" if action else ""
    params: list = [action] if action else []
    with conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*)::int AS total FROM audit_logs {clause}", params)
        total = cur.fetchone()["total"]
        cur.execute(
            f"""
            SELECT log_id, actor_role, actor_id, action, entity_type, entity_id,
                   details, ip_address, created_at
            FROM audit_logs {clause}
            ORDER BY created_at DESC LIMIT %s OFFSET %s
            """,
            params + [page_size, (page - 1) * page_size],
        )
        items = list(cur.fetchall())
    for item in items:
        item["created_at"] = item["created_at"].isoformat()
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/audit-cleanup")
def audit_cleanup_status(
    _: Principal = Depends(admin_required),
    conn: Connection = Depends(get_db),
):
    """Report retention metadata without exposing it to non-administrators."""
    zone = resolve_timezone()
    now = datetime.now(timezone.utc)
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT period_key, period_start, period_end, deleted_count, status,
                   started_at, finished_at
            FROM audit_cleanup_runs
            WHERE status = 'succeeded'
            ORDER BY finished_at DESC NULLS LAST
            LIMIT 1
            """
        )
        last = cur.fetchone()
    if last is not None:
        for key in ("period_start", "period_end", "started_at", "finished_at"):
            if last.get(key) is not None:
                last[key] = last[key].isoformat()
    previous_key = previous_month_bounds(now, zone)[2]
    return {
        "last_cleanup": last,
        "next_cleanup_at": next_month_start(now, zone).isoformat(),
        "cleanup_due": last is None or last["period_key"] != previous_key,
        "timezone": str(zone),
    }
