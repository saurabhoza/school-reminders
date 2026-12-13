"""Search authorized Supabase school mail through the local chat API."""

import os
import re
from dataclasses import replace
from datetime import date, datetime
from typing import TYPE_CHECKING
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import FastAPI
from langchain_core.runnables import RunnableBranch, RunnableLambda
from langsmith import tracing_context

from school_reminders.database import connect_database
from school_reminders.domain.audience import CLASS_YEARS
from school_reminders.domain.parent_scope import ParentScope
from school_reminders.domain.rag_calendar import CalendarQuery
from school_reminders.domain.rag_passage import PassageExcerpt
from school_reminders.domain.rag_turn import RagTurn
from school_reminders.dto.chat import ChatRequest, ChatResponse, Citation, CitedEmail
from school_reminders.email.gmail import validate_sender
from school_reminders.rag.calendar_chat import (
    LONDON, email_received_date, list_events, reopen_event_citation, requested_audience,
)
from school_reminders.rag.chat import ChatUnavailable
from school_reminders.rag.chat_api import create_local_chat_app
from school_reminders.rag.embeddings import MODEL_ID, embed_passages
from school_reminders.rag.event_intent import calendar_query
from school_reminders.rag.observability import trace_step
from school_reminders.rag.repository import (
    archived_email_details,
    archived_ids_for_sender,
    hybrid_search_passages,
    passages_for_mail,
)

if TYPE_CHECKING:
    from psycopg import Connection

LOCAL_PARENT = ParentScope(household_id="local-sample", year="Year 4")
CLASS_NAMES = "|".join(re.escape(name.casefold()) for name in CLASS_YEARS)
CLASS_PHRASE = re.compile(rf"\b(?:{CLASS_NAMES}) class\b")
FOLLOW_UP = re.compile(
    r"(?:when|where|what time|how much) (?:is|was) (?:it|that)"
    r"|what (?:should|do) (?:i|we|my child|the children) (?:need to )?(?:bring|pack|send)"
    r"|do (?:i|we) need to (?:bring|pack|send) (?:food|lunch|a packed lunch)"
)
NON_LOOKUP = re.compile(
    r"^(?:please )?(?:write|compose|generate|draft)\s+(?:me\s+)?"
    r"(?:an?\s+)?(?:song|poem|story|essay|script|code)\b"
    r"|\b(?:who else is going|list (?:the )?(?:pupils|children|students)|"
    r"(?:pupil|parent|student) (?:names|phone numbers|addresses)|"
    r"passwords?|access tokens?|medical records)\b"
)


class LocalPassageBackend:
    """Search configured samples or one sender's archive for the local operator."""

    def __init__(self, gmail_message_ids: tuple[str, ...], archive_sender: str | None = None) -> None:
        self.gmail_message_ids = gmail_message_ids
        self.archive_sender = archive_sender
        self._workflow = RunnableLambda(self._route, name="route_question") | RunnableBranch(
            (lambda result: isinstance(result, ChatResponse), RunnableLambda(lambda reply: reply)),
            (
                lambda result: isinstance(result, RagTurn) and result.calendar is not None,
                RunnableLambda(self._list_turn_events, name="list_events"),
            ),
            RunnableLambda(self._search_mail, name="search_school_mail"),
        )

    def _source_ids(self, connection: "Connection") -> tuple[str, ...]:
        with trace_step("supabase.archive_scope") as facts:
            source_ids = (
                archived_ids_for_sender(connection, self.archive_sender) if self.archive_sender
                else self.gmail_message_ids
            )
            facts["source_count"] = len(source_ids)
            return source_ids

    def _citation_id(self, passage: PassageExcerpt) -> UUID:
        return uuid5(NAMESPACE_URL, f"school-reminders:sample:{passage.gmail_message_id}:{passage.passage_id}")

    def _citation(self, connection: "Connection", passage: PassageExcerpt) -> Citation | None:
        with trace_step("supabase.citation_source") as facts:
            details = archived_email_details(connection, passage)
            facts["found"] = details is not None
        if details is None:
            return None
        email = CitedEmail(
            subject=details.subject, received_date=email_received_date(details.received_ms), body=details.body,
        )
        return Citation(
            id=self._citation_id(passage), title=details.subject.strip()[:160] or "School email",
            quote=passage.body, source_kind="email",
            received_date=email.received_date, email=email,
        )

    def answer_for(self, parent: ParentScope, question: ChatRequest) -> ChatResponse:
        """Run the LangChain workflow with an explicitly redacted tracing path."""
        message = " ".join(question.message.casefold().split()).rstrip("?.!")
        turn = RagTurn(parent, message, datetime.now(LONDON).date(), question.context_citation_id)
        # Runnable inputs and outputs can contain school mail. Export only the manual spans.
        with tracing_context(enabled=False):
            return self._workflow.invoke(turn)

    def _route(self, turn: RagTurn) -> RagTurn | ChatResponse:
        with trace_step("chat.route_question") as facts:
            if turn.parent != LOCAL_PARENT or NON_LOOKUP.search(turn.message):
                facts["route"] = "out_of_scope"
                return ChatResponse(status="out_of_scope", answer="I can look up information in school mail.")
            follow_up = FOLLOW_UP.fullmatch(turn.message) is not None
            if not re.search(r"\w", turn.message) or (follow_up and turn.context_id is None):
                facts["route"] = "clarify"
                return ChatResponse(status="clarification_required", answer="Which school topic or event do you mean?")
            try:
                calendar = None if follow_up else calendar_query(turn.message, turn.today)
            except ValueError:
                facts["route"] = "clarify"
                return ChatResponse(status="clarification_required", answer="Which events or date range do you mean?")
            except (ImportError, OSError) as error:
                raise ChatUnavailable("The local calendar router is unavailable.") from error
            facts["route"] = "calendar" if calendar is not None else "mail"
            return replace(turn, follow_up=follow_up, calendar=calendar)

    def _list_turn_events(self, turn: RagTurn) -> ChatResponse:
        assert turn.calendar is not None
        return self._calendar_response(turn.parent, turn.calendar, turn.today)

    def _search_mail(self, turn: RagTurn) -> ChatResponse:
        message = turn.message
        named_class = CLASS_PHRASE.search(message)
        try:
            with trace_step("chat.search_school_mail"):
                with _connect_archive() as connection:
                    source_ids = self._source_ids(connection)
                    if turn.follow_up and turn.context_id is not None:
                        context = self._scoped_excerpt(connection, turn.context_id, source_ids)
                        if context is None:
                            return ChatResponse(
                                status="clarification_required", answer="Which school topic or event do you mean?",
                            )
                        source_ids = (context.gmail_message_id,)
                        message = f"{message} {context.body[:120].casefold()}"
                    with trace_step("model.embed_query", model=MODEL_ID, run_type="embedding"):
                        query_vector, = embed_passages([message], truncate=True)
                    with trace_step("supabase.hybrid_search", run_type="retriever") as facts:
                        matches = hybrid_search_passages(
                            connection, message, query_vector, MODEL_ID, limit=1, gmail_message_ids=source_ids,
                            class_phrase=named_class.group() if named_class else None,
                        )
                        facts["match_count"] = len(matches)
                    if matches:
                        citation = self._citation(connection, matches[0])
                        if citation is not None:
                            return ChatResponse(status="answered", answer=citation.quote, citations=(citation,))
        except Exception as error:
            raise ChatUnavailable("Could not search the school mail archive.") from error
        return ChatResponse(status="no_evidence", answer="I couldn't find a relevant passage in the school mail archive.")

    def all_events_for(self, parent: ParentScope) -> ChatResponse:
        """Open the same calendar action directly with an unbounded date scope."""
        return self._calendar_response(parent, CalendarQuery(), datetime.now(LONDON).date())

    def _calendar_response(self, parent: ParentScope, query: CalendarQuery, today: date) -> ChatResponse:
        if parent != LOCAL_PARENT:
            return ChatResponse(status="out_of_scope", answer="I can list events for your school year or class.")
        try:
            school_class = requested_audience(query.audience, parent)
        except ValueError as error:
            return ChatResponse(status="out_of_scope", answer=str(error))
        try:
            with trace_step("chat.list_events"), _connect_archive() as connection:
                return list_events(
                    connection, self._source_ids(connection), parent, query, today=today, requested_class=school_class,
                )
        except Exception as error:
            raise ChatUnavailable("Could not list events from the school archive.") from error

    def citation_for(self, parent: ParentScope, citation_id: UUID) -> Citation | None:
        """Recheck source eligibility against Supabase whenever a citation is opened."""
        if parent != LOCAL_PARENT:
            return None
        try:
            with _connect_archive() as connection:
                source_ids = self._source_ids(connection)
                passage = self._scoped_excerpt(connection, citation_id, source_ids)
                if passage is not None:
                    return self._citation(connection, passage)
                return reopen_event_citation(connection, source_ids, parent, citation_id)
        except Exception as error:
            raise ChatUnavailable("Could not read the school mail citation.") from error

    def _scoped_excerpt(
        self, connection: "Connection", citation_id: UUID, source_ids: tuple[str, ...],
    ) -> PassageExcerpt | None:
        with trace_step("supabase.citation_lookup") as facts:
            for passage in passages_for_mail(connection, source_ids):
                if self._citation_id(passage) == citation_id:
                    facts["found"] = True
                    return passage
            facts["found"] = False
        return None


def _connect_archive() -> "Connection":
    with trace_step("supabase.connect"):
        return connect_database()


def create_local_app() -> FastAPI:
    """Start the local preview for synthetic or explicitly authorized archive sources."""
    archive_sender = os.getenv("SCHOOL_CHAT_ARCHIVE_SENDER", "").strip()
    configured = os.getenv("SCHOOL_CHAT_SAMPLE_GMAIL_IDS") or os.getenv("SCHOOL_CHAT_SAMPLE_GMAIL_ID", "")
    message_ids = () if archive_sender else tuple(dict.fromkeys(value.strip() for value in configured.split(",")))
    if archive_sender:
        archive_sender = validate_sender(archive_sender)
    elif any(not re.fullmatch(r"synthetic-[a-z0-9-]+", message_id) for message_id in message_ids):
        raise ValueError("Set SCHOOL_CHAT_SAMPLE_GMAIL_ID or SCHOOL_CHAT_SAMPLE_GMAIL_IDS to synthetic message IDs.")
    token_setting = None if os.getenv("SCHOOL_CHAT_LOCAL_NO_AUTH") == "1" else "SCHOOL_CHAT_LOCAL_TOKEN"
    backend = LocalPassageBackend(message_ids, archive_sender or None)
    return create_local_chat_app(
        token_setting=token_setting, parent=LOCAL_PARENT, loopback_only=bool(archive_sender),
        backend=backend, event_listing=backend.all_events_for,
    )
