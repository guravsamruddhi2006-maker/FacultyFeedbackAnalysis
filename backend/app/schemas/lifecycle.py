from __future__ import annotations

from pydantic import BaseModel, Field, model_validator


class LifecycleReason(BaseModel):
    """Reason supplied when confirming graduation or departure."""

    reason: str = Field(min_length=5, max_length=500)


class DeidentifyRequest(BaseModel):
    """Explicit confirmation payload for permanent deletion (legacy route name).

    ``export_id`` must match a successful export performed by the same
    administrator shortly before this call, and ``confirmation`` must repeat the
    current identifier (USN or email) exactly. ``acknowledge_history`` is a
    deliberate double-check that the admin understands historical feedback is
    preserved without the account identity and that deletion cannot be undone.
    """

    export_id: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9-]+$")
    confirmation: str = Field(min_length=1, max_length=160)
    reason: str = Field(min_length=5, max_length=500)
    acknowledge_history: bool

    @model_validator(mode="after")
    def require_acknowledgement(self) -> "DeidentifyRequest":
        if not self.acknowledge_history:
            raise ValueError(
                "Confirm that historical feedback and analytics are preserved and that "
                "permanent deletion cannot be undone."
            )
        return self


class LegacyCleanupRequest(DeidentifyRequest):
    """Explicit confirmation for cleaning up a legacy Phase 1 pseudonymised row.

    In addition to the export, confirmation and history acknowledgement required
    for every permanent deletion, the administrator must explicitly confirm
    that the legacy preview dependencies were reviewed.
    """

    acknowledge_dependencies: bool

    @model_validator(mode="after")
    def require_dependency_acknowledgement(self) -> "LegacyCleanupRequest":
        if not self.acknowledge_dependencies:
            raise ValueError(
                "Review the legacy preview dependency counts and confirm them before cleanup."
            )
        return self
