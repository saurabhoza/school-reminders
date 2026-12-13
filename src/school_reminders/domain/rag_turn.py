"""Values passed between the chat routing and retrieval stages."""

from dataclasses import dataclass
from datetime import date
from uuid import UUID

from school_reminders.domain.parent_scope import ParentScope
from school_reminders.domain.rag_calendar import CalendarQuery


@dataclass(frozen=True)
class RagTurn:
    """An authorized chat turn and the retrieval action selected for it."""

    parent: ParentScope
    message: str
    today: date
    context_id: UUID | None
    follow_up: bool = False
    calendar: CalendarQuery | None = None
