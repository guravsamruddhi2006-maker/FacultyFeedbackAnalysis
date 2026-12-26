from __future__ import annotations

import re
from typing import Annotated

from pydantic import AfterValidator, BaseModel


EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# Institutional VTU-style USN: one digit, two-letter college code, two-digit
# admission year, two-letter branch code and three-digit roll number, e.g.
# 4UB26CS001 or 1RV21CS001. API validation enforces this for new input; legacy
# pseudonymised rows already in the database remain readable.
USN_RE = re.compile(r"^[0-9][A-Z]{2}[0-9]{2}[A-Z]{2}[0-9]{3}$")
USN_FORMAT_MESSAGE = (
    "USN must be 10 characters in the format 4UB26CS001 "
    "(1 digit, 2 letters, 2 digits, 2 letters, 3 digits)."
)


def _email(value: str) -> str:
    value = value.strip().lower()
    if not EMAIL_RE.match(value):
        raise ValueError("Enter a valid email address.")
    return value


def validate_usn(value: str) -> str:
    normalized = value.strip().upper()
    if not normalized:
        raise ValueError("USN is required.")
    if not USN_RE.match(normalized):
        raise ValueError(USN_FORMAT_MESSAGE)
    return normalized


def _usn(value: str) -> str:
    return validate_usn(value)


Email = Annotated[str, AfterValidator(_email)]
USN = Annotated[str, AfterValidator(_usn)]


class MessageResponse(BaseModel):
    message: str


class PaginatedResponse(BaseModel):
    items: list
    total: int
    page: int
    page_size: int
