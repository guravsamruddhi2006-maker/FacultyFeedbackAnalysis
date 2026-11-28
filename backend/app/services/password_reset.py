"""Single-use, hashed password-reset tokens.

Raw tokens never touch the database: only ``sha256`` hex digests are stored.
Each row is bound to exactly one account through a foreign key, so a token can
never be replayed against a different role or account. Consumption is a single
atomic ``UPDATE`` guarded by ``used_at IS NULL`` and ``expires_at > now()``.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

import psycopg

from app.core.config import settings

# role -> (table, primary-key column)
ROLE_COLUMNS: dict[str, tuple[str, str]] = {
    "student": ("students", "student_id"),
    "faculty": ("faculty", "faculty_id"),
    "admin": ("admins", "admin_id"),
}

GENERIC_MESSAGE = (
    "If an account matches the information provided, "
    "password recovery instructions will be sent."
)


def hash_reset_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def count_recent_tokens(
    conn: psycopg.Connection,
    role: str,
    account_id: str | int,
    window_seconds: int,
) -> int:
    _, column = ROLE_COLUMNS[role]
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT COUNT(*)::int AS count
            FROM password_reset_tokens
            WHERE {column} = %s
              AND created_at > CURRENT_TIMESTAMP - (%s * INTERVAL '1 second')
            """,
            (account_id, window_seconds),
        )
        return int(cur.fetchone()["count"])


def create_reset_token(
    conn: psycopg.Connection,
    role: str,
    account_id: str | int,
    request_ip: str | None = None,
) -> tuple[str, datetime]:
    """Create a token for one account and invalidate its older unused tokens."""
    _, column = ROLE_COLUMNS[role]
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(
        minutes=settings.password_reset_token_minutes
    )
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE password_reset_tokens
                SET used_at = CURRENT_TIMESTAMP
                WHERE {column} = %s AND used_at IS NULL
                """,
                (account_id,),
            )
            cur.execute(
                f"""
                INSERT INTO password_reset_tokens
                    ({column}, token_hash, expires_at, request_ip)
                VALUES (%s, %s, %s, %s)
                """,
                (account_id, hash_reset_token(token), expires_at, request_ip),
            )
    return token, expires_at


def consume_reset_token(
    conn: psycopg.Connection, raw_token: str
) -> dict[str, str] | None:
    """Atomically mark a token used and return its owner.

    The caller must run this inside the same transaction as the password update
    so a crash can never burn a token without changing the password.
    """
    if not raw_token:
        return None
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE password_reset_tokens
            SET used_at = CURRENT_TIMESTAMP
            WHERE token_hash = %s
              AND used_at IS NULL
              AND expires_at > CURRENT_TIMESTAMP
            RETURNING student_id, faculty_id, admin_id
            """,
            (hash_reset_token(raw_token),),
        )
        row = cur.fetchone()
    if row is None:
        return None
    if row["student_id"] is not None:
        return {"role": "student", "account_id": row["student_id"]}
    if row["faculty_id"] is not None:
        return {"role": "faculty", "account_id": str(row["faculty_id"])}
    return {"role": "admin", "account_id": str(row["admin_id"])}


def invalidate_account_tokens(
    conn: psycopg.Connection, role: str, account_id: str | int
) -> None:
    _, column = ROLE_COLUMNS[role]
    with conn.cursor() as cur:
        cur.execute(
            f"""
            UPDATE password_reset_tokens
            SET used_at = CURRENT_TIMESTAMP
            WHERE {column} = %s AND used_at IS NULL
            """,
            (account_id,),
        )
