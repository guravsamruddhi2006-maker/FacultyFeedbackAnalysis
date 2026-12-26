"""Section A/B helpers shared by the API, services and reports.

A section belongs to a faculty/subject/year/semester assignment and to the
matching class roster, never to a faculty account. Legacy rows may have a NULL
section until an administrator verifies them. NULL is *never* treated as
section A: matching helpers below allow the legacy side through while the
database still stores the real value, so existing records keep working without
silently moving students into A.
"""

from __future__ import annotations

VALID_SECTIONS = ("A", "B")


def normalize_section(value: str | None) -> str | None:
    """Return a canonical section or ``None`` for an unspecified legacy value."""
    if value is None:
        return None
    cleaned = str(value).strip().upper()
    if not cleaned:
        return None
    if cleaned not in VALID_SECTIONS:
        raise ValueError("Section must be A or B.")
    return cleaned


def legacy_section_match(left: str, right: str) -> str:
    """SQL fragment that matches two section columns, tolerating legacy NULLs.

    When both sides are known they must be equal. When either side is NULL the
    comparison falls through so an unverified legacy row stays visible instead
    of being silently reclassified.
    """
    return f"({left} IS NULL OR {right} IS NULL OR {left} = {right})"


def section_filter(column: str, section: str | None) -> tuple[str, list[str]]:
    """Optional ``column = section`` filter plus its parameters."""
    if section is None:
        return "TRUE", []
    return f"{column} = %s", [section]
