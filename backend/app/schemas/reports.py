from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator


class FacultyReportGenerate(BaseModel):
    """Scope for generating one faculty member's semester report.

    Exactly one owner must be supplied: a live/approved ``faculty_id`` or a
    historical ``former_faculty_id``. Former-faculty reports are admin-only
    historical documents and cannot be sent to a deleted account.
    """

    faculty_id: int | None = Field(default=None, gt=0)
    former_faculty_id: int | None = Field(default=None, gt=0)
    academic_year: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}$")
    semester_number: int = Field(ge=1, le=8)
    section: Literal["A", "B"] | None = None

    @model_validator(mode="after")
    def one_owner(self) -> "FacultyReportGenerate":
        owners = int(self.faculty_id is not None) + int(
            self.former_faculty_id is not None
        )
        if owners != 1:
            raise ValueError(
                "Provide exactly one of faculty_id or former_faculty_id."
            )
        return self
