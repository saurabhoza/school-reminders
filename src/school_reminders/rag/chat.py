"""Contract between the chat API and a scoped evidence backend."""

from dataclasses import dataclass
from datetime import date
from typing import Annotated, Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


@dataclass(frozen=True)
class ParentScope:
    """Household and school audience resolved by trusted authentication."""

    household_id: str
    year: str
    school_class: str | None = None


class ChatRequest(BaseModel):
    """One message with an optional citation from an earlier turn."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    context_citation_id: UUID | None = None


class CitedEmail(BaseModel):
    """Archived email details available for an authorized citation."""

    model_config = ConfigDict(frozen=True)

    subject: str
    received_date: date | None
    body: str | None


class Citation(BaseModel):
    """A display title and exact quote with an opaque reference."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    title: Annotated[str, Field(min_length=1, max_length=160)]
    quote: Annotated[str, Field(min_length=1, max_length=240)]
    source_kind: Literal["email", "newsletter"]
    received_date: date | None = None
    email: CitedEmail | None = None


class ChatResponse(BaseModel):
    """A displayable answer or an explicit outcome for the UI."""

    status: Literal["answered", "clarification_required", "no_evidence", "out_of_scope"]
    answer: str
    citations: Annotated[tuple[Citation, ...], Field(max_length=3)] = ()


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
