"""Contract between the chat API and a scoped evidence backend."""

from typing import Protocol
from uuid import UUID

from school_reminders.domain.parent_scope import ParentScope
from school_reminders.dto.chat import ChatEvent, ChatEventList, ChatRequest, ChatResponse, Citation, CitedEmail

# Keep the earlier Python imports available to callers of the chat contract.
__all__ = [
    "ChatBackend", "ChatEvent", "ChatEventList", "ChatRequest", "ChatResponse",
    "ChatUnavailable", "Citation", "CitedEmail", "ParentScope",
]


class ChatUnavailable(Exception):
    """The backend could not complete an operation."""


class ChatBackend(Protocol):
    """Serve only content authorized for the supplied household and audience."""

    def answer_for(self, parent: ParentScope, question: ChatRequest) -> ChatResponse:
        """Check request scope before retrieval and reauthorize any follow-up context."""
        ...

    def citation_for(self, parent: ParentScope, citation_id: UUID) -> Citation | None:
        """Return the currently authorized excerpt, or None if absent or withheld."""
        ...
