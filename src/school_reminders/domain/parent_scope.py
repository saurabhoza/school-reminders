"""Authorized household and school audience for chat."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ParentScope:
    """Household and school audience resolved by trusted authentication."""

    household_id: str
    year: str
    school_class: str | None = None
