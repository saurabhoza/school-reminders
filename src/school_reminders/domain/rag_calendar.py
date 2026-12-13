"""Calendar filters and event evidence from the school mail archive."""

from dataclasses import dataclass
from datetime import date

from school_reminders.domain.reminder import Reminder


@dataclass(frozen=True)
class CalendarQuery:
    """Validated calendar filters. An unbounded query lists the authorized catalogue."""

    start: date | None = None
    end: date | None = None
    newsletter: bool = False
    category: str | None = None
    audience: str | None = None

    @property
    def all_dates(self) -> bool:
        return self.start is None and self.end is None and not self.newsletter


@dataclass(frozen=True)
class CalendarSource:
    """An archived email and its reminder extraction status."""

    gmail_message_id: str
    sender: str
    subject: str
    received_ms: str
    body: str
    processed: bool


@dataclass(frozen=True)
class ArchivedEvent:
    """A stored reminder with a verified quote from an archived email."""

    reminder_id: int
    reminder: Reminder
    status: str | None
    source: CalendarSource
    quote: str


@dataclass(frozen=True)
class CalendarEvidence:
    """Calendar sources, supported events, and the count still lacking a link."""

    sources: tuple[CalendarSource, ...]
    events: tuple[ArchivedEvent, ...]
    unlinked: int
