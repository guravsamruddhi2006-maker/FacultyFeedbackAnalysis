"""Password recovery for students, faculty and administrators.

Privacy rules that must not regress:

* the request endpoint always returns the same body and status, whether or not
  an account matched, so it cannot be used to enumerate accounts;
* the response never states that an email was delivered, and it never includes
  a token;
* tokens are hashed at rest, single-use, short-lived and bound to one role and
  account, so a client cannot redirect a reset to another account;
* passwords and tokens are never logged.
"""

from __future__ import annotations

from datetime import datetime
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, status
from psycopg import Connection

from app.core.config import is_https_public_url, settings
from app.core.deps import (
    Principal,
    client_ip,
    password_reset_confirm_limiter,
    password_reset_request_limiter,
)
from app.core.security import (
    hash_password,
    normalize_email,
    normalize_usn,
    validate_password_strength,
)
from app.db import get_db
from app.schemas.password_reset import PasswordResetConfirm, PasswordResetRequest
from app.services import email as email_service
from app.services.audit import write_audit
from app.services.password_reset import (
    GENERIC_MESSAGE,
    ROLE_COLUMNS,
    consume_reset_token,
    count_recent_tokens,
    create_reset_token,
    invalidate_account_tokens,
)

router = APIRouter(prefix="/auth/password-reset", tags=["Password recovery"])

RESET_PATH = "/reset-password"
INVALID_LINK_DETAIL = (
    "This password reset link is invalid or has expired. Request a new one."
)


def send_password_reset_email(
    recipient: str, reset_link: str, expires_at: datetime
) -> bool:
    """Compose and send the reset email. Returns True only on delivery.

    Kept as a module-level function so tests can capture the message without a
    real provider. The token appears only in the email body.
    """
    minutes = settings.password_reset_token_minutes
    subject = "Reset your FacultyInsight password"
    text = (
        "A password reset was requested for your FacultyInsight account.\n\n"
        f"Open this link to choose a new password:\n{reset_link}\n\n"
        f"The link expires in {minutes} minutes and can be used once. "
        "If you did not request this, you can ignore this email; your password "
        "has not changed.\n"
    )
    html = (
        "<p>A password reset was requested for your FacultyInsight account.</p>"
        f'<p><a href="{reset_link}">Choose a new password</a></p>'
        f"<p>The link expires in {minutes} minutes and can be used once. "
        "If you did not request this, you can ignore this email; your password "
        "has not changed.</p>"
    )
    return email_service.send_email(
        email_service.OutgoingEmail(
            to=recipient, subject=subject, text=text, html=html
        )
    )


def _link_base(request: Request) -> str | None:
    """Trusted public base URL for the reset link.

    Only an explicitly configured base is used in production. A forged Host or
    Origin header must never be able to point the emailed link at an attacker,
    and a production link must be HTTPS on a non-local host.
    """
    if settings.password_reset_url_base:
        if settings.app_env == "production" and not is_https_public_url(
            settings.password_reset_url_base
        ):
            return None
        return settings.password_reset_url_base
    if settings.app_env != "production":
        origin = request.headers.get("origin")
        if origin and origin != "null":
            return origin.rstrip("/")
        return "http://localhost:5173"
    return None


def _delivery_ready(request: Request) -> bool:
    return email_service.is_configured() and _link_base(request) is not None


def _resolve_account(
    conn: Connection, payload: PasswordResetRequest
) -> tuple[str, str | int, str] | None:
    """Return (role, account_id, recipient) or None. Never reveals the reason."""
    if payload.role == "student":
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT student_id, recovery_email, is_active
                FROM students WHERE student_id = %s
                """,
                (normalize_usn(payload.identifier),),
            )
            row = cur.fetchone()
        if row is None or not row["is_active"] or not row["recovery_email"]:
            return None
        supplied = normalize_email(payload.recovery_email or "")
        if not supplied or supplied != str(row["recovery_email"]).lower():
            return None
        return "student", row["student_id"], str(row["recovery_email"])

    email = normalize_email(payload.identifier)
    if payload.role == "faculty":
        with conn.cursor() as cur:
            cur.execute(
                "SELECT faculty_id, email, status FROM faculty WHERE email = %s",
                (email,),
            )
            row = cur.fetchone()
        if row is None or row["status"] != "approved":
            return None
        return "faculty", row["faculty_id"], str(row["email"])

    with conn.cursor() as cur:
        cur.execute(
            "SELECT admin_id, email, is_active FROM admins WHERE email = %s",
            (email,),
        )
        row = cur.fetchone()
    if row is None or not row["is_active"]:
        return None
    return "admin", row["admin_id"], str(row["email"])


@router.get("/availability")
def availability(request: Request):
    """Public, non-sensitive status so the UI can be honest about delivery."""
    return {
        "email_configured": _delivery_ready(request),
        "provider": email_service.provider_name(),
        "token_minutes": settings.password_reset_token_minutes,
    }


@router.post(
    "/request",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(password_reset_request_limiter)],
)
def request_password_reset(
    payload: PasswordResetRequest,
    request: Request,
    conn: Connection = Depends(get_db),
):
    ready = _delivery_ready(request)
    # No provider/link means nothing can be delivered. Return the same generic
    # body and do not create a token nobody could receive.
    if not ready:
        return {"message": GENERIC_MESSAGE, "email_configured": False}

    account = _resolve_account(conn, payload)
    if account is None:
        return {"message": GENERIC_MESSAGE, "email_configured": True}

    role, account_id, recipient = account
    if count_recent_tokens(
        conn, role, account_id, settings.password_reset_rate_window_seconds
    ) >= settings.password_reset_account_limit:
        return {"message": GENERIC_MESSAGE, "email_configured": True}

    raw_token, expires_at = create_reset_token(
        conn, role, account_id, client_ip(request)
    )
    base = _link_base(request)
    assert base is not None  # guaranteed by _delivery_ready
    reset_link = f"{base}{RESET_PATH}?token={quote(raw_token)}"
    send_password_reset_email(recipient, reset_link, expires_at)
    # Identical response whether delivery succeeded, failed, or the account
    # did not exist.
    return {"message": GENERIC_MESSAGE, "email_configured": True}


@router.post(
    "/confirm",
    dependencies=[Depends(password_reset_confirm_limiter)],
)
def confirm_password_reset(
    payload: PasswordResetConfirm,
    request: Request,
    conn: Connection = Depends(get_db),
):
    validate_password_strength(payload.new_password)
    with conn.transaction():
        target = consume_reset_token(conn, payload.token)
        if target is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=INVALID_LINK_DETAIL
            )
        role = target["role"]
        account_id = target["account_id"]
        table, id_column = ROLE_COLUMNS[role]
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE {table} SET password_hash = %s WHERE {id_column} = %s",
                (hash_password(payload.new_password), account_id),
            )
            if cur.rowcount != 1:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=INVALID_LINK_DETAIL,
                )
        invalidate_account_tokens(conn, role, account_id)
        write_audit(
            conn,
            Principal(id=str(account_id), role=role, name=""),
            "password.reset",
            entity_type=role,
            entity_id=account_id,
            request=request,
        )
    return {
        "message": "Your password has been reset. Sign in with your new password."
    }
