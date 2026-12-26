"""Scheduled maintenance endpoints invoked by Vercel Cron.

Vercel sends the project's ``CRON_SECRET`` environment variable in the
``Authorization: Bearer <secret>`` header. When that variable is not configured
the endpoint fails closed with a 404, so a misconfigured deployment can never
expose an unauthenticated cleanup route.
"""

from __future__ import annotations

import hmac
import logging
import os

from fastapi import APIRouter, Depends, Header, HTTPException, status
from psycopg import Connection

from app.db import get_db
from app.services.audit_cleanup import cleanup_previous_month


logger = logging.getLogger("facultyinsight.cron")

router = APIRouter(prefix="/cron", tags=["Cron"])


def require_cron_secret(authorization: str | None = Header(default=None)) -> None:
    secret = os.getenv("CRON_SECRET", "").strip()
    if not secret:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    expected = f"Bearer {secret}"
    if not authorization or not hmac.compare_digest(authorization, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized",
        )


@router.get("/audit-cleanup", dependencies=[Depends(require_cron_secret)])
def audit_cleanup(conn: Connection = Depends(get_db)):
    try:
        return cleanup_previous_month(conn, triggered_by="vercel-cron")
    except Exception:
        logger.exception("Audit log cleanup request failed.")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Audit log cleanup failed. It will be retried on the next scheduled run.",
        )
