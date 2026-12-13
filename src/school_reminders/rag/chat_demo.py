"""Build a local chat API backed by synthetic school examples for UI development."""

from datetime import date
from uuid import UUID

from fastapi import FastAPI

from school_reminders.domain.parent_scope import ParentScope
from school_reminders.dto.chat import ChatRequest, ChatResponse, Citation, CitedEmail
from school_reminders.rag.chat_api import create_local_chat_app

DEMO_PARENT = ParentScope(household_id="demo", year="Year 4")
TRIP_BODY = "Year 4 will visit the museum on 22 January 2027. Please bring a packed lunch."
TRIP = Citation(
    id=UUID("6aa30913-d4c0-4360-aeb2-556a61b599c1"),
    title="Year 4 museum trip",
    quote=TRIP_BODY,
    source_kind="email",
    received_date=date(2026, 12, 10),
    email=CitedEmail(subject="Year 4 museum trip", received_date=date(2026, 12, 10), body=TRIP_BODY),
)


class DemoChatBackend:
    """Exercise the chat contract with scripted questions and one synthetic excerpt."""

    def answer_for(self, parent: ParentScope, question: ChatRequest) -> ChatResponse:
        """Answer demo questions and check access to any supplied context."""
        message = " ".join(question.message.casefold().split()).rstrip("?.!")
        if parent != DEMO_PARENT:
            return ChatResponse(status="out_of_scope", answer="Ask about a school notice for your year or class.")
        if message == "when is the museum trip":
            return ChatResponse(status="answered", answer="The museum trip is on 22 January 2027.", citations=(TRIP,))
        if message == "what should i bring":
            if question.context_citation_id is not None:
                citation = self.citation_for(parent, question.context_citation_id)
                if citation is not None:
                    return ChatResponse(status="answered", answer="Please bring a packed lunch.", citations=(citation,))
            return ChatResponse(status="clarification_required", answer="Which school event are you asking about?")
        if message == "when is sports day":
            return ChatResponse(status="no_evidence", answer="I couldn't find a verified sports day date.")
        return ChatResponse(status="out_of_scope", answer="Ask about a school notice for your year or class.")

    def citation_for(self, parent: ParentScope, citation_id: UUID) -> Citation | None:
        """Make the synthetic excerpt available only to the demo household."""
        if parent == DEMO_PARENT and citation_id == TRIP.id:
            return TRIP
        return None


def create_demo_app() -> FastAPI:
    """Start the synthetic service with a local development bearer token."""
    return create_local_chat_app(
        token_setting="SCHOOL_CHAT_DEMO_TOKEN", parent=DEMO_PARENT, backend=DemoChatBackend(),
    )
