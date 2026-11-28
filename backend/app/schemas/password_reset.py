from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.schemas.common import Email


class PasswordResetRequest(BaseModel):
    role: Literal["student", "faculty", "admin"]
    # USN for students, email address for faculty and administrators.
    identifier: str = Field(min_length=1, max_length=160)
    # Only used for students: the recovery address saved on their account.
    recovery_email: Email | None = None


class PasswordResetConfirm(BaseModel):
    token: str = Field(min_length=16, max_length=200)
    new_password: str
    confirm_password: str

    @model_validator(mode="after")
    def passwords_match(self) -> "PasswordResetConfirm":
        if self.new_password != self.confirm_password:
            raise ValueError("New passwords do not match.")
        return self
