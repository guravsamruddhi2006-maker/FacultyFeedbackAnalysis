"""Monthly audit-log retention cleanup.

Audit logs are kept for the current calendar month and the previous month's
rows are removed on the first day of the next month. The job is invoked by a
Vercel Cron request (see ``app.api.cron``) and is safe to call repeatedly:

* a unique ``period_key`` row in ``audit_cleanup_runs`` records each month,
* a transaction-scoped advisory lock serialises concurrent invocations,
* a successful run is never repeated,
* a failed run is retried on the next invocation.

Only ``audit_logs`` rows whose ``created_at`` falls inside the previous month's
``[start, end)`` window are deleted. Nothing else is touched.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import psycopg

from app.core.config import settings


logger = logging.getLogger("facultyinsight.audit_cleanup")

_ADVISORY_LOCK_KEY = "facultyinsight_audit_cleanup"
_FRESH_RUN_MINUTES = 15


def resolve_timezone(name: str | None = None) -> ZoneInfo:
    """Return the configured application timezone, falling back to UTC."""
    candidate = name or settings.app_timezone
    try:
        return ZoneInfo(candidate)
    except (ZoneInfoNotFoundError, ValueError):
        logger.warning("Unknown APP_TIMEZONE %r; falling back to UTC.", candidate)
        return ZoneInfo("UTC")


def previous_month_bounds(now: datetime, tz: ZoneInfo) -> tuple[datetime, datetime, str]:
    """Return ``[start, end)`` of the month before ``now`` in ``tz``.

    Both boundaries are timezone-aware instants. Starting from the first
    instant of the current month avoids day-count arithmetic, so month lengths
    and leap years are handled by the calendar itself.
    """
    local_now = now.astimezone(tz)
    current_month_start = local_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if current_month_start.month == 1:
        previous_month_start = current_month_start.replace(
            year=current_month_start.year - 1, month=12
        )
    else:
        previous_month_start = current_month_start.replace(
            month=current_month_start.month - 1
        )
    return previous_month_start, current_month_start, previous_month_start.strftime("%Y-%m")


def next_month_start(now: datetime, tz: ZoneInfo) -> datetime:
    """Return the first instant of the next calendar month in ``tz``."""
    local_now = now.astimezone(tz)
    current_month_start = local_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if current_month_start.month == 12:
        return current_month_start.replace(year=current_month_start.year + 1, month=1)
    return current_month_start.replace(month=current_month_start.month + 1)


def _claim_run(
    conn: psycopg.Connection,
    period_key: str,
    period_start: datetime,
    period_end: datetime,
    triggered_by: str,
) -> tuple[str, dict | None]:
    """Claim the cleanup for one month.

    Returns ``("claimed", row)`` when this caller owns the work,
    ``("succeeded", row)`` when the month was already cleaned, or
    ``("in_progress", row)`` when a fresh run is still executing.
    """
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (_ADVISORY_LOCK_KEY,))
            cur.execute(
                """
                SELECT run_id, status, deleted_count,
                       (started_at > CURRENT_TIMESTAMP - make_interval(mins => %s)) AS is_fresh
                FROM audit_cleanup_runs
                WHERE period_key = %s
                FOR UPDATE
                """,
                (_FRESH_RUN_MINUTES, period_key),
            )
            row = cur.fetchone()
            if row is None:
                cur.execute(
                    """
                    INSERT INTO audit_cleanup_runs
                        (period_key, period_start, period_end, status, triggered_by)
                    VALUES (%s, %s, %s, 'running', %s)
                    RETURNING run_id
                    """,
                    (period_key, period_start, period_end, triggered_by),
                )
                return "claimed", cur.fetchone()
            if row["status"] == "succeeded":
                return "succeeded", row
            if row["status"] == "running" and row["is_fresh"]:
                return "in_progress", row
            # A failed run, or a run abandoned by a crashed process, may retry.
            cur.execute(
                """
                UPDATE audit_cleanup_runs
                SET status = 'running',
                    triggered_by = %s,
                    started_at = CURRENT_TIMESTAMP,
                    finished_at = NULL,
                    error_message = NULL
                WHERE run_id = %s
                RETURNING run_id
                """,
                (triggered_by, row["run_id"]),
            )
            return "claimed", cur.fetchone()


def _delete_previous_month(
    conn: psycopg.Connection, period_start: datetime, period_end: datetime
) -> int:
    """Delete only the rows inside the previous-month window."""
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM audit_logs WHERE created_at >= %s AND created_at < %s",
            (period_start, period_end),
        )
        return cur.rowcount


def _mark_failed(conn: psycopg.Connection, run_id: int, error: BaseException) -> None:
    try:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE audit_cleanup_runs
                    SET status = 'failed',
                        error_message = %s,
                        finished_at = CURRENT_TIMESTAMP
                    WHERE run_id = %s
                    """,
                    (str(error)[:1000], run_id),
                )
    except Exception:
        logger.exception("Could not record audit cleanup failure for run %s.", run_id)


def cleanup_previous_month(
    conn: psycopg.Connection,
    *,
    now: datetime | None = None,
    tz: ZoneInfo | None = None,
    triggered_by: str = "cron",
) -> dict:
    """Delete the previous month's audit logs, idempotently.

    ``now`` and ``tz`` are injectable so the retention window can be tested
    deterministically. The default uses the configured application timezone.
    """
    moment = now or datetime.now(timezone.utc)
    zone = tz or resolve_timezone()
    period_start, period_end, period_key = previous_month_bounds(moment, zone)

    outcome, row = _claim_run(conn, period_key, period_start, period_end, triggered_by)
    if outcome == "succeeded":
        return {
            "status": "skipped",
            "reason": "already_cleaned",
            "period_key": period_key,
            "deleted_count": row["deleted_count"] if row else 0,
        }
    if outcome == "in_progress":
        return {
            "status": "in_progress",
            "period_key": period_key,
            "deleted_count": 0,
        }

    assert row is not None
    run_id = row["run_id"]
    try:
        with conn.transaction():
            deleted = _delete_previous_month(conn, period_start, period_end)
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE audit_cleanup_runs
                    SET status = 'succeeded',
                        deleted_count = %s,
                        finished_at = CURRENT_TIMESTAMP
                    WHERE run_id = %s
                    """,
                    (deleted, run_id),
                )
    except Exception as exc:
        conn.rollback()
        _mark_failed(conn, run_id, exc)
        logger.exception("Audit log cleanup failed for %s.", period_key)
        raise

    logger.info("Audit log cleanup for %s deleted %s row(s).", period_key, deleted)
    return {
        "status": "succeeded",
        "period_key": period_key,
        "period_start": period_start.isoformat(),
        "period_end": period_end.isoformat(),
        "deleted_count": deleted,
    }
