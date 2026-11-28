"""Stored reminders and the calendar week covered by a digest."""

from dataclasses import dataclass
from datetime import date, timedelta

from school_reminders.domain.calendar_date import parse_calendar_date


@dataclass(frozen=True)
class SchoolWeek:
    """A Monday-to-Sunday range of local calendar dates."""

    start: date

    def __post_init__(self) -> None:
        if self.start.weekday() != 0:
            raise ValueError("Week start must be a Monday.")
        if self.start > date.max - timedelta(days=6):
            raise ValueError("Week end is outside the supported date range.")

    @classmethod
    def upcoming(cls, today: date) -> "SchoolWeek":
        """Return the week starting on the next Monday, including today if Monday."""
        return cls(today + timedelta(days=-today.weekday() % 7))

    @property
    def end(self) -> date:
        """Return the Sunday at the end of this week."""
        return self.start + timedelta(days=6)


@dataclass(frozen=True)
class Reminder:
    """An event, its scope and exact evidence, and the linked source's metadata."""

    title: str | None
    event_date: date | None
    event_date_text: str | None
    years: tuple[str, ...]
    classes: tuple[str, ...]
    evidence: tuple[str, ...]
    review_required: bool
    source_type: str | None
    source_subject: str | None
    source_received_on: date | None

    def scheduled_date(self) -> date | None:
        """Prefer the saved calendar date and resolve older date-text-only rows."""
        if self.event_date is not None:
            return self.event_date
        parsed = parse_calendar_date(self.event_date_text or "")
        return parsed.resolve(self.source_received_on) if parsed is not None else None
