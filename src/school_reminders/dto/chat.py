"""Request and response models for the school chat REST API."""

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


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


class ChatEvent(BaseModel):
    """One catalogue entry and its authorized source."""

    title: str
    event_date: date | None
    audience: str
    citation: Citation
    group: Literal["upcoming", "past", "undated"]


class ChatEventList(BaseModel):
    """All matching events in the requested calendar or newsletter scope."""

    events: tuple[ChatEvent, ...]
    grouped: bool = False


class ChatResponse(BaseModel):
    """A displayable answer or an explicit outcome for the UI."""

    status: Literal["answered", "clarification_required", "no_evidence", "out_of_scope"]
    answer: str
    citations: Annotated[tuple[Citation, ...], Field(max_length=3)] = ()
    event_list: ChatEventList | None = None


class ChatError(BaseModel):
    """A public error message safe to display in the client."""

    detail: str


class ChatAccessMode(BaseModel):
    """Local chat settings exposed to the browser."""

    token_required: bool
    calendar_available: bool
