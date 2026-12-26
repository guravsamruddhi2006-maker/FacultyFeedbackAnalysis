from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator


class FacultySelectionBase(BaseModel):
    subject_code: str = Field(min_length=2, max_length=20)
    academic_year: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}$")
    semester_number: int = Field(ge=1, le=8)
    # Optional only for legacy compatibility. The UI always sends a section;
    # when omitted, the assignment keeps its existing (possibly NULL) section.
    section: Literal["A", "B"] | None = None

    @field_validator("subject_code")
    @classmethod
    def uppercase_code(cls, value: str) -> str:
        return value.strip().upper()


class FacultySelectionCreate(FacultySelectionBase):
    pass


class FacultySelectionUpdate(FacultySelectionBase):
    pass


class FacultySelectionAdminCreate(FacultySelectionBase):
    """Administrator-created faculty/subject/section assignment."""

    faculty_id: int = Field(gt=0)


class FacultySelectionAdminUpdate(FacultySelectionBase):
    """Administrator edit of a faculty/subject/section assignment."""


class FacultySelectionSectionUpdate(BaseModel):
    """Administrator correction of one faculty/subject assignment's section."""

    section: Literal["A", "B"] | None = None


class SubjectRequestCreate(BaseModel):
    subject_code: str = Field(min_length=2, max_length=20)
    subject_name: str = Field(min_length=3, max_length=180)
    semester_number: int = Field(ge=1, le=8)

    @field_validator("subject_code")
    @classmethod
    def uppercase_code(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("subject_name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        return value.strip()
