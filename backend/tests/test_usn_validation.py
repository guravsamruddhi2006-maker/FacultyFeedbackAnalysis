"""Student USN validation, normalisation and duplicate handling.

The institutional format is the VTU-style 10-character USN: one digit, a
two-letter college code, a two-digit admission year, a two-letter branch code
and a three-digit roll number (for example ``4UB26CS001``). The API rejects
empty/malformed USNs for new input while legacy rows already stored in the
database remain readable and are never rewritten by the migration.
"""

from __future__ import annotations

import psycopg
import pytest
from fastapi.testclient import TestClient

from .conftest import TEST_PASSWORD


STUDENT_PAYLOAD = {
    "name": "New Student",
    "section": "A",
    "password": "Student1Pass",
    "confirm_password": "Student1Pass",
}


def _assert_usn_error(response, expected_fragment: str) -> None:
    assert response.status_code == 422, response.text
    body = response.json()
    assert body.get("errors"), body
    messages = " ".join(error.get("message", "") for error in body.get("errors", []))
    assert expected_fragment in messages, body


@pytest.mark.parametrize(
    "usn",
    [
        "",
        "   ",
        "4UB26CS01",  # too short
        "4UB26CS0001",  # too long
        "4UB2CS001",  # wrong structure
        "4UB26CS0A1",  # letter in roll number
        "4UB26C-001",  # punctuation
        "UB26CS0011",  # starts with a letter
        "4UB26CS001!",  # trailing punctuation
        "4UB26C Sé01",
    ],
)
def test_student_registration_rejects_empty_and_malformed_usns(
    client: TestClient, data: dict, usn: str
) -> None:
    response = client.post(
        "/api/auth/student/register",
        json={
            **STUDENT_PAYLOAD,
            "student_id": usn,
            "department_id": data["department_id"],
        },
    )
    _assert_usn_error(response, "USN must be 10 characters" if usn.strip() else "USN is required")


def test_student_registration_normalizes_usn_and_rejects_duplicates(
    client: TestClient, data: dict, db: psycopg.Connection
) -> None:
    created = client.post(
        "/api/auth/student/register",
        json={
            **STUDENT_PAYLOAD,
            "student_id": " 4ub26cs088 ",
            "department_id": data["department_id"],
        },
    )
    assert created.status_code == 201, created.text

    with db.cursor() as cur:
        cur.execute(
            "SELECT student_id FROM students WHERE student_id = %s",
            ("4UB26CS088",),
        )
        assert cur.fetchone()["student_id"] == "4UB26CS088"

    duplicate = client.post(
        "/api/auth/student/register",
        json={
            **STUDENT_PAYLOAD,
            "student_id": "4ub26cs088",
            "department_id": data["department_id"],
        },
    )
    assert duplicate.status_code == 409
    assert "already exists" in duplicate.json()["detail"].lower()

    with db.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*)::int AS total FROM students "
            "WHERE UPPER(student_id) = '4UB26CS088'"
        )
        assert cur.fetchone()["total"] == 1


def test_student_login_validates_normalizes_and_reports_unknown_usn(
    client: TestClient, data: dict
) -> None:
    malformed = client.post(
        "/api/auth/student/login",
        json={"student_id": "bad usn!", "password": TEST_PASSWORD},
    )
    _assert_usn_error(malformed, "USN must be 10 characters")

    empty = client.post(
        "/api/auth/student/login",
        json={"student_id": "   ", "password": TEST_PASSWORD},
    )
    _assert_usn_error(empty, "USN is required")

    unknown = client.post(
        "/api/auth/student/login",
        json={"student_id": "4UB26CS999", "password": TEST_PASSWORD},
    )
    assert unknown.status_code == 401
    assert "no student account" in unknown.json()["detail"].lower()

    valid = client.post(
        "/api/auth/student/login",
        json={"student_id": f"  {data['student_id'].lower()}  ", "password": TEST_PASSWORD},
    )
    assert valid.status_code == 200, valid.text
    assert valid.json()["user"]["id"] == data["student_id"]


def test_admin_student_creation_validates_and_normalizes_usn(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    db: psycopg.Connection,
) -> None:
    invalid = client.post(
        "/api/admin/students",
        headers=admin_headers,
        json={
            "student_id": "4UB26CS01",
            "name": "Bad USN",
            "department_id": data["department_id"],
            "password": "Student1Pass",
        },
    )
    _assert_usn_error(invalid, "USN must be 10 characters")

    empty = client.post(
        "/api/admin/students",
        headers=admin_headers,
        json={
            "student_id": "",
            "name": "Empty USN",
            "department_id": data["department_id"],
            "password": "Student1Pass",
        },
    )
    _assert_usn_error(empty, "USN is required")

    created = client.post(
        "/api/admin/students",
        headers=admin_headers,
        json={
            "student_id": " 4ub26cs077 ",
            "name": "Admin Created",
            "department_id": data["department_id"],
            "password": "Student1Pass",
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["student_id"] == "4UB26CS077"

    duplicate = client.post(
        "/api/admin/students",
        headers=admin_headers,
        json={
            "student_id": "4ub26cs077",
            "name": "Duplicate",
            "department_id": data["department_id"],
            "password": "Student1Pass",
        },
    )
    assert duplicate.status_code == 409
    assert "already exists" in duplicate.json()["detail"].lower()

    with db.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*)::int AS total FROM students "
            "WHERE UPPER(student_id) = '4UB26CS077'"
        )
        assert cur.fetchone()["total"] == 1


def _enrollment_scope(data: dict) -> dict:
    return {
        "subject_code": "CS501",
        "academic_year": "2026-27",
        "semester_number": 5,
        "section": "A",
    }


def test_enrollment_rejects_invalid_usns_and_normalizes_valid_ones(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    scope = _enrollment_scope(data)

    invalid = client.post(
        "/api/admin/enrollments",
        headers=admin_headers,
        json={**scope, "student_id": "not-a-usn"},
    )
    _assert_usn_error(invalid, "USN must be 10 characters")

    unknown = client.post(
        "/api/admin/enrollments",
        headers=admin_headers,
        json={**scope, "student_id": "4UB26CS999"},
    )
    assert unknown.status_code == 404
    assert "student not found" in unknown.json()["detail"].lower()

    added = client.post(
        "/api/admin/enrollments",
        headers=admin_headers,
        json={**scope, "student_id": f" {data['student_id'].lower()} "},
    )
    assert added.status_code == 201, added.text
    assert added.json()["student_id"] == data["student_id"]
    assert added.json()["created"] is True

    invalid_bulk = client.post(
        "/api/admin/enrollments/bulk",
        headers=admin_headers,
        json={**scope, "student_ids": ["4UB26CS001", "bad-usn"]},
    )
    _assert_usn_error(invalid_bulk, "USN must be 10 characters")

    bulk = client.post(
        "/api/admin/enrollments/bulk",
        headers=admin_headers,
        json={
            **scope,
            "student_ids": [
                f" {data['second_student_id'].lower()} ",
                data["second_student_id"],
                "4UB26CS999",
            ],
        },
    )
    assert bulk.status_code == 201, bulk.text
    body = bulk.json()
    assert body["added"] == [data["second_student_id"]]
    assert body["unknown"] == ["4UB26CS999"]


def test_password_reset_validates_student_usn(
    client: TestClient, data: dict
) -> None:
    empty = client.post(
        "/api/auth/password-reset/request",
        json={"role": "student", "identifier": "   ", "recovery_email": "student@test.local"},
    )
    _assert_usn_error(empty, "USN is required")

    malformed = client.post(
        "/api/auth/password-reset/request",
        json={
            "role": "student",
            "identifier": "alpha@test.local",
            "recovery_email": "student@test.local",
        },
    )
    _assert_usn_error(malformed, "USN must be 10 characters")

    valid_shape = client.post(
        "/api/auth/password-reset/request",
        json={
            "role": "student",
            "identifier": f" {data['student_id'].lower()} ",
            "recovery_email": "student@test.local",
        },
    )
    assert valid_shape.status_code == 202
    assert "token" not in valid_shape.text.lower()

    # Non-student identifiers must still be non-empty strings.
    blank_faculty = client.post(
        "/api/auth/password-reset/request",
        json={"role": "faculty", "identifier": "   "},
    )
    assert blank_faculty.status_code == 422


def test_legacy_rows_remain_readable_and_database_blocks_case_duplicates(
    client: TestClient,
    data: dict,
    admin_headers: dict,
    db: psycopg.Connection,
) -> None:
    with db.transaction():
        with db.cursor() as cur:
            cur.execute(
                """
                INSERT INTO students (student_id, name, department_id, password_hash)
                VALUES ('ANONLEGACY001', 'Legacy Pseudonymised', %s, 'hash')
                """,
                (data["department_id"],),
            )

    listed = client.get("/api/admin/students?page_size=100", headers=admin_headers)
    assert listed.status_code == 200
    ids = {item["student_id"] for item in listed.json()["items"]}
    assert "ANONLEGACY001" in ids
    assert data["student_id"] in ids

    legacy_detail = client.get(
        "/api/admin/students/ANONLEGACY001", headers=admin_headers
    )
    assert legacy_detail.status_code == 200, legacy_detail.text
    assert legacy_detail.json()["student_id"] == "ANONLEGACY001"

    # Existing legacy rows are untouched by API validation; new API input with
    # that shape is rejected.
    rejected = client.post(
        "/api/auth/student/login",
        json={"student_id": "ANONLEGACY001", "password": TEST_PASSWORD},
    )
    _assert_usn_error(rejected, "USN must be 10 characters")

    # Case-variant duplicates are blocked by the database expression index even
    # if application validation is bypassed.
    with pytest.raises(psycopg.errors.UniqueViolation):
        with db.transaction():
            with db.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO students (student_id, name, department_id, password_hash)
                    VALUES (%s, 'Case Variant', %s, 'hash')
                    """,
                    (data["student_id"].lower(), data["department_id"]),
                )
