"""Subject-wise pending student feedback for the faculty dashboard.

The pending calculation is shared with the existing completion tracker but this
API intentionally exposes only the student name and student ID, and the PDF has
exactly two columns.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from .conftest import submit_feedback
from .pdf_text import extract_pdf_text

SCOPE = {
    "subject_code": "CS501",
    "academic_year": "2026-27",
    "semester_number": 5,
}


def _enroll(db, student_ids: list[str], **overrides) -> None:
    scope = {**SCOPE, **overrides}
    with db.transaction():
        with db.cursor() as cur:
            for student_id in student_ids:
                cur.execute(
                    """
                    INSERT INTO student_enrollments
                        (student_id, subject_code, academic_year, semester_number)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (
                        student_id,
                        scope["subject_code"],
                        scope["academic_year"],
                        scope["semester_number"],
                    ),
                )


def _pending(client: TestClient, headers: dict, **overrides):
    return client.get(
        "/api/faculty/me/pending-students",
        headers=headers,
        params={**SCOPE, **overrides},
    )


def _pdf(client: TestClient, headers: dict, **overrides):
    return client.get(
        "/api/reports/faculty/me/pending-students",
        headers=headers,
        params={**SCOPE, **overrides},
    )


def test_pending_students_lists_registered_students_and_excludes_submitted(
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
        comment="A private comment that must never appear in a pending list.",
    )

    response = _pending(client, faculty_a_headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["subject_code"] == "CS501"
    assert body["subject_name"] == "Data Structures"
    assert body["academic_year"] == "2026-27"
    assert body["semester_number"] == 5
    assert body["roster_available"] is True
    assert body["eligible_count"] == 2
    assert body["pending_count"] == 1
    assert body["pending_students"] == [
        {"name": "Second Student", "student_id": data["second_student_id"]}
    ]
    # Only the two permitted fields are returned for each student.
    assert set(body["pending_students"][0]) == {"name", "student_id"}
    assert data["student_id"] not in response.text
    assert "private comment" not in response.text
    assert "department" not in response.text.lower()
    assert "feedback_id" not in response.text


def test_pending_students_are_scoped_to_subject_and_faculty_ownership(
    client: TestClient,
    db,
    data: dict,
    faculty_a_headers: dict,
    faculty_b_headers: dict,
    student_headers: dict,
) -> None:
    _enroll(db, [data["student_id"], data["second_student_id"]], subject_code="CS501")
    _enroll(db, [data["student_id"]], subject_code="CS503")
    _enroll(db, [data["second_student_id"]], subject_code="CS502")
    submit_feedback(client, data, student_headers, offering_key="a")

    cs501 = _pending(client, faculty_a_headers).json()
    assert [row["student_id"] for row in cs501["pending_students"]] == [
        data["second_student_id"]
    ]

    # A different subject of the same faculty member has its own roster.
    cs503 = _pending(client, faculty_a_headers, subject_code="CS503").json()
    assert [row["student_id"] for row in cs503["pending_students"]] == [
        data["student_id"]
    ]

    # Another faculty member sees only their own subject.
    cs502 = _pending(client, faculty_b_headers, subject_code="CS502").json()
    assert [row["student_id"] for row in cs502["pending_students"]] == [
        data["second_student_id"]
    ]

    # Faculty A cannot read Faculty B's roster and vice versa.
    assert _pending(client, faculty_a_headers, subject_code="CS502").status_code == 404
    assert _pending(client, faculty_b_headers, subject_code="CS501").status_code == 404


def test_pending_students_do_not_duplicate_entries(
    client: TestClient,
    db,
    data: dict,
    faculty_a_headers: dict,
    student_headers: dict,
) -> None:
    _enroll(db, [data["student_id"], data["second_student_id"]])
    submit_feedback(client, data, student_headers, offering_key="a")

    body = _pending(client, faculty_a_headers).json()
    student_ids = [row["student_id"] for row in body["pending_students"]]
    assert len(student_ids) == len(set(student_ids))
    assert body["pending_count"] == len(student_ids)


def test_pending_students_filter_by_academic_year_and_semester(
    client: TestClient, db, data: dict, faculty_a_headers: dict
) -> None:
    with db.transaction():
        with db.cursor() as cur:
            for academic_year, semester_number in (("2027-28", 5), ("2026-27", 6)):
                cur.execute(
                    """
                    INSERT INTO faculty_subject_selections
                        (faculty_id, subject_code, academic_year, semester_number, is_active)
                    VALUES (%s, 'CS501', %s, %s, TRUE)
                    """,
                    (data["faculty"]["a"], academic_year, semester_number),
                )

    _enroll(db, [data["student_id"]], academic_year="2026-27", semester_number=5)
    _enroll(db, [data["second_student_id"]], academic_year="2027-28", semester_number=5)
    _enroll(db, [data["student_id"]], academic_year="2026-27", semester_number=6)

    current = _pending(client, faculty_a_headers).json()
    next_year = _pending(client, faculty_a_headers, academic_year="2027-28").json()
    next_semester = _pending(client, faculty_a_headers, semester_number=6).json()

    assert [row["student_id"] for row in current["pending_students"]] == [
        data["student_id"]
    ]
    assert [row["student_id"] for row in next_year["pending_students"]] == [
        data["second_student_id"]
    ]
    assert [row["student_id"] for row in next_semester["pending_students"]] == [
        data["student_id"]
    ]


def test_pending_students_update_after_successful_feedback_submission(
    client: TestClient,
    db,
    data: dict,
    faculty_a_headers: dict,
    student_headers: dict,
    second_student_headers: dict,
) -> None:
    _enroll(db, [data["student_id"], data["second_student_id"]])

    first = _pending(client, faculty_a_headers).json()
    assert first["pending_count"] == 2

    submit_feedback(client, data, student_headers, offering_key="a")
    second = _pending(client, faculty_a_headers).json()
    assert [row["student_id"] for row in second["pending_students"]] == [
        data["second_student_id"]
    ]

    submit_feedback(client, data, second_student_headers, offering_key="a")
    third = _pending(client, faculty_a_headers).json()
    assert third["pending_count"] == 0
    assert third["pending_students"] == []
    assert third["roster_available"] is True


def test_pending_students_enforce_faculty_role_and_authentication(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    student_headers: dict,
    faculty_a_headers: dict,
) -> None:
    assert _pending(client, admin_headers).status_code == 403
    assert _pending(client, student_headers).status_code == 403
    assert _pdf(client, admin_headers).status_code == 403
    assert _pdf(client, student_headers).status_code == 403
    assert client.get(
        "/api/faculty/me/pending-students", params=SCOPE
    ).status_code == 401
    assert client.get(
        "/api/reports/faculty/me/pending-students", params=SCOPE
    ).status_code == 401
    # The faculty member must still own the requested subject.
    assert _pending(client, faculty_a_headers, subject_code="CS502").status_code == 404


def test_pending_students_pdf_contains_only_name_and_id_columns(
    client: TestClient,
    db,
    data: dict,
    faculty_a_headers: dict,
    student_headers: dict,
) -> None:
    _enroll(db, [data["student_id"], data["second_student_id"]])
    submit_feedback(client, data, student_headers, offering_key="a")

    response = _pdf(client, faculty_a_headers)

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/pdf")
    assert "attachment" in response.headers["content-disposition"]
    assert "pending-students-CS501" in response.headers["content-disposition"]
    assert response.content.startswith(b"%PDF")

    text = extract_pdf_text(response.content)
    assert "FacultyInsight" in text
    assert "Students Who Have Not Submitted Feedback" in text
    assert "Faculty: Faculty Alpha" in text
    assert "Subject: CS501 - Data Structures" in text
    assert "Subject code: CS501" in text
    assert "2026-27" in text
    assert "Semester: 5" in text
    assert "Generated:" in text
    assert "Student Name" in text
    assert "Student ID" in text
    assert "Second Student" in text
    assert data["second_student_id"] in text
    assert "Page 1" in text

    # Submitted students, extra columns and feedback content are excluded.
    assert data["student_id"] not in text
    assert "Test Student" not in text
    assert "Status" not in text
    assert "Department" not in text
    assert "S.No" not in text
    assert "private comment" not in text


def test_pending_students_pdf_is_not_produced_for_empty_or_missing_rosters(
    client: TestClient,
    db,
    data: dict,
    faculty_a_headers: dict,
    student_headers: dict,
    second_student_headers: dict,
) -> None:
    no_roster = _pdf(client, faculty_a_headers)
    assert no_roster.status_code == 409
    assert "verified class roster" in no_roster.json()["detail"]

    no_roster_list = _pending(client, faculty_a_headers).json()
    assert no_roster_list["roster_available"] is False
    assert no_roster_list["pending_students"] == []

    _enroll(db, [data["student_id"], data["second_student_id"]])
    submit_feedback(client, data, student_headers, offering_key="a")
    submit_feedback(client, data, second_student_headers, offering_key="a")

    empty = _pdf(client, faculty_a_headers)
    assert empty.status_code == 409
    assert (
        empty.json()["detail"]
        == "All registered students have submitted their feedback for this subject."
    )

    listing = _pending(client, faculty_a_headers).json()
    assert listing["pending_count"] == 0
    assert listing["pending_students"] == []


def test_pending_students_pdf_is_limited_to_the_owners_subject(
    client: TestClient, data: dict, faculty_b_headers: dict
) -> None:
    assert _pdf(client, faculty_b_headers, subject_code="CS501").status_code == 404
    assert _pdf(client, faculty_b_headers, subject_code="CS502").status_code == 409
