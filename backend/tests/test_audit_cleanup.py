"""Monthly audit-log retention cleanup.

These tests exercise the service directly with fixed clocks and the HTTP
surface (cron authentication and the administrator retention summary).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.core.deps import Principal
from app.services import audit_cleanup
from app.services.audit import write_audit
from app.services.audit_cleanup import (
    cleanup_previous_month,
    next_month_start,
    previous_month_bounds,
)

IST = ZoneInfo("Asia/Kolkata")
UTC = timezone.utc


def _insert_audit(
    conn: psycopg.Connection,
    created_at: datetime,
    action: str = "test.event",
) -> int:
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO audit_logs (actor_role, actor_id, action, created_at)
                VALUES ('admin', '1', %s, %s)
                RETURNING log_id
                """,
                (action, created_at),
            )
            return cur.fetchone()["log_id"]


def _audit_actions(conn: psycopg.Connection) -> list[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT action FROM audit_logs ORDER BY log_id")
        return [row["action"] for row in cur.fetchall()]


def _cleanup_rows(conn: psycopg.Connection) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM audit_cleanup_runs ORDER BY run_id")
        return list(cur.fetchall())


def test_previous_month_bounds_handles_year_boundary() -> None:
    now = datetime(2027, 1, 15, 12, 0, tzinfo=IST)
    start, end, key = previous_month_bounds(now, IST)
    assert key == "2026-12"
    assert start == datetime(2026, 12, 1, 0, 0, tzinfo=IST)
    assert end == datetime(2027, 1, 1, 0, 0, tzinfo=IST)


@pytest.mark.parametrize(
    ("year", "expected_days"),
    ((2027, 28), (2028, 29)),
)
def test_previous_month_bounds_handles_february(year: int, expected_days: int) -> None:
    now = datetime(year, 3, 1, 0, 0, tzinfo=IST)
    start, end, key = previous_month_bounds(now, IST)
    assert key == f"{year}-02"
    assert start == datetime(year, 2, 1, 0, 0, tzinfo=IST)
    assert end == datetime(year, 3, 1, 0, 0, tzinfo=IST)
    assert (end - start).days == expected_days


def test_next_month_start_rolls_over_the_year() -> None:
    assert next_month_start(datetime(2026, 12, 15, tzinfo=IST), IST) == datetime(
        2027, 1, 1, tzinfo=IST
    )
    assert next_month_start(datetime(2026, 6, 1, tzinfo=IST), IST) == datetime(
        2026, 7, 1, tzinfo=IST
    )


def test_cleanup_deletes_only_the_previous_month(db: psycopg.Connection) -> None:
    now = datetime(2026, 12, 1, 0, 0, tzinfo=IST)
    previous_start = datetime(2026, 11, 1, 0, 0, tzinfo=IST)
    current_start = datetime(2026, 12, 1, 0, 0, tzinfo=IST)

    _insert_audit(db, previous_start - timedelta(seconds=1), "older.month")
    _insert_audit(db, previous_start, "previous.start")
    _insert_audit(db, current_start - timedelta(seconds=1), "previous.end")
    _insert_audit(db, current_start, "current.start")
    _insert_audit(db, current_start + timedelta(seconds=1), "current.now")

    result = cleanup_previous_month(db, now=now, tz=IST)

    assert result["status"] == "succeeded"
    assert result["period_key"] == "2026-11"
    assert result["deleted_count"] == 2
    assert _audit_actions(db) == ["older.month", "current.start", "current.now"]
    rows = _cleanup_rows(db)
    assert len(rows) == 1
    assert rows[0]["status"] == "succeeded"
    assert rows[0]["deleted_count"] == 2


def test_cleanup_is_idempotent_for_duplicate_execution(db: psycopg.Connection) -> None:
    now = datetime(2026, 12, 1, 0, 0, tzinfo=IST)
    _insert_audit(db, datetime(2026, 11, 15, 12, 0, tzinfo=IST))

    first = cleanup_previous_month(db, now=now, tz=IST)
    second = cleanup_previous_month(db, now=now, tz=IST)

    assert first["status"] == "succeeded"
    assert first["deleted_count"] == 1
    assert second["status"] == "skipped"
    assert second["deleted_count"] == 1
    assert _audit_actions(db) == []
    assert len(_cleanup_rows(db)) == 1


def test_cleanup_skips_a_fresh_in_progress_run(db: psycopg.Connection) -> None:
    now = datetime(2026, 12, 1, 0, 0, tzinfo=IST)
    start, end, key = previous_month_bounds(now, IST)
    with db.transaction():
        with db.cursor() as cur:
            cur.execute(
                """
                INSERT INTO audit_cleanup_runs
                    (period_key, period_start, period_end, status, triggered_by)
                VALUES (%s, %s, %s, 'running', 'test')
                """,
                (key, start, end),
            )
    _insert_audit(db, start + timedelta(days=1))

    result = cleanup_previous_month(db, now=now, tz=IST)

    assert result["status"] == "in_progress"
    assert result["deleted_count"] == 0
    assert _audit_actions(db) == ["test.event"]


def test_cleanup_records_failure_and_retries(
    db: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime(2026, 12, 1, 0, 0, tzinfo=IST)
    _insert_audit(db, datetime(2026, 11, 15, 12, 0, tzinfo=IST))

    original = audit_cleanup._delete_previous_month
    attempts = {"count": 0}

    def flaky_delete(conn, start, end):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RuntimeError("simulated delete failure")
        return original(conn, start, end)

    monkeypatch.setattr(audit_cleanup, "_delete_previous_month", flaky_delete)

    with pytest.raises(RuntimeError, match="simulated delete failure"):
        cleanup_previous_month(db, now=now, tz=IST)

    failed = _cleanup_rows(db)
    assert len(failed) == 1
    assert failed[0]["status"] == "failed"
    assert "simulated delete failure" in failed[0]["error_message"]
    assert _audit_actions(db) == ["test.event"]

    retried = cleanup_previous_month(db, now=now, tz=IST)

    assert retried["status"] == "succeeded"
    assert retried["deleted_count"] == 1
    assert _audit_actions(db) == []
    rows = _cleanup_rows(db)
    assert len(rows) == 1
    assert rows[0]["status"] == "succeeded"


def test_cleanup_uses_the_application_timezone(db: psycopg.Connection) -> None:
    # 19:00 UTC on 31 Dec is 00:30 IST on 1 Jan, so the previous IST month is
    # December while the previous UTC month is November.
    now = datetime(2026, 12, 31, 19, 0, tzinfo=UTC)
    _insert_audit(
        db,
        datetime(2026, 11, 30, 23, 30, tzinfo=UTC),  # 1 Dec 05:00 IST -> delete
        "december.in.ist",
    )
    _insert_audit(
        db,
        datetime(2026, 12, 31, 20, 0, tzinfo=UTC),  # 1 Jan 01:30 IST -> preserve
        "january.in.ist",
    )

    result = cleanup_previous_month(db, now=now, tz=IST)

    assert result["period_key"] == "2026-12"
    assert result["deleted_count"] == 1
    assert _audit_actions(db) == ["january.in.ist"]


def test_new_audit_records_are_written_after_cleanup(db: psycopg.Connection) -> None:
    now = datetime(2026, 12, 1, 0, 0, tzinfo=IST)
    _insert_audit(db, datetime(2026, 11, 15, 12, 0, tzinfo=IST))

    cleanup_previous_month(db, now=now, tz=IST)

    with db.transaction():
        write_audit(
            db,
            Principal(id="1", role="admin", name="Test Administrator"),
            "test.after_cleanup",
        )

    assert _audit_actions(db) == ["test.after_cleanup"]


def test_cron_endpoint_is_disabled_without_a_secret(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CRON_SECRET", raising=False)
    response = client.get("/api/cron/audit-cleanup")
    assert response.status_code == 404


def test_cron_endpoint_rejects_an_invalid_secret(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CRON_SECRET", "test-cron-secret")
    response = client.get(
        "/api/cron/audit-cleanup",
        headers={"Authorization": "Bearer wrong-secret"},
    )
    assert response.status_code == 401


def test_cron_endpoint_cleans_the_previous_month(
    client: TestClient, db: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CRON_SECRET", "test-cron-secret")
    now = datetime.now(UTC)
    start, _, _ = previous_month_bounds(now, IST)
    _insert_audit(db, start + timedelta(days=1))

    response = client.get(
        "/api/cron/audit-cleanup",
        headers={"Authorization": "Bearer test-cron-secret"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "succeeded"
    assert response.json()["deleted_count"] == 1
    assert _audit_actions(db) == []


def test_admin_cleanup_status_requires_an_administrator(
    client: TestClient,
    faculty_a_headers: dict,
    admin_headers: dict,
) -> None:
    denied = client.get("/api/admin/audit-cleanup")
    assert denied.status_code in {401, 403}

    forbidden = client.get("/api/admin/audit-cleanup", headers=faculty_a_headers)
    assert forbidden.status_code == 403

    allowed = client.get("/api/admin/audit-cleanup", headers=admin_headers)
    assert allowed.status_code == 200, allowed.text
    payload = allowed.json()
    assert set(payload) == {"last_cleanup", "next_cleanup_at", "cleanup_due", "timezone"}
    assert payload["last_cleanup"] is None
    assert payload["cleanup_due"] is True
    assert payload["timezone"] == "Asia/Kolkata"


def test_existing_audit_log_endpoint_still_lists_recorded_actions(
    client: TestClient, data: dict, admin_headers: dict
) -> None:
    created = client.post(
        "/api/admin/students",
        headers=admin_headers,
        json={
            "student_id": "4UB26CS099",
            "name": "Audit Retention Student",
            "department_id": data["department_id"],
            "password": "Student1Pass",
        },
    )
    assert created.status_code == 201, created.text

    response = client.get("/api/admin/audit-logs", headers=admin_headers)
    assert response.status_code == 200, response.text
    actions = {item["action"] for item in response.json()["items"]}
    assert "student.create" in actions
