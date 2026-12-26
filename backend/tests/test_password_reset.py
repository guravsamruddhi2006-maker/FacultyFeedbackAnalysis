"""Password recovery for students, faculty and administrators.

The email provider is replaced with an in-memory outbox so the tests exercise
the real token lifecycle (issue, hash, expire, consume) without a network.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api import password_reset
from app.services.email import OutgoingEmail
from app.services.password_reset import GENERIC_MESSAGE, hash_reset_token

from .conftest import TEST_PASSWORD

NEW_PASSWORD = "FreshPass123"
REQUEST_URL = "/api/auth/password-reset/request"
CONFIRM_URL = "/api/auth/password-reset/confirm"


@pytest.fixture()
def outbox(monkeypatch: pytest.MonkeyPatch) -> list[OutgoingEmail]:
    """Capture reset emails and pretend the provider is configured."""
    messages: list[OutgoingEmail] = []

    monkeypatch.setattr(password_reset.email_service, "is_configured", lambda: True)
    monkeypatch.setattr(password_reset, "_link_base", lambda request: "https://app.test")

    def fake_send(recipient: str, reset_link: str, expires_at: datetime) -> bool:
        messages.append(
            OutgoingEmail(to=recipient, subject="reset", text=reset_link)
        )
        return True

    monkeypatch.setattr(password_reset, "send_password_reset_email", fake_send)
    return messages


def token_from(messages: list[OutgoingEmail]) -> str:
    assert messages, "expected a reset email"
    match = re.search(r"token=([A-Za-z0-9_\-]+)", messages[-1].text)
    assert match is not None, messages[-1].text
    return match.group(1)


def test_password_reset_email_uses_current_brand(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[OutgoingEmail] = []

    def capture(message: OutgoingEmail) -> bool:
        sent.append(message)
        return True

    monkeypatch.setattr(password_reset.email_service, "send_email", capture)
    delivered = password_reset.send_password_reset_email(
        "alpha@test.local",
        "https://app.test/reset?token=example",
        datetime.now(timezone.utc) + timedelta(minutes=30),
    )

    assert delivered is True
    assert len(sent) == 1
    message = sent[0]
    for value in (message.subject, message.text, message.html or ""):
        assert "FacultyInsight" in value
        assert "FacultyInsight AI" not in value


def confirm(client: TestClient, token: str, password: str = NEW_PASSWORD):
    return client.post(
        CONFIRM_URL,
        json={
            "token": token,
            "new_password": password,
            "confirm_password": password,
        },
    )


def test_admin_password_reset_end_to_end(
    client: TestClient, data: dict[str, Any], outbox: list[OutgoingEmail]
) -> None:
    requested = client.post(
        REQUEST_URL, json={"role": "admin", "identifier": "admin@test.local"}
    )
    assert requested.status_code == 202, requested.text
    assert requested.json() == {"message": GENERIC_MESSAGE, "email_configured": True}
    token = token_from(outbox)
    assert token not in requested.text

    changed = confirm(client, token)
    assert changed.status_code == 200, changed.text

    old = client.post(
        "/api/auth/admin/login",
        json={"email": "admin@test.local", "password": TEST_PASSWORD},
    )
    assert old.status_code == 401
    new = client.post(
        "/api/auth/admin/login",
        json={"email": "admin@test.local", "password": NEW_PASSWORD},
    )
    assert new.status_code == 200, new.text
    assert new.json()["user"]["role"] == "admin"

    replay = confirm(client, token)
    assert replay.status_code == 400


def test_faculty_password_reset_end_to_end(
    client: TestClient, data: dict[str, Any], outbox: list[OutgoingEmail]
) -> None:
    requested = client.post(
        REQUEST_URL, json={"role": "faculty", "identifier": "alpha@test.local"}
    )
    assert requested.status_code == 202
    token = token_from(outbox)

    assert confirm(client, token).status_code == 200
    assert (
        client.post(
            "/api/auth/faculty/login",
            json={"email": "alpha@test.local", "password": NEW_PASSWORD},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/auth/faculty/login",
            json={"email": "alpha@test.local", "password": TEST_PASSWORD},
        ).status_code
        == 401
    )


def test_student_password_reset_requires_matching_recovery_email(
    client: TestClient,
    data: dict[str, Any],
    db,
    outbox: list[OutgoingEmail],
) -> None:
    with db.cursor() as cur:
        cur.execute(
            "UPDATE students SET recovery_email = %s WHERE student_id = %s",
            ("student.one@test.local", data["student_id"]),
        )
    db.commit()

    wrong = client.post(
        REQUEST_URL,
        json={
            "role": "student",
            "identifier": data["student_id"],
            "recovery_email": "someone.else@test.local",
        },
    )
    assert wrong.status_code == 202
    assert outbox == []

    missing = client.post(
        REQUEST_URL,
        json={"role": "student", "identifier": data["student_id"]},
    )
    assert missing.status_code == 202
    assert outbox == []

    right = client.post(
        REQUEST_URL,
        json={
            "role": "student",
            "identifier": data["student_id"].lower(),
            "recovery_email": "Student.One@Test.Local",
        },
    )
    assert right.status_code == 202
    token = token_from(outbox)

    assert confirm(client, token).status_code == 200
    assert (
        client.post(
            "/api/auth/student/login",
            json={"student_id": data["student_id"], "password": NEW_PASSWORD},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/auth/student/login",
            json={"student_id": data["student_id"], "password": TEST_PASSWORD},
        ).status_code
        == 401
    )
    # The other student's password is untouched.
    assert (
        client.post(
            "/api/auth/student/login",
            json={"student_id": data["second_student_id"], "password": TEST_PASSWORD},
        ).status_code
        == 200
    )


def test_unknown_account_is_indistinguishable(
    client: TestClient, data: dict[str, Any], outbox: list[OutgoingEmail]
) -> None:
    unknown = client.post(
        REQUEST_URL, json={"role": "faculty", "identifier": "nobody@test.local"}
    )
    known = client.post(
        REQUEST_URL, json={"role": "faculty", "identifier": "alpha@test.local"}
    )
    assert unknown.status_code == known.status_code == 202
    assert unknown.json() == known.json()
    assert len(outbox) == 1


def test_student_role_cannot_target_a_faculty_account(
    client: TestClient, data: dict[str, Any], outbox: list[OutgoingEmail]
) -> None:
    # A faculty email is not a valid student USN and is rejected by validation.
    malformed = client.post(
        REQUEST_URL,
        json={
            "role": "student",
            "identifier": "alpha@test.local",
            "recovery_email": "attacker@test.local",
        },
    )
    assert malformed.status_code == 422
    assert outbox == []
    # A well-formed but different USN gets the same generic response as any
    # unknown account, and cannot target the faculty email either.
    unknown = client.post(
        REQUEST_URL,
        json={
            "role": "student",
            "identifier": "4UB26CS999",
            "recovery_email": "attacker@test.local",
        },
    )
    assert unknown.status_code == 202
    assert outbox == []
    # The faculty password is unchanged.
    assert (
        client.post(
            "/api/auth/faculty/login",
            json={"email": "alpha@test.local", "password": TEST_PASSWORD},
        ).status_code
        == 200
    )


def test_invalid_token_is_rejected(client: TestClient, data: dict[str, Any]) -> None:
    response = confirm(client, "not-a-real-token-but-long-enough")
    assert response.status_code == 400
    assert "invalid or has expired" in response.json()["detail"]


def test_expired_token_is_rejected(
    client: TestClient, data: dict[str, Any], db
) -> None:
    token = "expired-token-value-0123456789abcdef"
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO password_reset_tokens (admin_id, token_hash, expires_at)
            VALUES (%s, %s, %s)
            """,
            (
                data["admin_id"],
                hash_reset_token(token),
                datetime.now(timezone.utc) - timedelta(minutes=1),
            ),
        )
    db.commit()

    response = confirm(client, token)
    assert response.status_code == 400
    # The old password still works because nothing was consumed.
    assert (
        client.post(
            "/api/auth/admin/login",
            json={"email": "admin@test.local", "password": TEST_PASSWORD},
        ).status_code
        == 200
    )


def test_mismatched_confirmation_is_rejected(
    client: TestClient, data: dict[str, Any], outbox: list[OutgoingEmail]
) -> None:
    client.post(REQUEST_URL, json={"role": "admin", "identifier": "admin@test.local"})
    token = token_from(outbox)
    response = client.post(
        CONFIRM_URL,
        json={
            "token": token,
            "new_password": NEW_PASSWORD,
            "confirm_password": "DifferentPass123",
        },
    )
    assert response.status_code == 422


def test_weak_password_is_rejected(
    client: TestClient, data: dict[str, Any], outbox: list[OutgoingEmail]
) -> None:
    client.post(REQUEST_URL, json={"role": "admin", "identifier": "admin@test.local"})
    token = token_from(outbox)
    assert confirm(client, token, "short").status_code == 422


def test_request_rate_limit(
    client: TestClient, data: dict[str, Any], outbox: list[OutgoingEmail]
) -> None:
    for _ in range(5):
        assert (
            client.post(
                REQUEST_URL, json={"role": "admin", "identifier": "admin@test.local"}
            ).status_code
            == 202
        )
    blocked = client.post(
        REQUEST_URL, json={"role": "admin", "identifier": "admin@test.local"}
    )
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers


def test_per_account_throttle_stops_extra_emails(
    client: TestClient, data: dict[str, Any], outbox: list[OutgoingEmail]
) -> None:
    for _ in range(4):
        client.post(
            REQUEST_URL, json={"role": "admin", "identifier": "admin@test.local"}
        )
    assert len(outbox) == 3


def test_unconfigured_email_is_reported_honestly(
    client: TestClient,
    data: dict[str, Any],
    db,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(password_reset.email_service, "is_configured", lambda: False)
    availability = client.get("/api/auth/password-reset/availability")
    assert availability.status_code == 200
    assert availability.json()["email_configured"] is False

    response = client.post(
        REQUEST_URL, json={"role": "admin", "identifier": "admin@test.local"}
    )
    assert response.status_code == 202
    assert response.json() == {"message": GENERIC_MESSAGE, "email_configured": False}
    with db.cursor() as cur:
        cur.execute("SELECT COUNT(*)::int AS count FROM password_reset_tokens")
        assert cur.fetchone()["count"] == 0


def test_availability_reports_configured_delivery(
    client: TestClient, data: dict[str, Any], outbox: list[OutgoingEmail]
) -> None:
    availability = client.get("/api/auth/password-reset/availability")
    assert availability.json()["email_configured"] is True
    assert availability.json()["token_minutes"] == 30


def test_reset_token_is_stored_hashed(
    client: TestClient, data: dict[str, Any], db, outbox: list[OutgoingEmail]
) -> None:
    client.post(REQUEST_URL, json={"role": "admin", "identifier": "admin@test.local"})
    token = token_from(outbox)
    with db.cursor() as cur:
        cur.execute("SELECT token_hash FROM password_reset_tokens")
        stored = [row["token_hash"] for row in cur.fetchall()]
    assert stored == [hash_reset_token(token)]
    assert token not in stored


def test_pending_faculty_cannot_request_a_reset(
    client: TestClient, data: dict[str, Any], outbox: list[OutgoingEmail]
) -> None:
    response = client.post(
        REQUEST_URL, json={"role": "faculty", "identifier": "pending@test.local"}
    )
    assert response.status_code == 202
    assert response.json() == {"message": GENERIC_MESSAGE, "email_configured": True}
    assert outbox == []


def test_inactive_accounts_cannot_request_a_reset(
    client: TestClient, data: dict[str, Any], db, outbox: list[OutgoingEmail]
) -> None:
    with db.cursor() as cur:
        cur.execute("UPDATE admins SET is_active = FALSE WHERE admin_id = %s", (data["admin_id"],))
        cur.execute(
            "UPDATE students SET is_active = FALSE, recovery_email = %s WHERE student_id = %s",
            ("student.one@test.local", data["student_id"]),
        )
    db.commit()

    for payload in (
        {"role": "admin", "identifier": "admin@test.local"},
        {
            "role": "student",
            "identifier": data["student_id"],
            "recovery_email": "student.one@test.local",
        },
    ):
        response = client.post(REQUEST_URL, json=payload)
        assert response.status_code == 202
        assert response.json()["email_configured"] is True
    assert outbox == []


def test_new_request_invalidates_previous_unused_token(
    client: TestClient, data: dict[str, Any], outbox: list[OutgoingEmail]
) -> None:
    client.post(REQUEST_URL, json={"role": "admin", "identifier": "admin@test.local"})
    first_token = token_from(outbox)
    client.post(REQUEST_URL, json={"role": "admin", "identifier": "admin@test.local"})
    second_token = token_from(outbox)
    assert first_token != second_token

    assert confirm(client, first_token).status_code == 400
    assert confirm(client, second_token).status_code == 200
    assert confirm(client, second_token).status_code == 400


def test_successful_reset_invalidates_other_outstanding_tokens(
    client: TestClient, data: dict[str, Any], db, outbox: list[OutgoingEmail]
) -> None:
    client.post(REQUEST_URL, json={"role": "admin", "identifier": "admin@test.local"})
    reset_token = token_from(outbox)
    other_token = "other-outstanding-token-0123456789"
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO password_reset_tokens (admin_id, token_hash, expires_at)
            VALUES (%s, %s, CURRENT_TIMESTAMP + INTERVAL '30 minutes')
            """,
            (data["admin_id"], hash_reset_token(other_token)),
        )
    db.commit()

    assert confirm(client, reset_token).status_code == 200
    assert confirm(client, other_token).status_code == 400


def test_issued_token_expires_in_about_thirty_minutes(
    client: TestClient, data: dict[str, Any], db, outbox: list[OutgoingEmail]
) -> None:
    client.post(REQUEST_URL, json={"role": "admin", "identifier": "admin@test.local"})
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT EXTRACT(EPOCH FROM (expires_at - created_at))::int AS lifetime_seconds
            FROM password_reset_tokens
            """
        )
        lifetime = cur.fetchone()["lifetime_seconds"]
    assert 29 * 60 <= lifetime <= 30 * 60 + 5
