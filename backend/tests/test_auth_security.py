"""Authentication, authorization and sensitive-data regression checks.

Covers the security invariants required for the hardening task:

* initial administrator setup can only run once;
* protected endpoints reject unauthenticated requests;
* students and faculty cannot reach administrator-only endpoints;
* responses and logs never expose passwords, bcrypt hashes, JWT secrets,
  database credentials or password-reset tokens.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.api import password_reset
from app.core.config import settings
from app.services.email import OutgoingEmail
from .conftest import TEST_PASSWORD


def _forbidden_fragments(extra: list[str] | None = None) -> list[str]:
    candidates = [
        TEST_PASSWORD,
        "$2b$",
        "$2a$",
        "password_hash",
        settings.jwt_secret_key,
        settings.db_password,
        settings.database_url,
        *(extra or []),
    ]
    return [value for value in candidates if value]


def _assert_no_sensitive_text(text: str, extra: list[str] | None = None) -> None:
    for fragment in _forbidden_fragments(extra):
        assert fragment not in text


PROTECTED_GET_ENDPOINTS = [
    "/api/auth/me",
    "/api/admin/dashboard",
    "/api/admin/students",
    "/api/admin/faculty",
    "/api/admin/audit-logs",
    "/api/faculty/me/profile",
    "/api/faculty/me/dashboard",
    "/api/students/me/profile",
    "/api/students/me/dashboard",
]


@pytest.mark.parametrize("path", PROTECTED_GET_ENDPOINTS)
def test_protected_endpoints_reject_unauthenticated_users(
    client: TestClient, data: dict, path: str
) -> None:
    response = client.get(path)
    assert response.status_code == 401, f"{path}: {response.status_code}"
    assert response.headers.get("www-authenticate") == "Bearer"
    assert "detail" in response.json()


def test_protected_endpoints_reject_invalid_tokens(
    client: TestClient, data: dict
) -> None:
    for headers in (
        {"Authorization": "Bearer not-a-real-jwt"},
        {"Authorization": "Basic dXNlcjpwYXNz"},
        {"Authorization": "Bearer "},
    ):
        response = client.get("/api/auth/me", headers=headers)
        assert response.status_code == 401
        assert "traceback" not in response.text.lower()


ADMIN_READ_ENDPOINTS = [
    "/api/admin/dashboard",
    "/api/admin/students",
    "/api/admin/faculty",
    "/api/admin/enrollments?subject_code=CS501&academic_year=2026-27&semester_number=5",
    "/api/admin/audit-logs",
    "/api/admin/faculty-selections",
    "/api/admin/audit-cleanup",
]


@pytest.mark.parametrize("path", ADMIN_READ_ENDPOINTS)
def test_students_and_faculty_cannot_read_admin_endpoints(
    client: TestClient,
    data: dict,
    student_headers: dict,
    faculty_a_headers: dict,
    path: str,
) -> None:
    for headers in (student_headers, faculty_a_headers):
        response = client.get(path, headers=headers)
        assert response.status_code == 403, f"{path}: {response.status_code}"


def test_students_and_faculty_cannot_mutate_admin_resources(
    client: TestClient,
    data: dict,
    student_headers: dict,
    faculty_a_headers: dict,
) -> None:
    create_student = {
        "student_id": "4UB26CS066",
        "name": "Blocked Student",
        "department_id": data["department_id"],
        "password": "Student1Pass",
    }
    archive_payload = {"is_active": False}
    create_faculty = {
        "name": "Blocked Faculty",
        "email": "blocked@test.local",
        "department_id": data["department_id"],
        "password": "Faculty1Pass",
        "status": "approved",
    }
    selection_payload = {
        "faculty_id": data["faculty"]["a"],
        "subject_code": "CS501",
        "academic_year": "2026-27",
        "semester_number": 5,
        "section": "A",
    }

    for headers in (student_headers, faculty_a_headers):
        assert (
            client.post("/api/admin/students", headers=headers, json=create_student).status_code
            == 403
        )
        assert (
            client.post("/api/admin/faculty", headers=headers, json=create_faculty).status_code
            == 403
        )
        assert (
            client.patch(
                f"/api/admin/students/{data['student_id']}/status",
                headers=headers,
                json=archive_payload,
            ).status_code
            == 403
        )
        assert (
            client.get(
                f"/api/admin/lifecycle/students/{data['student_id']}/impact",
                headers=headers,
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/admin/faculty-selections",
                headers=headers,
                json=selection_payload,
            ).status_code
            == 403
        )
        assert (
            client.get(
                "/api/admin/analytics/faculty-comparison",
                headers=headers,
            ).status_code
            == 403
        )


def test_admin_token_still_reaches_admin_endpoints(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    response = client.get("/api/admin/students", headers=admin_headers)
    assert response.status_code == 200
    assert "items" in response.json()


def test_setup_cannot_repeat_and_does_not_leak_secrets(
    client: TestClient, db, caplog: pytest.LogCaptureFixture
) -> None:
    payload = {
        "name": "First Admin",
        "email": "first@test.local",
        "password": "SetupSecret9Pass",
        "confirm_password": "SetupSecret9Pass",
    }
    caplog.set_level(logging.DEBUG)
    created = client.post("/api/auth/admin/setup", json=payload)
    assert created.status_code == 201, created.text
    _assert_no_sensitive_text(created.text, ["SetupSecret9Pass"])
    _assert_no_sensitive_text(caplog.text, ["SetupSecret9Pass"])

    token = created.json()["access_token"]
    assert token not in caplog.text

    status = client.get("/api/auth/setup-status")
    assert status.status_code == 200
    assert status.json() == {"completed": True}
    assert set(status.json()) == {"completed"}

    repeated = client.post(
        "/api/auth/admin/setup",
        json={**payload, "email": "second@test.local"},
    )
    assert repeated.status_code == 403
    with db.cursor() as cur:
        cur.execute("SELECT COUNT(*)::int AS total FROM admins")
        assert cur.fetchone()["total"] == 1


def test_login_and_me_responses_and_logs_do_not_expose_credentials(
    client: TestClient, data: dict, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    student_login = client.post(
        "/api/auth/student/login",
        json={"student_id": data["student_id"], "password": TEST_PASSWORD},
    )
    assert student_login.status_code == 200
    _assert_no_sensitive_text(student_login.text)
    _assert_no_sensitive_text(caplog.text)

    admin_login = client.post(
        "/api/auth/admin/login",
        json={"email": "admin@test.local", "password": TEST_PASSWORD},
    )
    assert admin_login.status_code == 200
    _assert_no_sensitive_text(admin_login.text)
    _assert_no_sensitive_text(caplog.text)

    faculty_login = client.post(
        "/api/auth/faculty/login",
        json={"email": "alpha@test.local", "password": TEST_PASSWORD},
    )
    assert faculty_login.status_code == 200
    _assert_no_sensitive_text(faculty_login.text)
    _assert_no_sensitive_text(caplog.text)

    wrong = client.post(
        "/api/auth/student/login",
        json={"student_id": data["student_id"], "password": "WrongLoginPass9"},
    )
    assert wrong.status_code == 401
    _assert_no_sensitive_text(wrong.text, ["WrongLoginPass9"])
    _assert_no_sensitive_text(caplog.text, ["WrongLoginPass9"])

    me = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {student_login.json()['access_token']}"},
    )
    assert me.status_code == 200
    _assert_no_sensitive_text(me.text)
    assert "password" not in me.text.lower()

    listed = client.get(
        "/api/admin/students?page_size=100",
        headers={"Authorization": f"Bearer {admin_login.json()['access_token']}"},
    )
    assert listed.status_code == 200
    _assert_no_sensitive_text(listed.text)


def test_password_reset_never_logs_or_returns_token_or_password(
    client: TestClient,
    data: dict,
    db,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    outbox: list[OutgoingEmail] = []

    monkeypatch.setattr(password_reset.email_service, "is_configured", lambda: True)
    monkeypatch.setattr(password_reset, "_link_base", lambda request: "https://app.test")

    def fake_send(recipient: str, reset_link: str, expires_at: datetime) -> bool:
        outbox.append(OutgoingEmail(to=recipient, subject="reset", text=reset_link))
        return True

    monkeypatch.setattr(password_reset, "send_password_reset_email", fake_send)

    caplog.set_level(logging.DEBUG)
    requested = client.post(
        "/api/auth/password-reset/request",
        json={"role": "admin", "identifier": "admin@test.local"},
    )
    assert requested.status_code == 202
    assert len(outbox) == 1
    match = re.search(r"token=([A-Za-z0-9_\-]+)", outbox[-1].text)
    assert match is not None
    raw_token = match.group(1)
    assert raw_token not in requested.text
    _assert_no_sensitive_text(requested.text, [raw_token])
    _assert_no_sensitive_text(caplog.text, [raw_token])

    new_password = "ResetSecret9Pass"
    confirmed = client.post(
        "/api/auth/password-reset/confirm",
        json={
            "token": raw_token,
            "new_password": new_password,
            "confirm_password": new_password,
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    _assert_no_sensitive_text(confirmed.text, [raw_token, new_password])
    _assert_no_sensitive_text(caplog.text, [raw_token, new_password])

    with db.cursor() as cur:
        cur.execute("SELECT token_hash FROM password_reset_tokens")
        rows = cur.fetchall()
    assert rows
    assert all(row["token_hash"] != raw_token for row in rows)
    assert all(raw_token not in row["token_hash"] for row in rows)
