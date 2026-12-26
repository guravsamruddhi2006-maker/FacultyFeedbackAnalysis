"""Manual permanent student deletion from Administrator -> Student Management.

These tests cover the administrator-only manual deletion workflow that reuses
the shared lifecycle permanent-deletion core. They run only against the
isolated ``faculty_feedback_test`` database created by ``conftest.py``.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from .conftest import TEST_PASSWORD, TEST_PASSWORD_HASH, bearer, submit_feedback

REASON = "Duplicate demonstration account created by mistake."


def _impact(client: TestClient, headers: dict, student_id: str):
    return client.get(f"/api/admin/students/{student_id}/deletion-impact", headers=headers)


def _delete(
    client: TestClient,
    headers: dict,
    student_id: str,
    export_id: str,
    *,
    confirmation: str | None = None,
    reason: str | None = REASON,
):
    body = {
        "export_id": export_id,
        "confirmation": confirmation if confirmation is not None else student_id,
        "acknowledge_history": True,
    }
    if reason is not None:
        body["reason"] = reason
    return client.request(
        "DELETE",
        f"/api/admin/students/{student_id}",
        headers=headers,
        json=body,
    )


def _export(client: TestClient, headers: dict, student_id: str) -> dict:
    response = client.get(
        f"/api/admin/lifecycle/students/{student_id}/export", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _scalar(db, sql: str, params: tuple = ()):
    with db.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    return next(iter(row.values())) if row else None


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


def _add_enrollment(
    db,
    student_id: str,
    *,
    subject: str = "CS501",
    year: str = "2027-28",
    semester: int = 5,
    section: str = "A",
):
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO student_enrollments
                (student_id, subject_code, academic_year, semester_number, section)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (student_id, subject, year, semester, section),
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


# ---------------------------------------------------------------------------
# Authorization
# ---------------------------------------------------------------------------


def test_manual_student_deletion_routes_are_admin_only(
    client: TestClient,
    data: dict,
    student_headers: dict,
    faculty_a_headers: dict,
) -> None:
    student_id = data["student_id"]
    delete_body = {
        "export_id": "0" * 32,
        "confirmation": student_id,
        "reason": REASON,
        "acknowledge_history": True,
    }
    calls = [
        ("GET", f"/api/admin/students/{student_id}/deletion-impact", None),
        ("DELETE", f"/api/admin/students/{student_id}", delete_body),
    ]
    for method, path, body in calls:
        unauthenticated = client.request(method, path, json=body)
        assert unauthenticated.status_code == 401, (method, path, unauthenticated.text)
        as_student = client.request(method, path, headers=student_headers, json=body)
        assert as_student.status_code == 403, (method, path, as_student.text)
        as_faculty = client.request(method, path, headers=faculty_a_headers, json=body)
        assert as_faculty.status_code == 403, (method, path, as_faculty.text)


# ---------------------------------------------------------------------------
# Validation and errors
# ---------------------------------------------------------------------------


def test_manual_deletion_rejects_wrong_confirmation_and_missing_reason(
    client: TestClient, data: dict, admin_headers: dict, db
) -> None:
    student_id = data["student_id"]
    export = _export(client, admin_headers, student_id)

    wrong_confirmation = _delete(
        client,
        admin_headers,
        student_id,
        export["export_id"],
        confirmation="4UB26CS999",
    )
    assert wrong_confirmation.status_code == 400, wrong_confirmation.text
    assert "does not match" in wrong_confirmation.json()["detail"]

    missing_reason = _delete(
        client, admin_headers, student_id, export["export_id"], reason=None
    )
    assert missing_reason.status_code == 422, missing_reason.text

    blank_reason = _delete(
        client, admin_headers, student_id, export["export_id"], reason="     "
    )
    assert blank_reason.status_code == 422, blank_reason.text

    # None of the rejected requests changed anything or wrote a deletion event.
    assert (
        _scalar(db, "SELECT COUNT(*)::int FROM students WHERE student_id = %s", (student_id,))
        == 1
    )
    assert (
        _scalar(db, "SELECT COUNT(*)::int FROM audit_logs WHERE action = 'student.delete'")
        == 0
    )


def test_manual_deletion_returns_404_for_nonexistent_student(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    missing_id = "4UB26CS999"
    impact = _impact(client, admin_headers, missing_id)
    assert impact.status_code == 404, impact.text

    response = _delete(
        client,
        admin_headers,
        missing_id,
        "a" * 32,
        confirmation=missing_id,
    )
    assert response.status_code == 404, response.text


def test_manual_deletion_requires_recent_export_by_same_admin(
    client: TestClient, data: dict, admin_headers: dict, db
) -> None:
    student_id = data["student_id"]
    admin_export = _export(client, admin_headers, student_id)
    second_admin_id = _create_second_admin(db)
    other_headers = bearer(second_admin_id, "admin")

    other_admin = _delete(client, other_headers, student_id, admin_export["export_id"])
    assert other_admin.status_code == 409, other_admin.text
    assert "this administrator account" in other_admin.json()["detail"]

    unknown_export = _delete(client, admin_headers, student_id, "b" * 32)
    assert unknown_export.status_code == 409, unknown_export.text
    assert "export" in unknown_export.json()["detail"].lower()

    assert (
        _scalar(db, "SELECT COUNT(*)::int FROM students WHERE student_id = %s", (student_id,))
        == 1
    )
    assert (
        _scalar(db, "SELECT COUNT(*)::int FROM audit_logs WHERE action = 'student.delete'")
        == 0
    )


def test_manual_deletion_blocks_student_on_open_feedback_period_roster(
    client: TestClient, data: dict, admin_headers: dict, db
) -> None:
    student_id = data["student_id"]
    _add_enrollment(db, student_id, subject="CS501", year="2026-27")

    impact = _impact(client, admin_headers, student_id)
    assert impact.status_code == 200, impact.text
    body = impact.json()
    assert body["can_delete"] is False
    assert {item["code"] for item in body["blockers"]} == {"open_feedback_period"}
    assert body["open_period_enrollments"]

    export = _export(client, admin_headers, student_id)
    response = _delete(client, admin_headers, student_id, export["export_id"])
    assert response.status_code == 409, response.text
    assert "currently open" in response.json()["detail"]

    assert (
        _scalar(db, "SELECT COUNT(*)::int FROM students WHERE student_id = %s", (student_id,))
        == 1
    )
    assert (
        _scalar(
            db,
            "SELECT COUNT(*)::int FROM student_enrollments WHERE student_id = %s",
            (student_id,),
        )
        == 1
    )
    assert (
        _scalar(db, "SELECT COUNT(*)::int FROM audit_logs WHERE action = 'student.delete'")
        == 0
    )


# ---------------------------------------------------------------------------
# Successful manual deletion and historical preservation
# ---------------------------------------------------------------------------


def test_admin_can_delete_eligible_incorrect_active_account_and_preserve_history(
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

    # A closed-period roster row and a reset token are also handled safely.
    _add_enrollment(db, student_id, subject="CS501", year="2027-28")
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO course_offerings
                (academic_year, semester_number, subject_code, faculty_id, section)
            VALUES ('2027-28', 5, 'CS501', %s, 'A')
            """,
            (data["faculty"]["a"],),
        )
        cur.execute(
            "UPDATE students SET recovery_email = %s WHERE student_id = %s",
            ("student.recovery@example.test", student_id),
        )
    db.commit()
    _add_student_token(db, student_id, "a" * 64)
    unrelated_audit_id = _insert_audit_row(
        db,
        action="department.note",
        details={"note": "Keep this unrelated audit row"},
    )

    # The account is active and graduation is not confirmed: it is still
    # eligible for manual deletion intended for incorrect/demo accounts.
    impact = _impact(client, admin_headers, student_id)
    assert impact.status_code == 200, impact.text
    impact_body = impact.json()
    assert impact_body["name"] == "Test Student"
    assert impact_body["department_name"] == "Computer Science and Engineering"
    assert impact_body["section"] == "A"
    assert impact_body["can_delete"] is True
    assert impact_body["blockers"] == []
    assert impact_body["required_confirmation"] == student_id
    assert impact_body["counts"] == {
        "feedback": 2,
        "answers": 2 * len(data["question_ids"]),
        "enrollments": 1,
        "password_reset_tokens": 1,
    }

    export = _export(client, admin_headers, student_id)
    assert {row["comment"] for row in export["feedback"]} == {comment_a, comment_b}

    before_feedback = _scalar(db, "SELECT COUNT(*)::int FROM feedback")
    before_answers = _scalar(db, "SELECT COUNT(*)::int FROM feedback_answer")
    with db.cursor() as cur:
        cur.execute("SELECT * FROM faculty ORDER BY faculty_id")
        before_faculty = list(cur.fetchall())
        cur.execute("SELECT * FROM subjects ORDER BY subject_code")
        before_subjects = list(cur.fetchall())
        cur.execute("SELECT * FROM course_offerings ORDER BY offering_id")
        before_offerings = list(cur.fetchall())
        cur.execute(
            "SELECT * FROM feedback WHERE student_id = %s ORDER BY feedback_id",
            (data["second_student_id"],),
        )
        unrelated_feedback_before = list(cur.fetchall())
        cur.execute(
            """
            SELECT fa.feedback_id, fa.question_id, fa.rating
            FROM feedback_answer fa
            JOIN feedback fb ON fb.feedback_id = fa.feedback_id
            WHERE fb.student_id = %s
            ORDER BY fa.feedback_id, fa.question_id
            """,
            (data["second_student_id"],),
        )
        unrelated_answers_before = list(cur.fetchall())
        cur.execute(
            """
            SELECT fa.feedback_id, fa.question_id, fa.rating
            FROM feedback_answer fa
            JOIN feedback fb ON fb.feedback_id = fa.feedback_id
            WHERE fb.feedback_id IN (%s, %s)
            ORDER BY fa.feedback_id, fa.question_id
            """,
            (first["feedback_id"], second["feedback_id"]),
        )
        deleted_student_answers_before = list(cur.fetchall())
    assert len(unrelated_feedback_before) == 1
    assert len(deleted_student_answers_before) == 2 * len(data["question_ids"])

    response = _delete(
        client,
        admin_headers,
        student_id,
        export["export_id"],
        reason=f"Duplicate demo account for Test Student ({student_id}).",
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted"] is True
    assert body["preserved"] == {
        "feedback": 2,
        "answers": 2 * len(data["question_ids"]),
    }
    assert "permanently deleted" in body["message"].lower()
    assert student_id not in json.dumps(body)

    # Account, roster entries, reset tokens and recovery email are gone.
    assert (
        _scalar(db, "SELECT COUNT(*)::int FROM students WHERE student_id = %s", (student_id,))
        == 0
    )
    assert (
        _scalar(db, "SELECT COUNT(*)::int FROM student_enrollments WHERE student_id = %s", (student_id,))
        == 0
    )
    assert (
        _scalar(db, "SELECT COUNT(*)::int FROM password_reset_tokens WHERE student_id = %s", (student_id,))
        == 0
    )
    assert (
        _scalar(
            db,
            "SELECT COUNT(*)::int FROM students WHERE name = %s OR recovery_email = %s",
            ("Test Student", "student.recovery@example.test"),
        )
        == 0
    )

    # Historical feedback, ratings and subject/offering context remain, but no
    # direct link to the deleted student identity survives.
    assert _scalar(db, "SELECT COUNT(*)::int FROM feedback") == before_feedback
    assert _scalar(db, "SELECT COUNT(*)::int FROM feedback_answer") == before_answers
    assert (
        _scalar(
            db,
            "SELECT COUNT(*)::int FROM feedback WHERE student_id = %s",
            (student_id,),
        )
        == 0
    )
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
    assert {row["feedback_id"] for row in preserved} == {
        first["feedback_id"],
        second["feedback_id"],
    }
    assert all(
        row["ratings"] == [4] * len(data["question_ids"])
        for row in preserved
        if row["subject_code"] == "CS501"
    )
    assert all(
        row["ratings"] == [5] * len(data["question_ids"])
        for row in preserved
        if row["subject_code"] == "CS503"
    )

    # Every rating row of the deleted student is byte-for-byte unchanged, and
    # unrelated faculty, subject, offering and feedback records are untouched.
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT fa.feedback_id, fa.question_id, fa.rating
            FROM feedback_answer fa
            WHERE fa.feedback_id IN (%s, %s)
            ORDER BY fa.feedback_id, fa.question_id
            """,
            (first["feedback_id"], second["feedback_id"]),
        )
        assert list(cur.fetchall()) == deleted_student_answers_before
        cur.execute(
            "SELECT * FROM feedback WHERE student_id = %s ORDER BY feedback_id",
            (data["second_student_id"],),
        )
        assert list(cur.fetchall()) == unrelated_feedback_before
        cur.execute(
            """
            SELECT fa.feedback_id, fa.question_id, fa.rating
            FROM feedback_answer fa
            JOIN feedback fb ON fb.feedback_id = fa.feedback_id
            WHERE fb.student_id = %s
            ORDER BY fa.feedback_id, fa.question_id
            """,
            (data["second_student_id"],),
        )
        assert list(cur.fetchall()) == unrelated_answers_before
        cur.execute("SELECT * FROM faculty ORDER BY faculty_id")
        assert list(cur.fetchall()) == before_faculty
        cur.execute("SELECT * FROM subjects ORDER BY subject_code")
        assert list(cur.fetchall()) == before_subjects
        cur.execute("SELECT * FROM course_offerings ORDER BY offering_id")
        assert list(cur.fetchall()) == before_offerings

    # Anonymous completion history is archived and contains no student link.
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT archived_eligible_count, archived_submitted_count
            FROM completion_history
            WHERE faculty_id = %s AND subject_code = 'CS501'
              AND academic_year = '2027-28' AND semester_number = 5 AND section = 'A'
            """,
            (data["faculty"]["a"],),
        )
        completion = cur.fetchone()
    assert completion["archived_eligible_count"] == 1
    assert completion["archived_submitted_count"] == 0

    # Non-identifying deletion audit exists; unrelated audit history survives;
    # student-bound identifying audit rows are scrubbed per lifecycle policy.
    assert _scalar(db, "SELECT COUNT(*)::int FROM audit_logs WHERE log_id = %s", (unrelated_audit_id,)) == 1
    with db.cursor() as cur:
        cur.execute("SELECT * FROM audit_logs WHERE action = 'student.delete'")
        deletion_audits = list(cur.fetchall())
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
            (
                student_id,
                f"%{student_id}%",
                "%Test Student%",
                "%student.recovery@example.test%",
            ),
        )
        remaining_identifying = cur.fetchone()["total"]
    assert len(deletion_audits) == 1
    audit = deletion_audits[0]
    assert audit["details"]["deletion_source"] == "manual_student_management"
    assert audit["details"]["counts"]["feedback"] == 2
    assert student_id not in json.dumps(audit["details"])
    assert "Test Student" not in json.dumps(audit["details"])
    assert "[redacted]" in audit["details"]["reason"]
    assert remaining_identifying == 0

    # Reporting and analytics still work using the preserved historical feedback.
    analytics = client.get("/api/analytics/admin", headers=admin_headers)
    assert analytics.status_code == 200, analytics.text
    analytics_body = analytics.json()
    assert analytics_body["counts"]["feedback_count"] == before_feedback
    assert analytics_body["counts"]["total_students"] == 1

    faculty_analytics = client.get(
        f"/api/analytics/admin/faculty/{data['faculty']['a']}", headers=admin_headers
    )
    assert faculty_analytics.status_code == 200, faculty_analytics.text
    assert {comment_a, comment_b} <= {
        row["comment"] for row in faculty_analytics.json()["comments"]
    }

    report = client.get("/api/reports/admin?format=csv", headers=admin_headers)
    assert report.status_code == 200, report.text
    assert student_id not in report.text
    assert "Test Student" not in report.text

    # The other student is untouched and can still use the system.
    assert (
        _scalar(
            db,
            "SELECT COUNT(*)::int FROM students WHERE student_id = %s",
            (data["second_student_id"],),
        )
        == 1
    )
    assert (
        client.get("/api/students/me/profile", headers=second_student_headers).status_code
        == 200
    )


def test_manual_deletion_of_empty_account_and_second_delete_conflict(
    client: TestClient, data: dict, admin_headers: dict, db
) -> None:
    student_id = data["student_id"]
    export = _export(client, admin_headers, student_id)
    first = _delete(client, admin_headers, student_id, export["export_id"])
    assert first.status_code == 200, first.text
    assert first.json()["preserved"] == {"feedback": 0, "answers": 0}

    # A concurrent/repeated request cannot delete anything else or write a
    # second audit event; the row lock means the second transaction sees the
    # student is already gone.
    second = _delete(client, admin_headers, student_id, export["export_id"])
    assert second.status_code == 404, second.text
    assert (
        _scalar(db, "SELECT COUNT(*)::int FROM audit_logs WHERE action = 'student.delete'")
        == 1
    )
    assert (
        _scalar(
            db,
            "SELECT COUNT(*)::int FROM students WHERE student_id = %s",
            (data["second_student_id"],),
        )
        == 1
    )


def test_manual_deletion_rolls_back_completely_when_audit_write_fails(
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
    export = _export(client, admin_headers, student_id)

    from app.services import lifecycle_service

    def explode(*args, **kwargs):
        raise RuntimeError("simulated audit failure")

    monkeypatch.setattr(lifecycle_service, "write_audit", explode)

    with pytest.raises(RuntimeError):
        _delete(client, admin_headers, student_id, export["export_id"])

    with db.cursor() as cur:
        cur.execute(
            "SELECT student_id, name FROM students WHERE student_id = %s", (student_id,)
        )
        student = cur.fetchone()
        cur.execute("SELECT student_id FROM feedback")
        feedback = list(cur.fetchall())
        cur.execute(
            "SELECT COUNT(*)::int AS total FROM student_enrollments WHERE student_id = %s",
            (student_id,),
        )
        enrollments = cur.fetchone()["total"]
        cur.execute(
            "SELECT COUNT(*)::int AS total FROM password_reset_tokens WHERE student_id = %s",
            (student_id,),
        )
        tokens = cur.fetchone()["total"]
    assert student is not None and student["name"] == "Test Student"
    assert len(feedback) == 1 and feedback[0]["student_id"] == student_id
    assert enrollments == 1
    assert tokens == 1


def test_manual_deletion_refuses_legacy_phase1_record(
    client: TestClient, data: dict, admin_headers: dict, db
) -> None:
    student_id = data["student_id"]
    with db.cursor() as cur:
        cur.execute(
            "UPDATE students SET deidentified_at = CURRENT_TIMESTAMP, is_active = FALSE WHERE student_id = %s",
            (student_id,),
        )
    db.commit()

    impact = _impact(client, admin_headers, student_id)
    assert impact.status_code == 200, impact.text
    assert impact.json()["can_delete"] is False
    assert {item["code"] for item in impact.json()["blockers"]} == {"legacy_phase1_record"}

    export = _export(client, admin_headers, student_id)
    response = _delete(client, admin_headers, student_id, export["export_id"])
    assert response.status_code == 409, response.text
    assert "legacy" in response.json()["detail"].lower()
    assert (
        _scalar(db, "SELECT COUNT(*)::int FROM students WHERE student_id = %s", (student_id,))
        == 1
    )


def test_existing_archive_restore_still_works_with_manual_delete_routes_present(
    client: TestClient, data: dict, admin_headers: dict, student_headers: dict, db
) -> None:
    student_id = data["student_id"]
    submit_feedback(client, data, student_headers, offering_key="a", score=4)

    archived = client.patch(
        f"/api/admin/students/{student_id}/status",
        headers=admin_headers,
        json={"is_active": False},
    )
    assert archived.status_code == 200, archived.text
    assert archived.json()["is_active"] is False
    assert (
        _scalar(db, "SELECT is_active FROM students WHERE student_id = %s", (student_id,))
        is False
    )
    assert _scalar(db, "SELECT COUNT(*)::int FROM feedback WHERE student_id = %s", (student_id,)) == 1

    restored = client.patch(
        f"/api/admin/students/{student_id}/status",
        headers=admin_headers,
        json={"is_active": True},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["is_active"] is True
    assert (
        _scalar(db, "SELECT is_active FROM students WHERE student_id = %s", (student_id,))
        is True
    )
    assert (
        client.get("/api/students/me/profile", headers=student_headers).status_code == 200
    )
