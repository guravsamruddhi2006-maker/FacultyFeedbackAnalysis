"""Completion tracking, roster authorization and anonymity guarantees."""

from __future__ import annotations

import json

import psycopg
import pytest
from fastapi.testclient import TestClient

from .conftest import ratings, submit_feedback
from .pdf_text import extract_pdf_text

SCOPE = {
    "subject_code": "CS501",
    "academic_year": "2026-27",
    "semester_number": 5,
}


def _enroll(
    db, student_ids: list[str], *, section: str | None = None, **overrides
) -> None:
    scope = {**SCOPE, **overrides}
    with db.transaction():
        with db.cursor() as cur:
            for student_id in student_ids:
                cur.execute(
                    """
                    INSERT INTO student_enrollments
                        (student_id, subject_code, academic_year, semester_number,
                         section)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (
                        student_id,
                        scope["subject_code"],
                        scope["academic_year"],
                        scope["semester_number"],
                        section,
                    ),
                )


def _completion(client: TestClient, headers: dict, **overrides):
    return client.get(
        "/api/faculty/me/completion",
        headers=headers,
        params={**SCOPE, **overrides},
    )


def test_completion_without_roster_is_explicitly_unavailable(
    client: TestClient, data: dict, faculty_a_headers: dict
) -> None:
    response = _completion(client, faculty_a_headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["roster_available"] is False
    assert body["eligible_count"] == 0
    assert body["submitted_count"] == 0
    assert body["pending_count"] == 0
    assert body["pending_students"] == []
    assert "never reveals" in body["privacy_notice"]


def _close_period(db, **overrides) -> None:
    scope = {**SCOPE, **overrides}
    with db.cursor() as cur:
        cur.execute(
            """
            UPDATE feedback_periods
            SET start_date = CURRENT_TIMESTAMP - INTERVAL '20 days',
                end_date = CURRENT_TIMESTAMP - INTERVAL '10 days'
            WHERE academic_year = %s AND semester_number = %s
            """,
            (scope["academic_year"], scope["semester_number"]),
        )
    db.commit()


def _mark_graduated(client: TestClient, headers: dict, student_id: str):
    return client.post(
        f"/api/admin/lifecycle/students/{student_id}/graduation",
        headers=headers,
        json={"reason": "Completed degree requirements and graduated."},
    )


def _export_student(client: TestClient, headers: dict, student_id: str) -> dict:
    response = client.get(
        f"/api/admin/lifecycle/students/{student_id}/export", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _delete_student(client: TestClient, headers: dict, student_id: str, export_id: str):
    return client.request(
        "DELETE",
        f"/api/admin/lifecycle/students/{student_id}",
        headers=headers,
        json={
            "export_id": export_id,
            "confirmation": student_id,
            "reason": "Graduated student account cleanup after results publication.",
            "acknowledge_history": True,
        },
    )


def test_deleting_a_submitted_student_preserves_historical_completion_statistics(
    client: TestClient,
    db,
    data: dict,
    admin_headers: dict,
    faculty_a_headers: dict,
    student_headers: dict,
) -> None:
    first_id = data["student_id"]
    second_id = data["second_student_id"]
    _enroll(db, [first_id, second_id])
    submit_feedback(client, data, student_headers, offering_key="a", score=5)

    before = _completion(client, faculty_a_headers).json()
    assert before["eligible_count"] == 2
    assert before["submitted_count"] == 1
    assert before["pending_count"] == 1
    assert before["completion_percentage"] == 50.0

    _close_period(db)
    assert _mark_graduated(client, admin_headers, first_id).status_code == 200
    export = _export_student(client, admin_headers, first_id)
    deleted = _delete_student(client, admin_headers, first_id, export["export_id"])
    assert deleted.status_code == 200, deleted.text

    after = _completion(client, faculty_a_headers).json()
    assert after["eligible_count"] == before["eligible_count"] == 2
    assert after["submitted_count"] == before["submitted_count"] == 1
    assert after["pending_count"] == 1
    assert after["completion_percentage"] == before["completion_percentage"] == 50.0
    assert [row["student_id"] for row in after["pending_students"]] == [second_id]
    assert first_id not in json.dumps(after)

    # Only anonymous aggregate counts were archived; no student identity column
    # or row link exists, while feedback remains detached but intact.
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT column_name FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'completion_history'
            """
        )
        columns = {row["column_name"] for row in cur.fetchall()}
        cur.execute(
            """
            SELECT history_id, archived_eligible_count, archived_submitted_count
            FROM completion_history
            """
        )
        archived = list(cur.fetchall())
    assert "student_id" not in columns
    assert "student_usn" not in columns
    assert len(archived) >= 1
    assert any(
        row["archived_eligible_count"] == 1 and row["archived_submitted_count"] == 1
        for row in archived
    )
    assert _scalar(db, "SELECT COUNT(*)::int FROM feedback WHERE student_id IS NULL") == 1


def test_deleting_a_non_submitting_student_preserves_historical_completion_statistics(
    client: TestClient,
    db,
    data: dict,
    admin_headers: dict,
    faculty_a_headers: dict,
    student_headers: dict,
) -> None:
    first_id = data["student_id"]
    second_id = data["second_student_id"]
    _enroll(db, [first_id, second_id])
    submit_feedback(client, data, student_headers, offering_key="a", score=4)

    before = _completion(client, faculty_a_headers).json()
    assert before["eligible_count"] == 2
    assert before["submitted_count"] == 1
    assert before["pending_count"] == 1
    assert before["pending_students"][0]["student_id"] == second_id
    assert before["completion_percentage"] == 50.0

    _close_period(db)
    assert _mark_graduated(client, admin_headers, second_id).status_code == 200
    export = _export_student(client, admin_headers, second_id)
    deleted = _delete_student(client, admin_headers, second_id, export["export_id"])
    assert deleted.status_code == 200, deleted.text

    after = _completion(client, faculty_a_headers).json()
    assert after["eligible_count"] == 2
    assert after["submitted_count"] == 1
    assert after["pending_count"] == 0
    assert after["pending_students"] == []
    assert after["completion_percentage"] == 50.0
    assert second_id not in json.dumps(after)


def _mark_departed(client: TestClient, headers: dict, faculty_id: int):
    return client.post(
        f"/api/admin/lifecycle/faculty/{faculty_id}/departure",
        headers=headers,
        json={"reason": "Left the college at the end of the academic year."},
    )


def _export_faculty(client: TestClient, headers: dict, faculty_id: int) -> dict:
    response = client.get(
        f"/api/admin/lifecycle/faculty/{faculty_id}/export", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _delete_faculty(
    client: TestClient, headers: dict, faculty_id: int, export_id: str
):
    return client.request(
        "DELETE",
        f"/api/admin/lifecycle/faculty/{faculty_id}",
        headers=headers,
        json={
            "export_id": export_id,
            "confirmation": "alpha@test.local",
            "reason": "Faculty member departed and the account was permanently deleted.",
            "acknowledge_history": True,
        },
    )


def test_completion_history_survives_student_then_faculty_deletion_without_identity(
    client: TestClient,
    db,
    data: dict,
    admin_headers: dict,
    faculty_a_headers: dict,
    student_headers: dict,
) -> None:
    """Student deletion followed by faculty deletion preserves full history.

    The archived totals must keep subject/year/semester/section context, retain
    no student identity, contain no deleted faculty identity (only the stable
    former-faculty label) and keep the historical completion percentage exact.
    """
    first_id = data["student_id"]
    second_id = data["second_student_id"]
    faculty_id = data["faculty"]["a"]
    alpha_name = "Faculty Alpha"
    alpha_email = "alpha@test.local"

    _enroll(db, [first_id, second_id], section="A")
    # Student one submits; student two does not. Deleting the non-submitting
    # student first forces the later faculty-deletion snapshot to count the
    # remaining live submission correctly on top of the archived totals.
    submit_feedback(client, data, student_headers, offering_key="a", score=5)

    before = _completion(client, faculty_a_headers, section="A").json()
    assert before["eligible_count"] == 2
    assert before["submitted_count"] == 1
    assert before["pending_count"] == 1
    assert before["completion_percentage"] == 50.0

    # Delete one student: past completion percentages must not change.
    _close_period(db)
    assert _mark_graduated(client, admin_headers, second_id).status_code == 200
    student_export = _export_student(client, admin_headers, second_id)
    student_deleted = _delete_student(
        client, admin_headers, second_id, student_export["export_id"]
    )
    assert student_deleted.status_code == 200, student_deleted.text

    after_student = _completion(client, faculty_a_headers, section="A").json()
    assert after_student["eligible_count"] == 2
    assert after_student["submitted_count"] == 1
    assert after_student["completion_percentage"] == 50.0

    # The faculty export includes the anonymous archive but no other student's
    # identity; it is the recovery copy before the faculty account is removed.
    faculty_export = _export_faculty(client, admin_headers, faculty_id)
    assert faculty_export["entity"]["email"] == alpha_email
    assert {
        "subject_code",
        "academic_year",
        "semester_number",
        "section",
        "archived_eligible_count",
        "archived_submitted_count",
    } <= set(faculty_export["completion_history"][0])
    export_text = json.dumps(faculty_export)
    assert first_id not in export_text
    assert second_id not in export_text
    assert "Test Student" not in export_text
    assert "Second Student" not in export_text

    assert _mark_departed(client, admin_headers, faculty_id).status_code == 200
    faculty_deleted = _delete_faculty(
        client, admin_headers, faculty_id, faculty_export["export_id"]
    )
    assert faculty_deleted.status_code == 200, faculty_deleted.text
    result = faculty_deleted.json()
    former_id = result["former_faculty_id"]
    label = result["former_faculty_label"]
    assert label == "Former Faculty Member 001"
    assert alpha_name not in json.dumps(result)
    assert alpha_email not in json.dumps(result)

    # The archive rows survive under the former-faculty label, with full
    # historical counts (student archive + remaining live roster snapshot).
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT faculty_id, former_faculty_id, subject_code, academic_year,
                   semester_number, section, archived_eligible_count,
                   archived_submitted_count
            FROM completion_history
            WHERE subject_code = 'CS501'
              AND academic_year = '2026-27'
              AND semester_number = 5
            ORDER BY section NULLS FIRST
            """
        )
        archived = list(cur.fetchall())
    assert len(archived) >= 2  # combined view + section A
    assert all(row["faculty_id"] is None for row in archived)
    assert all(row["former_faculty_id"] == former_id for row in archived)
    assert {row["section"] for row in archived} == {None, "A"}
    for row in archived:
        assert row["archived_eligible_count"] == 2
        assert row["archived_submitted_count"] == 1
        percentage = round(
            (row["archived_submitted_count"] / row["archived_eligible_count"]) * 100,
            1,
        )
        assert percentage == 50.0

    # completion_history still has no student identifier columns.
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT column_name FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'completion_history'
            """
        )
        columns = {row["column_name"] for row in cur.fetchall()}
    assert not any(
        "student" in column or column in {"student_usn", "usn", "name", "email"}
        for column in columns
    )

    # Former-faculty admin detail exposes the preserved completion history
    # without leaking deleted faculty or student identity.
    detail = client.get(
        f"/api/analytics/admin/former-faculty/{former_id}", headers=admin_headers
    )
    assert detail.status_code == 200, detail.text
    assert alpha_name not in detail.text
    assert alpha_email not in detail.text
    assert first_id not in detail.text
    assert second_id not in detail.text
    completion_history = detail.json()["completion_history"]
    scoped = next(
        row
        for row in completion_history
        if row["subject_code"] == "CS501" and row["section"] == "A"
    )
    assert scoped == {
        "subject_code": "CS501",
        "academic_year": "2026-27",
        "semester_number": 5,
        "section": "A",
        "eligible_count": 2,
        "submitted_count": 1,
        "completion_percentage": 50.0,
    }

    # A direct SQL faculty delete must fail loudly instead of silently dropping
    # completion history. Use the second faculty member with a seeded archive.
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO completion_history
                (faculty_id, subject_code, academic_year, semester_number,
                 section, archived_eligible_count, archived_submitted_count)
            VALUES (%s, 'CS502', '2026-27', 5, 'A', 3, 2)
            """,
            (data["faculty"]["b"],),
        )
    db.commit()
    with db.cursor() as cur:
        with pytest.raises(psycopg.errors.CheckViolation):
            cur.execute(
                "DELETE FROM faculty WHERE faculty_id = %s",
                (data["faculty"]["b"],),
            )
    db.rollback()
    assert (
        _scalar(
            db,
            "SELECT COUNT(*)::int FROM completion_history WHERE faculty_id = %s",
            (data["faculty"]["b"],),
        )
        == 1
    )
    assert (
        _scalar(
            db,
            "SELECT COUNT(*)::int FROM faculty WHERE faculty_id = %s",
            (data["faculty"]["b"],),
        )
        == 1
    )


def _scalar(db, sql: str, params: tuple = ()):
    with db.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    return next(iter(row.values())) if row else None


def test_completion_counts_only_verified_roster_and_keeps_feedback_anonymous(
    client: TestClient,
    db,
    data: dict,
    faculty_a_headers: dict,
    student_headers: dict,
) -> None:
    _enroll(db, [data["student_id"], data["second_student_id"]])
    submit_feedback(
        client,
        data,
        student_headers,
        offering_key="a",
        score=5,
        comment="The private comment must never appear in a completion response.",
    )

    response = _completion(client, faculty_a_headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["roster_available"] is True
    assert body["eligible_count"] == 2
    assert body["submitted_count"] == 1
    assert body["pending_count"] == 1
    assert body["completion_percentage"] == 50.0
    assert [row["student_id"] for row in body["pending_students"]] == [data["second_student_id"]]
    assert body["pending_students"][0]["name"] == "Second Student"
    assert (
        body["pending_students"][0]["department_name"]
        == "Computer Science and Engineering"
    )
    # The response must not leak the submitted student, feedback content or IDs.
    assert data["student_id"] not in response.text
    assert "private comment" not in response.text
    assert "feedback_id" not in response.text
    assert "comment" not in body


def test_feedback_from_students_outside_the_roster_is_rejected(
    client: TestClient,
    db,
    data: dict,
    faculty_a_headers: dict,
    student_headers: dict,
) -> None:
    _enroll(db, [data["second_student_id"]])
    response = client.post(
        "/api/students/me/feedback",
        headers=student_headers,
        json={
            "offering_id": data["offerings"]["a"],
            "ratings": ratings(data, 5),
            "comment": "This student is not on the verified roster.",
        },
    )
    assert response.status_code == 403, response.text
    assert "verified class roster" in response.json()["detail"]

    body = _completion(client, faculty_a_headers).json()

    assert body["eligible_count"] == 1
    assert body["submitted_count"] == 0
    assert body["pending_count"] == 1
    assert body["completion_percentage"] == 0.0
    assert body["pending_students"][0]["student_id"] == data["second_student_id"]


def test_completion_is_limited_to_the_faculty_members_own_subjects(
    client: TestClient, data: dict, faculty_b_headers: dict
) -> None:
    # Faculty B teaches CS502, not CS501.
    response = _completion(client, faculty_b_headers)
    assert response.status_code == 404
    assert "No active subject selection" in response.json()["detail"]

    response = _completion(client, faculty_b_headers, subject_code="CS502")
    assert response.status_code == 200
    assert response.json()["subject_code"] == "CS502"


def test_students_cannot_read_completion(
    client: TestClient, data: dict, student_headers: dict
) -> None:
    response = _completion(client, student_headers)
    assert response.status_code == 403


def test_completion_pdf_contains_pending_students_and_requires_a_roster(
    client: TestClient,
    db,
    data: dict,
    faculty_a_headers: dict,
    student_headers: dict,
) -> None:
    submit_feedback(client, data, student_headers, offering_key="a")

    no_roster = client.get(
        "/api/reports/faculty/me/completion",
        headers=faculty_a_headers,
        params={**SCOPE, "format": "pdf"},
    )
    assert no_roster.status_code == 409
    assert "verified class roster" in no_roster.json()["detail"]

    _enroll(db, [data["student_id"], data["second_student_id"]])
    response = client.get(
        "/api/reports/faculty/me/completion",
        headers=faculty_a_headers,
        params={**SCOPE, "format": "pdf"},
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/pdf")
    assert "attachment" in response.headers["content-disposition"]
    assert "feedback-completion-CS501" in response.headers["content-disposition"]
    assert response.content.startswith(b"%PDF")
    text = extract_pdf_text(response.content)
    assert "FacultyInsight" in text
    assert "FacultyInsight AI" not in text


def test_completion_csv_lists_only_pending_students(
    client: TestClient,
    db,
    data: dict,
    faculty_a_headers: dict,
    student_headers: dict,
) -> None:
    _enroll(db, [data["student_id"], data["second_student_id"]])
    submit_feedback(
        client,
        data,
        student_headers,
        offering_key="a",
        comment="A secret comment that must never reach the completion export.",
    )

    response = client.get(
        "/api/reports/faculty/me/completion",
        headers=faculty_a_headers,
        params={**SCOPE, "format": "csv"},
    )

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert "feedback-completion-CS501" in response.headers["content-disposition"]
    body = response.content.decode("utf-8")
    assert "FacultyInsight - Student Feedback Completion Report" in body
    assert "FacultyInsight AI" not in body
    assert "Students Who Have Not Submitted Feedback" in body
    assert "Second Student" in body
    assert data["second_student_id"] in body
    assert "Computer Science and Engineering" in body
    assert "Completion %" in body
    assert "50.0" in body
    # The student who submitted, and any comment, must never appear.
    assert data["student_id"] not in body
    assert "secret comment" not in body


def test_completion_export_is_limited_to_the_faculty_members_own_subject(
    client: TestClient, data: dict, faculty_b_headers: dict, student_headers: dict
) -> None:
    response = client.get(
        "/api/reports/faculty/me/completion",
        headers=faculty_b_headers,
        params={**SCOPE, "format": "csv"},
    )
    assert response.status_code == 404

    student = client.get(
        "/api/reports/faculty/me/completion",
        headers=student_headers,
        params={**SCOPE, "format": "csv"},
    )
    assert student.status_code == 403


def test_admin_manages_the_verified_roster(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    bulk = client.post(
        "/api/admin/enrollments/bulk",
        headers=admin_headers,
        json={
            **SCOPE,
            "student_ids": [data["student_id"], data["second_student_id"], "4UB26CS999"],
        },
    )
    assert bulk.status_code == 201, bulk.text
    assert bulk.json()["added_count"] == 2
    assert bulk.json()["unknown"] == ["4UB26CS999"]

    listing = client.get("/api/admin/enrollments", headers=admin_headers, params=SCOPE)
    assert listing.status_code == 200, listing.text
    assert listing.json()["total"] == 2
    assert listing.json()["scope"]["subject_name"] == "Data Structures"

    duplicate = client.post(
        "/api/admin/enrollments",
        headers=admin_headers,
        json={**SCOPE, "student_id": data["student_id"]},
    )
    assert duplicate.status_code == 201
    assert duplicate.json()["created"] is False

    enrollment_id = listing.json()["items"][0]["enrollment_id"]
    removed = client.delete(f"/api/admin/enrollments/{enrollment_id}", headers=admin_headers)
    assert removed.status_code == 200
    assert "Feedback was not changed" in removed.json()["message"]

    after = client.get("/api/admin/enrollments", headers=admin_headers, params=SCOPE)
    assert after.json()["total"] == 1

    audit = client.get(
        "/api/admin/audit-logs",
        headers=admin_headers,
        params={"action": "student_enrollment.bulk_add"},
    )
    assert audit.status_code == 200
    assert audit.json()["total"] >= 1


def test_admin_cannot_enroll_an_archived_student(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    archived = client.patch(
        f"/api/admin/students/{data['second_student_id']}/status",
        headers=admin_headers,
        json={"is_active": False},
    )
    assert archived.status_code == 200, archived.text

    response = client.post(
        "/api/admin/enrollments",
        headers=admin_headers,
        json={**SCOPE, "student_id": data["second_student_id"]},
    )
    assert response.status_code == 400
    assert "archived" in response.json()["detail"]


def test_roster_scope_must_match_the_catalog_semester(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    response = client.post(
        "/api/admin/enrollments",
        headers=admin_headers,
        json={
            "student_id": data["student_id"],
            "subject_code": "CS501",
            "academic_year": "2026-27",
            "semester_number": 6,
        },
    )
    assert response.status_code == 400
    assert "belongs to semester 5" in response.json()["detail"]
