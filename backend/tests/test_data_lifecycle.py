"""Administrator data lifecycle: graduation, departure and permanent deletion.

Phase 2 permanently removes former students' and faculty members' personal
account rows while preserving historical feedback, offerings, analytics and
performance reports (faculty history uses stable labels such as
``Former Faculty Member 001``; verbatim comments and historical context are
kept and may still be identifying).

These tests use only the isolated ``faculty_feedback_test`` database created by
``conftest.py``. They never touch a development or production database.
"""

from __future__ import annotations

import json

import psycopg
import pytest
from fastapi.testclient import TestClient

from .conftest import TEST_PASSWORD, TEST_PASSWORD_HASH, bearer, ratings, submit_feedback
from .pdf_text import extract_pdf_text

STUDENT_REASON = "Completed the eighth semester and graduated."
FACULTY_REASON = "Left the college at the end of the academic year."
ALPHA_NAME = "Faculty Alpha"
ALPHA_EMAIL = "alpha@test.local"
STUDENT_NAME = "Test Student"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _mark_graduated(
    client: TestClient, headers: dict, student_id: str, *, reason: str = STUDENT_REASON
):
    return client.post(
        f"/api/admin/lifecycle/students/{student_id}/graduation",
        headers=headers,
        json={"reason": reason},
    )


def _export_student(client: TestClient, headers: dict, student_id: str) -> dict:
    response = client.get(
        f"/api/admin/lifecycle/students/{student_id}/export", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _delete_student(
    client: TestClient,
    headers: dict,
    student_id: str,
    export_id: str,
    *,
    confirmation: str | None = None,
    reason: str = STUDENT_REASON,
):
    return client.request(
        "DELETE",
        f"/api/admin/lifecycle/students/{student_id}",
        headers=headers,
        json={
            "export_id": export_id,
            "confirmation": confirmation if confirmation is not None else student_id,
            "reason": reason,
            "acknowledge_history": True,
        },
    )


def _mark_departed(
    client: TestClient, headers: dict, faculty_id: int, *, reason: str = FACULTY_REASON
):
    return client.post(
        f"/api/admin/lifecycle/faculty/{faculty_id}/departure",
        headers=headers,
        json={"reason": reason},
    )


def _export_faculty(client: TestClient, headers: dict, faculty_id: int) -> dict:
    response = client.get(
        f"/api/admin/lifecycle/faculty/{faculty_id}/export", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _delete_faculty(
    client: TestClient,
    headers: dict,
    faculty_id: int,
    export_id: str,
    *,
    confirmation: str = ALPHA_EMAIL,
    reason: str = FACULTY_REASON,
):
    return client.request(
        "DELETE",
        f"/api/admin/lifecycle/faculty/{faculty_id}",
        headers=headers,
        json={
            "export_id": export_id,
            "confirmation": confirmation,
            "reason": reason,
            "acknowledge_history": True,
        },
    )


def _scalar(db, sql: str, params: tuple = ()):
    with db.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    return next(iter(row.values())) if row else None


def _add_enrollment(db, student_id: str, *, subject: str = "CS501", year: str = "2027-28"):
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO student_enrollments
                (student_id, subject_code, academic_year, semester_number, section)
            VALUES (%s, %s, %s, 5, 'A')
            """,
            (student_id, subject, year),
        )
    db.commit()


def _add_student_token(db, student_id: str, token_hash: str):
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO password_reset_tokens (student_id, token_hash, expires_at)
            VALUES (%s, %s, CURRENT_TIMESTAMP + INTERVAL '1 day')
            """,
            (student_id, token_hash),
        )
    db.commit()


def _add_faculty_token(db, faculty_id: int, token_hash: str):
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO password_reset_tokens (faculty_id, token_hash, expires_at)
            VALUES (%s, %s, CURRENT_TIMESTAMP + INTERVAL '1 day')
            """,
            (faculty_id, token_hash),
        )
    db.commit()


def _close_feedback_period(db, *, year: str = "2026-27", semester: int = 5) -> None:
    """Close the fixture's currently open period for deletion-positive tests."""
    with db.cursor() as cur:
        cur.execute(
            """
            UPDATE feedback_periods
            SET start_date = CURRENT_TIMESTAMP - INTERVAL '20 days',
                end_date = CURRENT_TIMESTAMP - INTERVAL '10 days'
            WHERE academic_year = %s AND semester_number = %s
            """,
            (year, semester),
        )
    db.commit()


def _insert_audit_row(
    db,
    *,
    actor_role: str = "admin",
    actor_id: str = "1",
    action: str = "test.unrelated",
    entity_type: str | None = "department",
    entity_id: str | None = "1",
    details: dict | None = None,
) -> int:
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO audit_logs
                (actor_role, actor_id, action, entity_type, entity_id, details)
            VALUES (%s, %s, %s, %s, %s, %s::jsonb)
            RETURNING log_id
            """,
            (
                actor_role,
                actor_id,
                action,
                entity_type,
                entity_id,
                json.dumps(details or {}),
            ),
        )
        log_id = cur.fetchone()["log_id"]
    db.commit()
    return log_id


def _add_subject_request(db, faculty_id: int, subject_code: str):
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO subject_requests
                (faculty_id, subject_code, subject_name, semester_number, status, admin_note)
            VALUES (%s, %s, 'Historical Elective', 5, 'pending', %s)
            RETURNING request_id
            """,
            (faculty_id, subject_code, f"Requested by {ALPHA_NAME}"),
        )
        request_id = cur.fetchone()["request_id"]
    db.commit()
    return request_id


def _generate_report(client: TestClient, headers: dict, faculty_id: int, *, year="2026-27", semester=5):
    return client.post(
        "/api/reports/admin/faculty-performance/generate",
        headers=headers,
        json={
            "faculty_id": faculty_id,
            "academic_year": year,
            "semester_number": semester,
        },
    )


_TABLE_ORDER = {
    "students": "student_id",
    "faculty": "faculty_id",
    "former_faculty": "former_faculty_id",
    "course_offerings": "offering_id",
    "faculty_performance_reports": "report_id",
    "feedback": "feedback_id",
    "feedback_answer": "answer_id",
    "completion_history": "history_id",
}


def _table_rows(db, table: str) -> list[dict]:
    with db.cursor() as cur:
        cur.execute(f"SELECT * FROM {table} ORDER BY {_TABLE_ORDER[table]}")
        return list(cur.fetchall())


def _create_second_admin(db, *, email: str = "second.admin@test.local") -> int:
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO admins (name, email, password_hash)
            VALUES (%s, %s, %s)
            RETURNING admin_id
            """,
            ("Second Administrator", email, TEST_PASSWORD_HASH),
        )
        admin_id = cur.fetchone()["admin_id"]
    db.commit()
    return admin_id


def _backdate_export_audit(db, export_id: str, *, minutes: int = 31) -> None:
    with db.cursor() as cur:
        cur.execute(
            """
            UPDATE audit_logs
            SET created_at = CURRENT_TIMESTAMP - make_interval(mins => %s)
            WHERE action = 'lifecycle.export'
              AND details->>'export_id' = %s
            """,
            (minutes, export_id),
        )
        assert cur.rowcount == 1
    db.commit()


def _add_completion_history(
    db, faculty_id: int, *, eligible: int = 3, submitted: int = 1
) -> None:
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO completion_history
                (faculty_id, subject_code, academic_year, semester_number, section,
                 archived_eligible_count, archived_submitted_count)
            VALUES (%s, 'CS501', '2026-27', 5, 'A', %s, %s)
            """,
            (faculty_id, eligible, submitted),
        )
    db.commit()


# ---------------------------------------------------------------------------
# Authorization
# ---------------------------------------------------------------------------


def test_lifecycle_routes_are_admin_only(
    client: TestClient, data: dict, student_headers: dict, faculty_a_headers: dict
) -> None:
    student_id = data["student_id"]
    faculty_id = data["faculty"]["a"]
    delete_body = {
        "export_id": "0" * 32,
        "confirmation": student_id,
        "reason": "A sufficiently long reason.",
        "acknowledge_history": True,
    }
    calls = [
        ("GET", "/api/admin/lifecycle/history", None),
        ("GET", "/api/admin/lifecycle/students/candidates", None),
        ("GET", f"/api/admin/lifecycle/students/{student_id}/impact", None),
        ("GET", f"/api/admin/lifecycle/students/{student_id}/export", None),
        ("POST", f"/api/admin/lifecycle/students/{student_id}/graduation", {"reason": "Valid reason"}),
        ("DELETE", f"/api/admin/lifecycle/students/{student_id}", delete_body),
        ("GET", "/api/admin/lifecycle/faculty/candidates", None),
        ("GET", f"/api/admin/lifecycle/faculty/{faculty_id}/impact", None),
        ("POST", f"/api/admin/lifecycle/faculty/{faculty_id}/departure", {"reason": "Valid reason"}),
    ]

    for method, path, body in calls:
        unauthenticated = client.request(method, path, json=body)
        assert unauthenticated.status_code == 401, (method, path, unauthenticated.text)

        as_student = client.request(method, path, headers=student_headers, json=body)
        assert as_student.status_code == 403, (method, path, as_student.text)

        as_faculty = client.request(method, path, headers=faculty_a_headers, json=body)
        assert as_faculty.status_code == 403, (method, path, as_faculty.text)


# ---------------------------------------------------------------------------
# Student lifecycle (permanent deletion)
# ---------------------------------------------------------------------------


def test_student_preview_reports_counts_and_blockers(
    client: TestClient, data: dict, admin_headers: dict, student_headers: dict
) -> None:
    submit_feedback(client, data, student_headers, offering_key="a", score=4)

    response = client.get(
        f"/api/admin/lifecycle/students/{data['student_id']}/impact", headers=admin_headers
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["counts"]["feedback"] == 1
    assert body["counts"]["answers"] == len(data["question_ids"])
    assert body["can_delete"] is False
    assert body["can_deidentify"] is False
    assert {blocker["code"] for blocker in body["blockers"]} == {
        "graduation_not_confirmed",
        "student_still_active",
    }
    assert body["required_confirmation"] == data["student_id"]
    assert body["export_window_minutes"] == 30
    assert "Permanent deletion" in body["deletion_notice"]


def test_student_cannot_be_deleted_before_graduation_is_confirmed(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    response = _delete_student(
        client, admin_headers, data["student_id"], export_id="a" * 32
    )
    assert response.status_code == 409
    assert "Graduation has not been confirmed" in response.json()["detail"]


def test_student_deletion_requires_a_recent_export(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    assert _mark_graduated(client, admin_headers, data["student_id"]).status_code == 200

    response = _delete_student(
        client, admin_headers, data["student_id"], export_id="b" * 32
    )
    assert response.status_code == 409
    assert "export" in response.json()["detail"].lower()

    # Nothing changed.
    assert (
        _scalar(db := client.app, "SELECT 1") if False else
        client.get(
            f"/api/admin/lifecycle/students/{data['student_id']}/impact",
            headers=admin_headers,
        ).json()["deidentified_at"]
        is None
    )


def test_student_deletion_requires_matching_confirmation(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    assert _mark_graduated(client, admin_headers, data["student_id"]).status_code == 200
    export = _export_student(client, admin_headers, data["student_id"])

    response = _delete_student(
        client,
        admin_headers,
        data["student_id"],
        export["export_id"],
        confirmation="WRONG-USN",
    )
    assert response.status_code == 400
    assert "does not match" in response.json()["detail"]


def test_student_deletion_rejects_export_from_another_admin(
    client: TestClient, data: dict, admin_headers: dict, student_headers: dict, db
) -> None:
    student_id = data["student_id"]
    submit_feedback(client, data, student_headers, offering_key="a", score=4)
    _add_completion_history(db, data["faculty"]["a"])
    assert _mark_graduated(client, admin_headers, student_id).status_code == 200
    export = _export_student(client, admin_headers, student_id)

    second_admin_id = _create_second_admin(db)
    other_admin_headers = bearer(second_admin_id, "admin")
    tables = (
        "students",
        "feedback",
        "feedback_answer",
        "completion_history",
    )
    before = {table: _table_rows(db, table) for table in tables}

    response = _delete_student(
        client, other_admin_headers, student_id, export["export_id"]
    )
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert "export" in detail.lower()
    assert "this administrator account" in detail

    for table in tables:
        assert _table_rows(db, table) == before[table], f"{table} changed after rejected deletion"
    assert _scalar(db, "SELECT COUNT(*)::int FROM students WHERE student_id = %s", (student_id,)) == 1
    assert _scalar(db, "SELECT COUNT(*)::int FROM audit_logs WHERE action = 'student.delete'") == 0


def test_student_expired_export_is_rejected_and_fresh_same_admin_export_is_accepted(
    client: TestClient, data: dict, admin_headers: dict, student_headers: dict, db
) -> None:
    student_id = data["student_id"]
    submit_feedback(client, data, student_headers, offering_key="a", score=4)
    _add_completion_history(db, data["faculty"]["a"])
    assert _mark_graduated(client, admin_headers, student_id).status_code == 200
    expired_export = _export_student(client, admin_headers, student_id)
    _backdate_export_audit(db, expired_export["export_id"], minutes=31)

    tables = (
        "students",
        "feedback",
        "feedback_answer",
        "completion_history",
    )
    before = {table: _table_rows(db, table) for table in tables}

    rejected = _delete_student(
        client, admin_headers, student_id, expired_export["export_id"]
    )
    assert rejected.status_code == 409, rejected.text
    detail = rejected.json()["detail"]
    assert "export" in detail.lower()
    assert "30 minutes" in detail

    for table in tables:
        assert _table_rows(db, table) == before[table], f"{table} changed after expired export"
    assert _scalar(db, "SELECT COUNT(*)::int FROM students WHERE student_id = %s", (student_id,)) == 1
    assert _scalar(db, "SELECT COUNT(*)::int FROM audit_logs WHERE action = 'student.delete'") == 0

    fresh_export = _export_student(client, admin_headers, student_id)
    assert fresh_export["export_id"] != expired_export["export_id"]
    accepted = _delete_student(
        client, admin_headers, student_id, fresh_export["export_id"]
    )
    assert accepted.status_code == 200, accepted.text
    body = accepted.json()
    assert body["deleted"] is True
    assert body["preserved"]["feedback"] == len(before["feedback"])
    assert body["preserved"]["answers"] == len(before["feedback_answer"])
    assert _scalar(db, "SELECT COUNT(*)::int FROM students WHERE student_id = %s", (student_id,)) == 0
    assert _scalar(db, "SELECT COUNT(*)::int FROM feedback") == len(before["feedback"])
    assert _scalar(db, "SELECT COUNT(*)::int FROM feedback_answer") == len(before["feedback_answer"])
    assert _table_rows(db, "completion_history") == before["completion_history"]


def test_student_permanent_deletion_removes_person_and_preserves_history(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    student_headers: dict,
    second_student_headers: dict,
    db,
) -> None:
    student_id = data["student_id"]
    comment_a = "The lectures were clear and the examples were genuinely useful."
    comment_b = "Well structured sessions with helpful practical demonstrations."
    first = submit_feedback(
        client, data, student_headers, offering_key="a", score=4, comment=comment_a
    )
    second = submit_feedback(
        client, data, student_headers, offering_key="a2", score=5, comment=comment_b
    )
    submit_feedback(client, data, second_student_headers, offering_key="b", score=3)

    _add_enrollment(db, student_id)
    _add_student_token(db, student_id, "a" * 64)
    with db.cursor() as cur:
        cur.execute(
            "UPDATE students SET recovery_email = %s WHERE student_id = %s",
            ("student.recovery@example.test", student_id),
        )
    db.commit()

    before_totals = {
        "questions": len(data["question_ids"]),
        "feedback": _scalar(db, "SELECT COUNT(*)::int FROM feedback"),
        "answers": _scalar(db, "SELECT COUNT(*)::int FROM feedback_answer"),
    }

    impact = client.get(
        f"/api/admin/lifecycle/students/{student_id}/impact", headers=admin_headers
    )
    assert impact.status_code == 200, impact.text
    assert impact.json()["counts"] == {
        "feedback": 2,
        "answers": 2 * len(data["question_ids"]),
        "enrollments": 1,
        "password_reset_tokens": 1,
    }

    assert _mark_graduated(client, admin_headers, student_id).status_code == 200
    export = _export_student(client, admin_headers, student_id)
    assert export["entity_type"] == "student"
    assert {row["comment"] for row in export["feedback"]} == {comment_a, comment_b}

    response = _delete_student(
        client,
        admin_headers,
        student_id,
        export["export_id"],
        reason=f"Graduated student {STUDENT_NAME} ({student_id}).",
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted"] is True
    assert body["counts"]["feedback"] == 2
    assert body["preserved"] == {"feedback": 2, "answers": 2 * len(data["question_ids"])}
    assert "permanently deleted" in body["message"].lower()
    assert student_id not in json.dumps(body)

    # Original student row, enrollments and tokens are permanently gone.
    assert _scalar(db, "SELECT COUNT(*)::int FROM students WHERE student_id = %s", (student_id,)) == 0
    assert _scalar(db, "SELECT COUNT(*)::int FROM students") == 1
    assert _scalar(db, "SELECT COUNT(*)::int FROM student_enrollments WHERE student_id = %s", (student_id,)) == 0
    assert _scalar(db, "SELECT COUNT(*)::int FROM password_reset_tokens WHERE student_id = %s", (student_id,)) == 0
    assert _scalar(db, "SELECT COUNT(*)::int FROM students WHERE name = %s OR recovery_email = %s", (STUDENT_NAME, "student.recovery@example.test")) == 0

    # Historical feedback and ratings remain, detached from any student.
    assert _scalar(db, "SELECT COUNT(*)::int FROM feedback") == before_totals["feedback"]
    assert _scalar(db, "SELECT COUNT(*)::int FROM feedback_answer") == before_totals["answers"]
    assert _scalar(db, "SELECT COUNT(*)::int FROM feedback WHERE student_id IS NOT NULL AND student_id = %s", (student_id,)) == 0
    assert _scalar(db, "SELECT COUNT(*)::int FROM feedback WHERE student_id IS NOT NULL") == 1  # second student
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT fb.feedback_id, fb.student_id, fb.comment, co.subject_code,
                   co.academic_year, co.semester_number,
                   array_agg(fa.rating ORDER BY fa.question_id) AS ratings
            FROM feedback fb
            JOIN course_offerings co ON co.offering_id = fb.offering_id
            JOIN feedback_answer fa ON fa.feedback_id = fb.feedback_id
            WHERE fb.comment IN (%s, %s)
            GROUP BY fb.feedback_id, fb.student_id, fb.comment, co.subject_code,
                     co.academic_year, co.semester_number
            ORDER BY fb.comment
            """,
            (comment_a, comment_b),
        )
        preserved = list(cur.fetchall())
    assert {row["comment"] for row in preserved} == {comment_a, comment_b}
    assert all(row["student_id"] is None for row in preserved)
    assert {row["subject_code"] for row in preserved} == {"CS501", "CS503"}
    assert all(row["academic_year"] == "2026-27" and row["semester_number"] == 5 for row in preserved)
    assert all(row["ratings"] == [4] * len(data["question_ids"]) for row in preserved if row["subject_code"] == "CS501")
    assert all(row["ratings"] == [5] * len(data["question_ids"]) for row in preserved if row["subject_code"] == "CS503")
    assert {row["feedback_id"] for row in preserved} == {first["feedback_id"], second["feedback_id"]}

    # No identifying audit entry or retained text mentions the former student.
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT COUNT(*)::int AS total
            FROM audit_logs
            WHERE actor_role = 'student'
               OR entity_id = %s
               OR entity_type = 'student'
               OR details::text ILIKE %s
               OR details::text ILIKE %s
               OR details::text ILIKE %s
            """,
            (student_id, f"%{student_id}%", f"%{STUDENT_NAME}%", "%student.recovery@example.test%"),
        )
        assert cur.fetchone()["total"] == 0, "identifying audit rows were retained"
        cur.execute("SELECT action, details FROM audit_logs WHERE action = 'student.delete'")
        deletion_audit = cur.fetchone()
    assert deletion_audit is not None
    assert student_id not in json.dumps(deletion_audit["details"])
    assert STUDENT_NAME not in json.dumps(deletion_audit["details"])
    assert "[redacted]" in deletion_audit["details"]["reason"]

    # Analytics and reports continue to work using preserved historical feedback.
    analytics = client.get("/api/analytics/admin", headers=admin_headers)
    assert analytics.status_code == 200, analytics.text
    analytics_body = analytics.json()
    assert analytics_body["counts"]["feedback_count"] == before_totals["feedback"]
    assert analytics_body["counts"]["total_students"] == 1
    assert comment_a in {row["comment"] for row in analytics_body["sentiment"]["positive_comments"] + analytics_body["sentiment"]["negative_comments"]} or comment_a in json.dumps(analytics_body)

    faculty_analytics = client.get(
        f"/api/analytics/admin/faculty/{data['faculty']['a']}", headers=admin_headers
    )
    assert faculty_analytics.status_code == 200, faculty_analytics.text
    assert faculty_analytics.json()["overall"]["response_count"] == 2
    assert {comment_a, comment_b} <= {row["comment"] for row in faculty_analytics.json()["comments"]}

    report = client.get("/api/reports/admin?format=csv", headers=admin_headers)
    assert report.status_code == 200, report.text
    assert "Department Analytics Report" in report.text
    assert student_id not in report.text
    assert STUDENT_NAME not in report.text

    # Cleanup history is available and non-identifying.
    history = client.get("/api/admin/lifecycle/history", headers=admin_headers)
    assert history.status_code == 200, history.text
    history_text = json.dumps(history.json())
    assert "student.delete" in history_text
    assert student_id not in history_text
    assert STUDENT_NAME not in history_text

    # The other student is untouched and can still use the system.
    assert _scalar(db, "SELECT COUNT(*)::int FROM students WHERE student_id = %s", (data["second_student_id"],)) == 1
    assert (
        client.get("/api/students/me/profile", headers=second_student_headers).status_code
        == 200
    )


def test_student_deletion_blocks_open_feedback_period_enrollment(
    client: TestClient, data: dict, admin_headers: dict, db
) -> None:
    # The fixture has an open period for 2026-27 / semester 5.
    _add_enrollment(db, data["student_id"], subject="CS501", year="2026-27")

    assert _mark_graduated(client, admin_headers, data["student_id"]).status_code == 200
    export = _export_student(client, admin_headers, data["student_id"])
    response = _delete_student(
        client, admin_headers, data["student_id"], export["export_id"]
    )
    assert response.status_code == 409
    assert "currently open" in response.json()["detail"]

    assert _scalar(db, "SELECT COUNT(*)::int FROM students WHERE student_id = %s", (data["student_id"],)) == 1
    assert _scalar(db, "SELECT COUNT(*)::int FROM student_enrollments WHERE student_id = %s", (data["student_id"],)) == 1


def test_student_deleted_account_cannot_sign_in_or_be_edited(
    client: TestClient, data: dict, admin_headers: dict, db
) -> None:
    assert _mark_graduated(client, admin_headers, data["student_id"]).status_code == 200
    export = _export_student(client, admin_headers, data["student_id"])
    assert _delete_student(
        client, admin_headers, data["student_id"], export["export_id"]
    ).status_code == 200

    login = client.post(
        "/api/auth/student/login",
        json={"student_id": data["student_id"], "password": TEST_PASSWORD},
    )
    assert login.status_code == 401

    edit = client.patch(
        f"/api/admin/students/{data['student_id']}",
        headers=admin_headers,
        json={
            "name": "Restored Name",
            "department_id": data["department_id"],
            "section": "A",
        },
    )
    assert edit.status_code == 404

    restore = client.patch(
        f"/api/admin/students/{data['student_id']}/status",
        headers=admin_headers,
        json={"is_active": True},
    )
    assert restore.status_code == 404


def test_student_graduation_can_be_revoked_before_deletion(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    assert _mark_graduated(client, admin_headers, data["student_id"]).status_code == 200

    response = client.request(
        "DELETE",
        f"/api/admin/lifecycle/students/{data['student_id']}/graduation",
        headers=admin_headers,
        json={"reason": "Graduation was recorded by mistake."},
    )
    assert response.status_code == 200, response.text

    impact = client.get(
        f"/api/admin/lifecycle/students/{data['student_id']}/impact", headers=admin_headers
    ).json()
    assert impact["graduated_at"] is None
    assert impact["can_delete"] is False


# ---------------------------------------------------------------------------
# Faculty lifecycle (permanent deletion + historical labels)
# ---------------------------------------------------------------------------


def test_faculty_cannot_be_deleted_before_departure_is_confirmed(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    faculty_id = data["faculty"]["a"]
    response = _delete_faculty(
        client, admin_headers, faculty_id, "c" * 32, confirmation=ALPHA_EMAIL
    )
    assert response.status_code == 409
    assert "Departure has not been confirmed" in response.json()["detail"]


def test_faculty_permanent_deletion_preserves_history_under_label(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    student_headers: dict,
    second_student_headers: dict,
    db,
) -> None:
    faculty_id = data["faculty"]["a"]
    comment_a = "Very organised lectures with practical examples every week."
    comment_b = "Clear answers to questions and steady syllabus coverage."
    submit_feedback(
        client, data, student_headers, offering_key="a", score=5, comment=comment_a
    )
    submit_feedback(
        client, data, second_student_headers, offering_key="a2", score=3, comment=comment_b
    )

    generated = _generate_report(client, admin_headers, faculty_id)
    assert generated.status_code == 200, generated.text
    report_id = generated.json()["report_id"]
    report_snapshot_before = generated.json()["snapshot"]
    assert report_snapshot_before["faculty"]["name"] == ALPHA_NAME

    request_id = _add_subject_request(db, faculty_id, "CS599")
    _add_faculty_token(db, faculty_id, "b" * 64)

    impact = client.get(
        f"/api/admin/lifecycle/faculty/{faculty_id}/impact", headers=admin_headers
    )
    assert impact.status_code == 200, impact.text
    impact_body = impact.json()
    assert impact_body["counts"] == {
        "offerings": 2,
        "feedback": 2,
        "answers": 2 * len(data["question_ids"]),
        "selections": 2,
        "subject_requests": 1,
        "performance_reports": 1,
        "password_reset_tokens": 1,
    }
    assert impact_body["former_faculty_label"] == "Former Faculty Member 001"
    assert impact_body["can_delete"] is False
    assert {blocker["code"] for blocker in impact_body["blockers"]} == {
        "departure_not_confirmed",
        "faculty_not_inactive",
        "open_feedback_period",
    }
    assert len(impact_body["open_period_offerings"]) == 2

    assert _mark_departed(client, admin_headers, faculty_id).status_code == 200
    after_departure = client.get(
        f"/api/admin/lifecycle/faculty/{faculty_id}/impact", headers=admin_headers
    )
    assert after_departure.status_code == 200, after_departure.text
    assert after_departure.json()["can_delete"] is False
    assert {
        blocker["code"] for blocker in after_departure.json()["blockers"]
    } == {"open_feedback_period"}
    assert after_departure.json()["former_faculty_label"] == "Former Faculty Member 001"
    _close_feedback_period(db)
    ready = client.get(
        f"/api/admin/lifecycle/faculty/{faculty_id}/impact", headers=admin_headers
    )
    assert ready.status_code == 200, ready.text
    assert ready.json()["can_delete"] is True
    export = _export_faculty(client, admin_headers, faculty_id)
    assert export["entity"]["email"] == ALPHA_EMAIL

    response = _delete_faculty(
        client,
        admin_headers,
        faculty_id,
        export["export_id"],
        confirmation=ALPHA_EMAIL,
        reason=f"{ALPHA_NAME} ({ALPHA_EMAIL}) left the college.",
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted"] is True
    assert body["former_faculty_label"] == "Former Faculty Member 001"
    assert body["counts"]["feedback"] == 2
    assert body["preserved"] == {
        "offerings": 2,
        "feedback": 2,
        "answers": 2 * len(data["question_ids"]),
        "performance_reports": 1,
    }
    assert ALPHA_NAME not in json.dumps(body)
    assert ALPHA_EMAIL not in json.dumps(body)

    # Personal and account rows are permanently gone.
    assert _scalar(db, "SELECT COUNT(*)::int FROM faculty WHERE faculty_id = %s", (faculty_id,)) == 0
    assert _scalar(db, "SELECT COUNT(*)::int FROM faculty WHERE email = %s OR name = %s", (ALPHA_EMAIL, ALPHA_NAME)) == 0
    assert _scalar(db, "SELECT COUNT(*)::int FROM faculty_subject_selections WHERE faculty_id = %s", (faculty_id,)) == 0
    assert _scalar(db, "SELECT COUNT(*)::int FROM subject_requests WHERE request_id = %s OR faculty_id = %s", (request_id, faculty_id)) == 0
    assert _scalar(db, "SELECT COUNT(*)::int FROM password_reset_tokens WHERE faculty_id = %s", (faculty_id,)) == 0

    # Former-faculty label row is the only historical reference.
    with db.cursor() as cur:
        cur.execute("SELECT former_faculty_id, label, department_id FROM former_faculty")
        former = list(cur.fetchall())
    assert len(former) == 1
    assert former[0]["label"] == "Former Faculty Member 001"
    assert former[0]["former_faculty_id"] == body["former_faculty_id"]
    assert former[0]["department_id"] == data["department_id"]

    # Offerings, feedback, ratings and comments survive under the label.
    assert _scalar(db, "SELECT COUNT(*)::int FROM course_offerings") == 3
    assert _scalar(db, "SELECT COUNT(*)::int FROM course_offerings WHERE faculty_id = %s", (faculty_id,)) == 0
    assert _scalar(db, "SELECT COUNT(*)::int FROM course_offerings WHERE former_faculty_id = %s", (body["former_faculty_id"],)) == 2
    assert _scalar(db, "SELECT COUNT(*)::int FROM feedback") == 2
    assert _scalar(db, "SELECT COUNT(*)::int FROM feedback_answer") == 2 * len(data["question_ids"])
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT fb.student_id, fb.comment, co.subject_code, co.academic_year,
                   co.semester_number, ff.label, array_agg(fa.rating ORDER BY fa.question_id) AS ratings
            FROM feedback fb
            JOIN course_offerings co ON co.offering_id = fb.offering_id
            JOIN former_faculty ff ON ff.former_faculty_id = co.former_faculty_id
            JOIN feedback_answer fa ON fa.feedback_id = fb.feedback_id
            GROUP BY fb.feedback_id, fb.student_id, fb.comment, co.subject_code,
                     co.academic_year, co.semester_number, ff.label
            ORDER BY co.subject_code
            """,
        )
        preserved = list(cur.fetchall())
    assert {row["comment"] for row in preserved} == {comment_a, comment_b}
    assert {row["subject_code"] for row in preserved} == {"CS501", "CS503"}
    assert all(row["academic_year"] == "2026-27" and row["semester_number"] == 5 for row in preserved)
    assert all(row["label"] == "Former Faculty Member 001" for row in preserved)
    assert preserved[0]["ratings"] == [5] * len(data["question_ids"])
    assert preserved[1]["ratings"] == [3] * len(data["question_ids"])

    # Stored performance report is preserved with a scrubbed snapshot.
    with db.cursor() as cur:
        cur.execute(
            "SELECT faculty_id, former_faculty_id, snapshot FROM faculty_performance_reports WHERE report_id = %s",
            (report_id,),
        )
        stored_report = cur.fetchone()
    assert stored_report["faculty_id"] is None
    assert stored_report["former_faculty_id"] == body["former_faculty_id"]
    stored_snapshot = stored_report["snapshot"]
    assert stored_snapshot["faculty"]["name"] == "Former Faculty Member 001"
    assert stored_snapshot["faculty"]["former_faculty_label"] == "Former Faculty Member 001"
    assert "email" not in stored_snapshot["faculty"]
    assert "faculty_id" not in stored_snapshot["faculty"]
    assert stored_snapshot["overall"]["response_count"] == 2
    serialized_snapshot = json.dumps(stored_snapshot)
    assert ALPHA_NAME not in serialized_snapshot
    assert ALPHA_EMAIL not in serialized_snapshot

    # No retained database row or audit entry identifies the former faculty member.
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT COUNT(*)::int AS total
            FROM audit_logs
            WHERE actor_role = 'faculty'
               OR entity_type = 'faculty'
               OR entity_id = %s
               OR details->>'faculty_id' = %s
               OR details::text ILIKE %s
               OR details::text ILIKE %s
            """,
            (
                str(faculty_id),
                str(faculty_id),
                f"%{ALPHA_NAME}%",
                f"%{ALPHA_EMAIL}%",
            ),
        )
        assert cur.fetchone()["total"] == 0, "identifying audit rows were retained"
        cur.execute("SELECT details FROM audit_logs WHERE action = 'faculty.delete'")
        deletion_audit = cur.fetchone()
        cur.execute(
            "SELECT snapshot::text AS snapshot_text FROM faculty_performance_reports WHERE report_id = %s",
            (report_id,),
        )
        snapshot_text = cur.fetchone()["snapshot_text"]
        cur.execute(
            "SELECT COUNT(*)::int AS total FROM subject_requests WHERE admin_note ILIKE %s",
            (f"%{ALPHA_NAME}%",),
        )
        assert cur.fetchone()["total"] == 0
    assert deletion_audit is not None
    assert ALPHA_NAME not in json.dumps(deletion_audit["details"])
    assert ALPHA_EMAIL not in json.dumps(deletion_audit["details"])
    assert "[redacted]" in deletion_audit["details"]["reason"]
    assert ALPHA_NAME not in snapshot_text
    assert ALPHA_EMAIL not in snapshot_text

    # Historical reports display the label, and sending to a deleted person is refused.
    detail = client.get(
        f"/api/reports/admin/faculty-performance/{report_id}", headers=admin_headers
    )
    assert detail.status_code == 200, detail.text
    detail_body = detail.json()
    assert detail_body["is_former"] is True
    assert detail_body["faculty_id"] is None
    assert detail_body["former_faculty_id"] == body["former_faculty_id"]
    assert detail_body["faculty_name"] == "Former Faculty Member 001"
    assert detail_body["snapshot"]["overall"]["response_count"] == 2
    assert {row["comment"] for row in detail_body["snapshot"]["comments"]} == {comment_a, comment_b}

    pdf = client.get(
        f"/api/reports/admin/faculty-performance/{report_id}/pdf", headers=admin_headers
    )
    assert pdf.status_code == 200, pdf.text
    pdf_text = extract_pdf_text(pdf.content)
    assert "Former Faculty Member 001" in pdf_text
    assert ALPHA_NAME not in pdf_text
    assert ALPHA_EMAIL not in pdf_text

    send = client.post(
        f"/api/reports/admin/faculty-performance/{report_id}/send", headers=admin_headers
    )
    assert send.status_code == 404

    status = client.get(
        "/api/reports/admin/faculty-performance",
        headers=admin_headers,
        params={"academic_year": "2026-27", "semester_number": 5},
    )
    assert status.status_code == 200, status.text
    former_row = next(
        item for item in status.json()["faculty"] if item["former_faculty_id"] == body["former_faculty_id"]
    )
    assert former_row["is_former"] is True
    assert former_row["faculty_id"] is None
    assert former_row["name"] == "Former Faculty Member 001"
    assert former_row["email"] is None
    assert former_row["response_count"] == 2
    assert former_row["report_id"] == report_id

    # Department analytics still include the historical label and rating data.
    analytics = client.get("/api/analytics/admin", headers=admin_headers)
    assert analytics.status_code == 200, analytics.text
    analytics_body = analytics.json()
    former_perf = next(
        row for row in analytics_body["faculty_performance"]
        if row["former_faculty_id"] == body["former_faculty_id"]
    )
    assert former_perf["faculty_id"] is None
    assert former_perf["name"] == "Former Faculty Member 001"
    assert former_perf["is_former"] is True
    assert former_perf["response_count"] == 2
    assert any(
        option["former_faculty_id"] == body["former_faculty_id"]
        and option["name"] == "Former Faculty Member 001"
        for option in analytics_body["filter_options"]["faculty"]
    )
    assert ALPHA_EMAIL not in json.dumps(analytics_body)

    admin_report = client.get("/api/reports/admin?format=csv", headers=admin_headers)
    assert admin_report.status_code == 200, admin_report.text
    assert "Former Faculty Member 001" in admin_report.text
    assert ALPHA_NAME not in admin_report.text
    assert ALPHA_EMAIL not in admin_report.text

    catalog = client.get("/api/catalog/course-offerings", headers=admin_headers)
    assert catalog.status_code == 200, catalog.text
    former_offerings = [
        item for item in catalog.json()["items"]
        if item["former_faculty_id"] == body["former_faculty_id"]
    ]
    assert len(former_offerings) == 2
    assert all(item["faculty_name"] == "Former Faculty Member 001" for item in former_offerings)
    assert all(item["faculty_id"] is None for item in former_offerings)

    # Admin student detail still resolves submissions to a former faculty label.
    student_detail = client.get(
        f"/api/admin/students/{data['second_student_id']}", headers=admin_headers
    )
    assert student_detail.status_code == 200, student_detail.text
    submissions = student_detail.json()["submissions"]
    assert len(submissions) == 1
    assert submissions[0]["faculty_name"] == "Former Faculty Member 001"

    # Cleanup history shows the non-identifying label.
    history = client.get("/api/admin/lifecycle/history", headers=admin_headers)
    assert history.status_code == 200, history.text
    history_text = json.dumps(history.json())
    assert "faculty.delete" in history_text
    assert "Former Faculty Member 001" in history_text
    assert ALPHA_NAME not in history_text
    assert ALPHA_EMAIL not in history_text

    # The other faculty member is untouched.
    assert _scalar(db, "SELECT COUNT(*)::int FROM faculty WHERE faculty_id = %s", (data["faculty"]["b"],)) == 1
    assert _scalar(db, "SELECT COUNT(*)::int FROM course_offerings WHERE faculty_id = %s", (data["faculty"]["b"],)) == 1


def test_faculty_deletion_rejects_export_from_another_admin(
    client: TestClient, data: dict, admin_headers: dict, student_headers: dict, db
) -> None:
    faculty_id = data["faculty"]["a"]
    submit_feedback(client, data, student_headers, offering_key="a", score=5)
    generated = _generate_report(client, admin_headers, faculty_id)
    assert generated.status_code == 200, generated.text
    _add_completion_history(db, faculty_id)
    _close_feedback_period(db)
    assert _mark_departed(client, admin_headers, faculty_id).status_code == 200
    export = _export_faculty(client, admin_headers, faculty_id)

    second_admin_id = _create_second_admin(db)
    other_admin_headers = bearer(second_admin_id, "admin")
    tables = (
        "faculty",
        "former_faculty",
        "course_offerings",
        "faculty_performance_reports",
        "feedback",
        "feedback_answer",
        "completion_history",
    )
    before = {table: _table_rows(db, table) for table in tables}

    response = _delete_faculty(
        client,
        other_admin_headers,
        faculty_id,
        export["export_id"],
        confirmation=ALPHA_EMAIL,
    )
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert "export" in detail.lower()
    assert "this administrator account" in detail

    for table in tables:
        assert _table_rows(db, table) == before[table], f"{table} changed after rejected deletion"
    assert _scalar(db, "SELECT COUNT(*)::int FROM faculty WHERE faculty_id = %s", (faculty_id,)) == 1
    assert _scalar(db, "SELECT COUNT(*)::int FROM former_faculty") == 0
    assert _scalar(db, "SELECT COUNT(*)::int FROM audit_logs WHERE action = 'faculty.delete'") == 0


def test_faculty_expired_export_is_rejected_and_fresh_same_admin_export_is_accepted(
    client: TestClient, data: dict, admin_headers: dict, student_headers: dict, db
) -> None:
    faculty_id = data["faculty"]["a"]
    submit_feedback(client, data, student_headers, offering_key="a", score=5)
    generated = _generate_report(client, admin_headers, faculty_id)
    assert generated.status_code == 200, generated.text
    _add_completion_history(db, faculty_id)
    _close_feedback_period(db)
    assert _mark_departed(client, admin_headers, faculty_id).status_code == 200
    expired_export = _export_faculty(client, admin_headers, faculty_id)
    _backdate_export_audit(db, expired_export["export_id"], minutes=31)

    tables = (
        "faculty",
        "former_faculty",
        "course_offerings",
        "faculty_performance_reports",
        "feedback",
        "feedback_answer",
        "completion_history",
    )
    before = {table: _table_rows(db, table) for table in tables}

    rejected = _delete_faculty(
        client,
        admin_headers,
        faculty_id,
        expired_export["export_id"],
        confirmation=ALPHA_EMAIL,
    )
    assert rejected.status_code == 409, rejected.text
    detail = rejected.json()["detail"]
    assert "export" in detail.lower()
    assert "30 minutes" in detail

    for table in tables:
        assert _table_rows(db, table) == before[table], f"{table} changed after expired export"
    assert _scalar(db, "SELECT COUNT(*)::int FROM faculty WHERE faculty_id = %s", (faculty_id,)) == 1
    assert _scalar(db, "SELECT COUNT(*)::int FROM former_faculty") == 0
    assert _scalar(db, "SELECT COUNT(*)::int FROM audit_logs WHERE action = 'faculty.delete'") == 0

    fresh_export = _export_faculty(client, admin_headers, faculty_id)
    assert fresh_export["export_id"] != expired_export["export_id"]
    accepted = _delete_faculty(
        client,
        admin_headers,
        faculty_id,
        fresh_export["export_id"],
        confirmation=ALPHA_EMAIL,
    )
    assert accepted.status_code == 200, accepted.text
    body = accepted.json()
    assert body["deleted"] is True
    assert body["former_faculty_label"] == "Former Faculty Member 001"
    expected_offerings = sum(
        1 for row in before["course_offerings"] if row["faculty_id"] == faculty_id
    )
    assert body["preserved"]["offerings"] == expected_offerings
    assert body["preserved"]["feedback"] == len(before["feedback"])
    assert body["preserved"]["answers"] == len(before["feedback_answer"])
    assert _scalar(db, "SELECT COUNT(*)::int FROM faculty WHERE faculty_id = %s", (faculty_id,)) == 0
    assert (
        _scalar(
            db,
            "SELECT COUNT(*)::int FROM course_offerings WHERE former_faculty_id = %s",
            (body["former_faculty_id"],),
        )
        == expected_offerings
    )
    assert _scalar(db, "SELECT COUNT(*)::int FROM feedback") == len(before["feedback"])
    assert _scalar(db, "SELECT COUNT(*)::int FROM feedback_answer") == len(before["feedback_answer"])
    with db.cursor() as cur:
        cur.execute(
            "SELECT faculty_id, former_faculty_id, archived_eligible_count, archived_submitted_count FROM completion_history"
        )
        archived = cur.fetchone()
    assert archived["faculty_id"] is None
    assert archived["former_faculty_id"] == body["former_faculty_id"]
    assert archived["archived_eligible_count"] == 3
    assert archived["archived_submitted_count"] == 1


def test_faculty_deleted_account_cannot_sign_in_or_be_restored(
    client: TestClient, data: dict, admin_headers: dict, db
) -> None:
    faculty_id = data["faculty"]["a"]
    _close_feedback_period(db)
    assert _mark_departed(client, admin_headers, faculty_id).status_code == 200
    export = _export_faculty(client, admin_headers, faculty_id)
    assert _delete_faculty(
        client, admin_headers, faculty_id, export["export_id"], confirmation=ALPHA_EMAIL
    ).status_code == 200

    login = client.post(
        "/api/auth/faculty/login",
        json={"email": ALPHA_EMAIL, "password": TEST_PASSWORD},
    )
    assert login.status_code == 401

    restore = client.patch(
        f"/api/admin/faculty/{faculty_id}/status",
        headers=admin_headers,
        json={"status": "approved"},
    )
    assert restore.status_code == 404


def test_former_faculty_labels_are_stable_unique_and_sequential(
    client: TestClient, data: dict, admin_headers: dict, db
) -> None:
    _close_feedback_period(db)
    labels = []
    for key in ("a", "b"):
        faculty_id = data["faculty"][key]
        email = f"{key if key == 'a' else 'beta'}@test.local" if key == "b" else ALPHA_EMAIL
        assert _mark_departed(client, admin_headers, faculty_id).status_code == 200
        export = _export_faculty(client, admin_headers, faculty_id)
        response = _delete_faculty(
            client, admin_headers, faculty_id, export["export_id"], confirmation=email
        )
        assert response.status_code == 200, response.text
        labels.append(response.json()["former_faculty_label"])

    assert labels == ["Former Faculty Member 001", "Former Faculty Member 002"]
    with db.cursor() as cur:
        cur.execute("SELECT label FROM former_faculty ORDER BY former_faculty_id")
        stored = [row["label"] for row in cur.fetchall()]
    assert stored == labels
    assert _scalar(db, "SELECT COUNT(*)::int FROM faculty") == 1  # pending faculty only
    assert _scalar(db, "SELECT COUNT(*)::int FROM course_offerings WHERE former_faculty_id IS NOT NULL") == 3
    assert _scalar(db, "SELECT COUNT(*)::int FROM course_offerings WHERE faculty_id IS NOT NULL") == 0

    # Reading the same history again yields the same stable label.
    detail = client.get("/api/admin/lifecycle/history", headers=admin_headers).json()
    assert {entry["entity_id"] for entry in detail["items"]} == set(labels)


def test_faculty_deletion_blocks_open_feedback_period_offering(
    client: TestClient, data: dict, admin_headers: dict, db
) -> None:
    faculty_id = data["faculty"]["a"]
    generated = _generate_report(client, admin_headers, faculty_id)
    assert generated.status_code == 200, generated.text
    report_id = generated.json()["report_id"]
    assert _mark_departed(client, admin_headers, faculty_id).status_code == 200
    export = _export_faculty(client, admin_headers, faculty_id)

    impact = client.get(
        f"/api/admin/lifecycle/faculty/{faculty_id}/impact", headers=admin_headers
    )
    assert impact.status_code == 200, impact.text
    assert impact.json()["can_delete"] is False
    assert {blocker["code"] for blocker in impact.json()["blockers"]} == {
        "open_feedback_period"
    }
    assert len(impact.json()["open_period_offerings"]) == 2

    response = _delete_faculty(
        client, admin_headers, faculty_id, export["export_id"], confirmation=ALPHA_EMAIL
    )
    assert response.status_code == 409
    assert "currently open" in response.json()["detail"]

    assert _scalar(db, "SELECT COUNT(*)::int FROM faculty WHERE faculty_id = %s", (faculty_id,)) == 1
    assert (
        _scalar(
            db,
            "SELECT COUNT(*)::int FROM course_offerings WHERE faculty_id = %s",
            (faculty_id,),
        )
        == 2
    )
    with db.cursor() as cur:
        cur.execute(
            "SELECT faculty_id, former_faculty_id, snapshot FROM faculty_performance_reports WHERE report_id = %s",
            (report_id,),
        )
        report = cur.fetchone()
    assert report["faculty_id"] == faculty_id
    assert report["former_faculty_id"] is None
    assert report["snapshot"]["faculty"]["email"] == ALPHA_EMAIL


def test_faculty_open_period_blocker_covers_multiple_offerings_and_academic_periods(
    client: TestClient, data: dict, admin_headers: dict, db
) -> None:
    faculty_id = data["faculty"]["a"]
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO course_offerings
                (academic_year, semester_number, subject_code, faculty_id, section)
            VALUES ('2027-28', 5, 'CS501', %s, 'A')
            """,
            (faculty_id,),
        )
    db.commit()
    assert _mark_departed(client, admin_headers, faculty_id).status_code == 200

    # The 2027-28 semester 5 period is closed in the fixture, so only the two
    # 2026-27 offerings block deletion.
    impact = client.get(
        f"/api/admin/lifecycle/faculty/{faculty_id}/impact", headers=admin_headers
    )
    assert impact.status_code == 200, impact.text
    body = impact.json()
    assert body["can_delete"] is False
    blocker = next(
        item for item in body["blockers"] if item["code"] == "open_feedback_period"
    )
    assert "2026-27 semester 5 CS501 section A" in blocker["message"]
    assert "2026-27 semester 5 CS503 section A" in blocker["message"]
    assert "2027-28" not in blocker["message"]
    assert [
        (row["academic_year"], row["semester_number"], row["subject_code"])
        for row in body["open_period_offerings"]
    ] == [("2026-27", 5, "CS501"), ("2026-27", 5, "CS503")]

    # Open the 2027-28 semester 5 period: both academic periods now block and
    # the preview explains every open offering.
    with db.cursor() as cur:
        cur.execute(
            """
            UPDATE feedback_periods
            SET start_date = CURRENT_TIMESTAMP - INTERVAL '1 day',
                end_date = CURRENT_TIMESTAMP + INTERVAL '7 days'
            WHERE academic_year = '2027-28' AND semester_number = 5
            """
        )
    db.commit()
    both = client.get(
        f"/api/admin/lifecycle/faculty/{faculty_id}/impact", headers=admin_headers
    ).json()
    assert both["can_delete"] is False
    blocker = next(
        item for item in both["blockers"] if item["code"] == "open_feedback_period"
    )
    assert "2027-28 semester 5 CS501 section A" in blocker["message"]
    assert [
        (row["academic_year"], row["semester_number"], row["subject_code"])
        for row in both["open_period_offerings"]
    ] == [
        ("2026-27", 5, "CS501"),
        ("2026-27", 5, "CS503"),
        ("2027-28", 5, "CS501"),
    ]

    # Closing only one academic period still leaves deletion blocked by the other.
    _close_feedback_period(db, year="2026-27", semester=5)
    partial = client.get(
        f"/api/admin/lifecycle/faculty/{faculty_id}/impact", headers=admin_headers
    ).json()
    assert partial["can_delete"] is False
    assert {item["code"] for item in partial["blockers"]} == {"open_feedback_period"}
    assert [
        (row["academic_year"], row["subject_code"])
        for row in partial["open_period_offerings"]
    ] == [("2027-28", "CS501")]

    _close_feedback_period(db, year="2027-28", semester=5)
    ready = client.get(
        f"/api/admin/lifecycle/faculty/{faculty_id}/impact", headers=admin_headers
    ).json()
    assert ready["can_delete"] is True
    assert ready["blockers"] == []
    assert ready["open_period_offerings"] == []

    export = _export_faculty(client, admin_headers, faculty_id)
    deleted = _delete_faculty(
        client, admin_headers, faculty_id, export["export_id"]
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["preserved"]["offerings"] == 3
    assert _scalar(
        db,
        "SELECT COUNT(*)::int FROM course_offerings WHERE faculty_id = %s",
        (faculty_id,),
    ) == 0
    assert _scalar(
        db,
        "SELECT COUNT(*)::int FROM course_offerings WHERE former_faculty_id = %s",
        (deleted.json()["former_faculty_id"],),
    ) == 3


def test_faculty_report_snapshots_are_scrubbed_and_malformed_reports_are_safe(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    student_headers: dict,
    db,
) -> None:
    faculty_id = data["faculty"]["a"]
    comment = "Clear examples and a well paced semester."
    submit_feedback(client, data, student_headers, offering_key="a", score=5, comment=comment)
    generated = _generate_report(client, admin_headers, faculty_id)
    assert generated.status_code == 200, generated.text
    report_id = generated.json()["report_id"]

    snapshot = generated.json()["snapshot"]
    snapshot["faculty"]["department_id"] = data["department_id"]
    snapshot["faculty"]["department"] = "Computer Science and Engineering"
    snapshot["top_level_secret"] = ALPHA_EMAIL
    for item in snapshot["comments"]:
        item["student_id"] = data["student_id"]
        item["student_name"] = STUDENT_NAME

    with db.cursor() as cur:
        cur.execute(
            "UPDATE faculty_performance_reports SET snapshot = %s::jsonb WHERE report_id = %s",
            (json.dumps(snapshot), report_id),
        )
        malformed_reports: list[int] = []
        for year, section, raw_snapshot in (
            ("2026-27", "A", "null"),
            ("2026-27", "B", '["broken"]'),
            ("2027-28", None, '"broken"'),
        ):
            cur.execute(
                """
                INSERT INTO faculty_performance_reports
                    (faculty_id, academic_year, semester_number, section, status, snapshot)
                VALUES (%s, %s, 5, %s, 'generated', %s::jsonb)
                RETURNING report_id
                """,
                (faculty_id, year, section, raw_snapshot),
            )
            malformed_reports.append(cur.fetchone()["report_id"])
    db.commit()

    _close_feedback_period(db)
    assert _mark_departed(client, admin_headers, faculty_id).status_code == 200
    export = _export_faculty(client, admin_headers, faculty_id)
    response = _delete_faculty(
        client, admin_headers, faculty_id, export["export_id"], confirmation=ALPHA_EMAIL
    )
    assert response.status_code == 200, response.text
    former_id = response.json()["former_faculty_id"]
    label = response.json()["former_faculty_label"]

    with db.cursor() as cur:
        cur.execute(
            """
            SELECT report_id, faculty_id, former_faculty_id, academic_year,
                   semester_number, section, snapshot
            FROM faculty_performance_reports
            WHERE former_faculty_id = %s
            ORDER BY report_id
            """,
            (former_id,),
        )
        reports = list(cur.fetchall())
    assert len(reports) == 4
    assert {row["report_id"] for row in reports} == {report_id, *malformed_reports}
    for row in reports:
        assert row["faculty_id"] is None
        stored = row["snapshot"]
        assert isinstance(stored, dict)
        assert stored["faculty"] == {
            "name": label,
            "former_faculty_label": label,
        }
        assert stored["academic_year"] == row["academic_year"]
        assert stored["semester_number"] == row["semester_number"]
        serialized = json.dumps(stored)
        for forbidden in (
            ALPHA_NAME,
            ALPHA_EMAIL,
            STUDENT_NAME,
            data["student_id"],
            "Computer Science and Engineering",
            "department_id",
            "top_level_secret",
            "submitted_at",
            "student_id",
            "student_name",
            "broken",
        ):
            assert forbidden not in serialized, (forbidden, serialized)
        assert '"department":' not in serialized
        assert "verbatim comments" in stored["privacy_notice"]

    generated_row = next(row for row in reports if row["report_id"] == report_id)
    assert generated_row["snapshot"]["overall"]["response_count"] == 1
    assert [item["comment"] for item in generated_row["snapshot"]["comments"]] == [comment]
    for item in generated_row["snapshot"]["comments"]:
        assert set(item) == {"subject_code", "subject_name", "comment", "sentiment"}

    for malformed_id in malformed_reports:
        malformed_row = next(row for row in reports if row["report_id"] == malformed_id)
        assert malformed_row["snapshot"]["comments"] == []
        detail = client.get(
            f"/api/reports/admin/faculty-performance/{malformed_id}", headers=admin_headers
        )
        assert detail.status_code == 200, detail.text
        assert detail.json()["is_former"] is True
        assert isinstance(detail.json()["snapshot"], dict)
        pdf = client.get(
            f"/api/reports/admin/faculty-performance/{malformed_id}/pdf", headers=admin_headers
        )
        assert pdf.status_code == 200, pdf.text
        assert pdf.content.startswith(b"%PDF")


def test_comments_with_deleted_identifiers_are_preserved_per_policy(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    student_headers: dict,
    db,
) -> None:
    student_id = data["student_id"]
    faculty_id = data["faculty"]["a"]
    comment = (
        f"{ALPHA_NAME} ({ALPHA_EMAIL}) taught {STUDENT_NAME} ({student_id}); "
        "contact student.recovery@example.test."
    )
    with db.cursor() as cur:
        cur.execute(
            "UPDATE students SET recovery_email = %s WHERE student_id = %s",
            ("student.recovery@example.test", student_id),
        )
    db.commit()
    submit_feedback(client, data, student_headers, offering_key="a", score=4, comment=comment)
    generated = _generate_report(client, admin_headers, faculty_id)
    assert generated.status_code == 200, generated.text
    report_id = generated.json()["report_id"]

    assert _mark_graduated(client, admin_headers, student_id).status_code == 200
    student_export = _export_student(client, admin_headers, student_id)
    assert _delete_student(
        client, admin_headers, student_id, student_export["export_id"]
    ).status_code == 200

    _close_feedback_period(db)
    assert _mark_departed(client, admin_headers, faculty_id).status_code == 200
    faculty_export = _export_faculty(client, admin_headers, faculty_id)
    assert _delete_faculty(
        client,
        admin_headers,
        faculty_id,
        faculty_export["export_id"],
        confirmation=ALPHA_EMAIL,
    ).status_code == 200

    assert _scalar(db, "SELECT COUNT(*)::int FROM feedback WHERE comment = %s", (comment,)) == 1
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT fb.comment, fb.student_id, fpr.snapshot
            FROM feedback fb
            JOIN faculty_performance_reports fpr ON fpr.report_id = %s
            WHERE fb.comment = %s
            """,
            (report_id, comment),
        )
        row = cur.fetchone()
    assert row["student_id"] is None
    assert row["comment"] == comment
    assert [item["comment"] for item in row["snapshot"]["comments"]] == [comment]
    assert "submitted_at" not in row["snapshot"]["comments"][0]


def test_student_audit_scrub_uses_structured_ids_and_preserves_short_name_unrelated_rows(
    client: TestClient, data: dict, admin_headers: dict, db
) -> None:
    student_id = data["student_id"]
    with db.cursor() as cur:
        cur.execute(
            "UPDATE students SET name = %s, recovery_email = %s WHERE student_id = %s",
            ("Al", "student.recovery@example.test", student_id),
        )
    db.commit()
    unrelated_id = _insert_audit_row(
        db,
        action="department.note",
        details={"note": "Final approval for lab rooms"},
    )
    structured_id = _insert_audit_row(
        db,
        actor_role="admin",
        actor_id=str(data["admin_id"]),
        action="student_enrollment.remove",
        entity_type="student_enrollment",
        entity_id="999",
        details={"student_id": student_id, "subject_code": "CS501"},
    )
    actor_row = _insert_audit_row(
        db,
        actor_role="student",
        actor_id=student_id,
        action="student.session",
        entity_type="student_session",
        entity_id="999",
    )
    entity_row = _insert_audit_row(
        db,
        action="student.create",
        entity_type="student",
        entity_id=student_id,
    )
    usn_row = _insert_audit_row(
        db,
        action="student_enrollment.bulk",
        details={"usn": student_id.lower(), "count": 1},
    )
    recovery_row = _insert_audit_row(
        db,
        action="student_recovery.request",
        details={"recovery_email": "STUDENT.RECOVERY@EXAMPLE.TEST"},
    )
    assert _mark_graduated(client, admin_headers, student_id).status_code == 200
    export = _export_student(client, admin_headers, student_id)
    response = _delete_student(
        client,
        admin_headers,
        student_id,
        export["export_id"],
        reason="AL left; Student Al (4ub26cs001) mail student.recovery@example.test.",
    )
    assert response.status_code == 200, response.text

    assert _scalar(db, "SELECT COUNT(*)::int FROM audit_logs WHERE log_id = %s", (unrelated_id,)) == 1
    for removed_id in (structured_id, actor_row, entity_row, usn_row, recovery_row):
        assert _scalar(db, "SELECT COUNT(*)::int FROM audit_logs WHERE log_id = %s", (removed_id,)) == 0
    with db.cursor() as cur:
        cur.execute("SELECT details FROM audit_logs WHERE action = 'student.delete'")
        deletion_audit = cur.fetchone()
    reason = deletion_audit["details"]["reason"]
    assert "[redacted]" in reason
    assert "4ub26cs001" not in reason.lower()
    assert "student.recovery@example.test" not in reason.lower()
    assert "al" not in reason.lower()


def test_faculty_audit_scrub_uses_structured_ids_and_preserves_short_name_unrelated_rows(
    client: TestClient, data: dict, admin_headers: dict, db
) -> None:
    faculty_id = data["faculty"]["a"]
    with db.cursor() as cur:
        cur.execute(
            "UPDATE faculty SET name = %s WHERE faculty_id = %s",
            ("Li", faculty_id),
        )
    db.commit()
    unrelated_id = _insert_audit_row(
        db,
        action="department.note",
        details={"note": "Unrelated link update for department"},
    )
    structured_id = _insert_audit_row(
        db,
        actor_role="admin",
        actor_id=str(data["admin_id"]),
        action="faculty_selection.admin_remove",
        entity_type="faculty_selection",
        entity_id="999",
        details={"faculty_id": faculty_id, "subject_code": "CS501"},
    )
    actor_row = _insert_audit_row(
        db,
        actor_role="faculty",
        actor_id=str(faculty_id),
        action="faculty_selection.create",
        entity_type="faculty_selection",
        entity_id="998",
    )
    entity_row = _insert_audit_row(
        db,
        action="faculty.status_update",
        entity_type="faculty",
        entity_id=str(faculty_id),
    )
    email_row = _insert_audit_row(
        db,
        action="faculty.create",
        entity_type="faculty",
        entity_id=str(faculty_id + 100),
        details={"email": ALPHA_EMAIL.upper()},
    )
    _close_feedback_period(db)
    assert _mark_departed(client, admin_headers, faculty_id).status_code == 200
    export = _export_faculty(client, admin_headers, faculty_id)
    response = _delete_faculty(
        client,
        admin_headers,
        faculty_id,
        export["export_id"],
        confirmation=ALPHA_EMAIL,
        reason=f"li ({ALPHA_EMAIL}) left (faculty {faculty_id}).",
    )
    assert response.status_code == 200, response.text

    assert _scalar(db, "SELECT COUNT(*)::int FROM audit_logs WHERE log_id = %s", (unrelated_id,)) == 1
    for removed_id in (structured_id, actor_row, entity_row, email_row):
        assert _scalar(db, "SELECT COUNT(*)::int FROM audit_logs WHERE log_id = %s", (removed_id,)) == 0
    with db.cursor() as cur:
        cur.execute("SELECT details FROM audit_logs WHERE action = 'faculty.delete'")
        deletion_audit = cur.fetchone()
    reason = deletion_audit["details"]["reason"]
    assert "[redacted]" in reason
    assert "alpha@test.local" not in reason.lower()
    assert "li" not in reason.lower()


def test_empty_recovery_email_does_not_delete_unrelated_audit_rows(
    client: TestClient, data: dict, admin_headers: dict, db
) -> None:
    student_id = data["student_id"]
    with db.cursor() as cur:
        cur.execute(
            "UPDATE students SET recovery_email = '' WHERE student_id = %s",
            (student_id,),
        )
    db.commit()
    unrelated_id = _insert_audit_row(
        db,
        action="department.note",
        details={"note": "Keep this unrelated audit row"},
    )
    assert _mark_graduated(client, admin_headers, student_id).status_code == 200
    export = _export_student(client, admin_headers, student_id)
    response = _delete_student(
        client,
        admin_headers,
        student_id,
        export["export_id"],
        reason="Student left the college.",
    )
    assert response.status_code == 200, response.text
    assert _scalar(db, "SELECT COUNT(*)::int FROM audit_logs WHERE log_id = %s", (unrelated_id,)) == 1
    with db.cursor() as cur:
        cur.execute("SELECT details FROM audit_logs WHERE action = 'student.delete'")
        deletion_audit = cur.fetchone()
    assert deletion_audit["details"]["reason"] == "Student left the college."


def test_redact_handles_short_names_whitespace_and_empty_values() -> None:
    from app.services.lifecycle_service import _redact

    assert _redact("A left the college.", ["A"]) == "[redacted] left the college."
    assert _redact("Dr Faculty   Alpha left.", ["Faculty Alpha"]) == "Dr [redacted] left."
    assert _redact("No identifiers here.", ["", None, "   "]) == "No identifiers here."
    assert _redact("al PHONE", ["AL"]) == "[redacted] PHONE"
    assert (
        _redact("Mail ALPHA@TEST.LOCAL; id 1.", ["alpha@test.local", "1"])
        == "Mail [redacted]; id [redacted]."
    )


def test_ownership_constraints_reject_missing_and_double_owners(
    data: dict, db
) -> None:
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO former_faculty (label, department_id) VALUES (%s, %s) RETURNING former_faculty_id",
            ("Former Faculty Member 999", data["department_id"]),
        )
        former_id = cur.fetchone()["former_faculty_id"]
    db.commit()

    with pytest.raises(psycopg.errors.CheckViolation):
        with db.cursor() as cur:
            cur.execute(
                """
                INSERT INTO course_offerings
                    (academic_year, semester_number, subject_code, faculty_id, former_faculty_id, section)
                VALUES ('2026-27', 5, 'CS501', NULL, NULL, 'B')
                """
            )
    db.rollback()

    with pytest.raises(psycopg.errors.CheckViolation):
        with db.cursor() as cur:
            cur.execute(
                """
                INSERT INTO course_offerings
                    (academic_year, semester_number, subject_code, faculty_id, former_faculty_id, section)
                VALUES ('2026-27', 5, 'CS501', %s, %s, 'B')
                """,
                (data["faculty"]["b"], former_id),
            )
    db.rollback()

    with pytest.raises(psycopg.errors.CheckViolation):
        with db.cursor() as cur:
            cur.execute(
                """
                INSERT INTO faculty_performance_reports
                    (faculty_id, former_faculty_id, academic_year, semester_number, section, status, snapshot)
                VALUES (NULL, NULL, '2026-27', 5, NULL, 'generated', '{}'::jsonb)
                """
            )
    db.rollback()

    with pytest.raises(psycopg.errors.CheckViolation):
        with db.cursor() as cur:
            cur.execute(
                """
                INSERT INTO faculty_performance_reports
                    (faculty_id, former_faculty_id, academic_year, semester_number, section, status, snapshot)
                VALUES (%s, %s, '2026-27', 5, NULL, 'generated', '{}'::jsonb)
                """,
                (data["faculty"]["b"], former_id),
            )
    db.rollback()

    # Valid single-owner rows still work, and a referenced former label cannot
    # be deleted directly either.
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO course_offerings
                (academic_year, semester_number, subject_code, faculty_id, former_faculty_id, section)
            VALUES ('2026-27', 5, 'CS501', NULL, %s, 'B')
            """,
            (former_id,),
        )
        cur.execute(
            """
            INSERT INTO faculty_performance_reports
                (faculty_id, former_faculty_id, academic_year, semester_number, section, status, snapshot)
            VALUES (NULL, %s, '2026-27', 5, NULL, 'generated', '{}'::jsonb)
            """,
            (former_id,),
        )
    db.commit()

    with pytest.raises(psycopg.errors.CheckViolation):
        with db.cursor() as cur:
            cur.execute("DELETE FROM former_faculty WHERE former_faculty_id = %s", (former_id,))
    db.rollback()
    assert (
        _scalar(
            db,
            "SELECT COUNT(*)::int FROM course_offerings WHERE former_faculty_id = %s",
            (former_id,),
        )
        == 1
    )


def test_direct_faculty_delete_is_blocked_and_preserves_rows_and_snapshot(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    student_headers: dict,
    db,
) -> None:
    faculty_id = data["faculty"]["a"]
    submit_feedback(client, data, student_headers, offering_key="a", score=5)
    generated = _generate_report(client, admin_headers, faculty_id)
    assert generated.status_code == 200, generated.text
    report_id = generated.json()["report_id"]

    with pytest.raises(psycopg.errors.CheckViolation):
        with db.cursor() as cur:
            cur.execute("DELETE FROM faculty WHERE faculty_id = %s", (faculty_id,))
    db.rollback()

    assert _scalar(db, "SELECT COUNT(*)::int FROM faculty WHERE faculty_id = %s", (faculty_id,)) == 1
    assert (
        _scalar(
            db,
            "SELECT COUNT(*)::int FROM course_offerings WHERE faculty_id = %s AND former_faculty_id IS NULL",
            (faculty_id,),
        )
        == 2
    )
    assert _scalar(db, "SELECT COUNT(*)::int FROM faculty_subject_selections WHERE faculty_id = %s", (faculty_id,)) == 2
    with db.cursor() as cur:
        cur.execute(
            "SELECT faculty_id, former_faculty_id, snapshot FROM faculty_performance_reports WHERE report_id = %s",
            (report_id,),
        )
        report = cur.fetchone()
    assert report["faculty_id"] == faculty_id
    assert report["former_faculty_id"] is None
    assert report["snapshot"]["faculty"]["name"] == ALPHA_NAME
    assert report["snapshot"]["faculty"]["email"] == ALPHA_EMAIL


# ---------------------------------------------------------------------------
# Safety, rollback, legacy records and regressions
# ---------------------------------------------------------------------------


def test_student_deletion_rolls_back_completely_when_audit_write_fails(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    student_headers: dict,
    db,
    monkeypatch,
) -> None:
    student_id = data["student_id"]
    submit_feedback(client, data, student_headers, offering_key="a", score=4)
    _add_enrollment(db, student_id)
    _add_student_token(db, student_id, "c" * 64)
    assert _mark_graduated(client, admin_headers, student_id).status_code == 200
    export = _export_student(client, admin_headers, student_id)

    from app.services import lifecycle_service

    def explode(*args, **kwargs):
        raise RuntimeError("simulated audit failure")

    monkeypatch.setattr(lifecycle_service, "write_audit", explode)

    with pytest.raises(RuntimeError):
        _delete_student(
            client, admin_headers, student_id, export["export_id"],
            reason=f"{STUDENT_NAME} graduated.",
        )

    with db.cursor() as cur:
        cur.execute(
            "SELECT student_id, name, recovery_email, graduated_at FROM students WHERE student_id = %s",
            (student_id,),
        )
        student = cur.fetchone()
        cur.execute("SELECT student_id, comment FROM feedback")
        feedback = list(cur.fetchall())
        cur.execute("SELECT COUNT(*)::int AS total FROM student_enrollments WHERE student_id = %s", (student_id,))
        enrollments = cur.fetchone()["total"]
        cur.execute("SELECT COUNT(*)::int AS total FROM password_reset_tokens WHERE student_id = %s", (student_id,))
        tokens = cur.fetchone()["total"]
        cur.execute("SELECT COUNT(*)::int AS total FROM audit_logs WHERE entity_id = %s", (student_id,))
        audit_rows = cur.fetchone()["total"]
    assert student is not None
    assert student["name"] == STUDENT_NAME
    assert student["graduated_at"] is not None
    assert len(feedback) == 1 and feedback[0]["student_id"] == student_id
    assert enrollments == 1
    assert tokens == 1
    assert audit_rows >= 2  # graduation confirmation and export remain


def test_faculty_deletion_rolls_back_completely_when_audit_write_fails(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    student_headers: dict,
    db,
    monkeypatch,
) -> None:
    faculty_id = data["faculty"]["a"]
    submit_feedback(client, data, student_headers, offering_key="a", score=5)
    generated = _generate_report(client, admin_headers, faculty_id)
    report_id = generated.json()["report_id"]
    request_id = _add_subject_request(db, faculty_id, "CS599")
    _add_faculty_token(db, faculty_id, "d" * 64)
    _close_feedback_period(db)
    assert _mark_departed(client, admin_headers, faculty_id).status_code == 200
    export = _export_faculty(client, admin_headers, faculty_id)

    from app.services import lifecycle_service

    def explode(*args, **kwargs):
        raise RuntimeError("simulated audit failure")

    monkeypatch.setattr(lifecycle_service, "write_audit", explode)

    with pytest.raises(RuntimeError):
        _delete_faculty(
            client, admin_headers, faculty_id, export["export_id"],
            confirmation=ALPHA_EMAIL, reason=f"{ALPHA_NAME} left.",
        )

    with db.cursor() as cur:
        cur.execute(
            "SELECT faculty_id, name, email, status, departed_at FROM faculty WHERE faculty_id = %s",
            (faculty_id,),
        )
        faculty = cur.fetchone()
        cur.execute("SELECT COUNT(*)::int AS total FROM former_faculty")
        former_count = cur.fetchone()["total"]
        cur.execute(
            "SELECT COUNT(*)::int AS total FROM course_offerings WHERE faculty_id = %s AND former_faculty_id IS NULL",
            (faculty_id,),
        )
        offerings = cur.fetchone()["total"]
        cur.execute(
            "SELECT faculty_id, former_faculty_id, snapshot FROM faculty_performance_reports WHERE report_id = %s",
            (report_id,),
        )
        report = cur.fetchone()
        cur.execute("SELECT COUNT(*)::int AS total FROM faculty_subject_selections WHERE faculty_id = %s", (faculty_id,))
        selections = cur.fetchone()["total"]
        cur.execute("SELECT COUNT(*)::int AS total FROM subject_requests WHERE request_id = %s AND faculty_id = %s", (request_id, faculty_id))
        requests = cur.fetchone()["total"]
        cur.execute("SELECT COUNT(*)::int AS total FROM password_reset_tokens WHERE faculty_id = %s", (faculty_id,))
        tokens = cur.fetchone()["total"]
    assert faculty is not None
    assert faculty["name"] == ALPHA_NAME
    assert faculty["email"] == ALPHA_EMAIL
    assert faculty["departed_at"] is not None
    assert former_count == 0
    assert offerings == 2
    assert report["faculty_id"] == faculty_id
    assert report["former_faculty_id"] is None
    assert report["snapshot"]["faculty"]["name"] == ALPHA_NAME
    assert report["snapshot"]["faculty"]["email"] == ALPHA_EMAIL
    assert selections == 2
    assert requests == 1
    assert tokens == 1


def test_legacy_deidentified_rows_remain_readable_but_protected(
    client: TestClient, data: dict, admin_headers: dict, db
) -> None:
    legacy_id = "ANONLEGACY001"
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO students
                (student_id, name, department_id, password_hash, is_active, graduated_at,
                 deidentified_at)
            VALUES (%s, 'De-identified student', %s, 'disabled', FALSE, CURRENT_TIMESTAMP,
                    CURRENT_TIMESTAMP)
            """,
            (legacy_id, data["department_id"]),
        )
    db.commit()

    listed = client.get(
        "/api/admin/lifecycle/students/candidates?scope=deidentified", headers=admin_headers
    )
    assert listed.status_code == 200, listed.text
    assert [item["student_id"] for item in listed.json()["items"]] == [legacy_id]

    impact = client.get(
        f"/api/admin/lifecycle/students/{legacy_id}/impact", headers=admin_headers
    )
    assert impact.status_code == 200, impact.text
    assert impact.json()["deidentified_at"] is not None

    revoke = client.request(
        "DELETE",
        f"/api/admin/lifecycle/students/{legacy_id}/graduation",
        headers=admin_headers,
        json={"reason": "Attempt to restore a legacy row."},
    )
    assert revoke.status_code == 409


def test_regressions_registration_login_and_feedback_continue_working(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    student_headers: dict,
    faculty_b_headers: dict,
    db,
) -> None:
    # A new student can register, sign in and submit feedback to an active faculty member.
    new_student_id = "4UB26CS099"
    register_student = client.post(
        "/api/auth/student/register",
        json={
            "student_id": new_student_id,
            "name": "New Student",
            "department_id": data["department_id"],
            "section": "A",
            "password": TEST_PASSWORD,
            "confirm_password": TEST_PASSWORD,
        },
    )
    assert register_student.status_code == 201, register_student.text
    new_login = client.post(
        "/api/auth/student/login",
        json={"student_id": new_student_id, "password": TEST_PASSWORD},
    )
    assert new_login.status_code == 200, new_login.text
    new_headers = {"Authorization": f"Bearer {new_login.json()['access_token']}"}

    active_login = client.post(
        "/api/auth/student/login",
        json={"student_id": data["student_id"], "password": TEST_PASSWORD},
    )
    assert active_login.status_code == 200, active_login.text

    comment = "Active students can still submit feedback normally."
    submit_feedback(client, data, new_headers, offering_key="b", score=4, comment=comment)

    # A new faculty member can register, is pending until approved, then signs in.
    register_faculty = client.post(
        "/api/auth/faculty/register",
        json={
            "name": "New Faculty",
            "email": "new.faculty@test.local",
            "department_id": data["department_id"],
            "password": TEST_PASSWORD,
            "confirm_password": TEST_PASSWORD,
        },
    )
    assert register_faculty.status_code == 201, register_faculty.text
    pending_login = client.post(
        "/api/auth/faculty/login",
        json={"email": "new.faculty@test.local", "password": TEST_PASSWORD},
    )
    assert pending_login.status_code == 403

    new_faculty_id = _scalar(
        db, "SELECT faculty_id FROM faculty WHERE email = %s", ("new.faculty@test.local",)
    )
    approve = client.patch(
        f"/api/admin/faculty/{new_faculty_id}/status",
        headers=admin_headers,
        json={"status": "approved"},
    )
    assert approve.status_code == 200, approve.text
    approved_login = client.post(
        "/api/auth/faculty/login",
        json={"email": "new.faculty@test.local", "password": TEST_PASSWORD},
    )
    assert approved_login.status_code == 200, approved_login.text

    # Active faculty still receive feedback and analytics.
    received = client.get("/api/analytics/faculty/me", headers=faculty_b_headers)
    assert received.status_code == 200, received.text
    body = received.json()
    assert body["overall"]["response_count"] == 1
    assert comment in {row["comment"] for row in body["comments"]}

    # Existing active student submission still works too.
    existing_comment = "Existing active student feedback continues to work."
    submit_feedback(
        client, data, student_headers, offering_key="a", score=5, comment=existing_comment
    )
    active_view = client.get("/api/students/me/dashboard", headers=student_headers)
    assert active_view.status_code == 200, active_view.text
