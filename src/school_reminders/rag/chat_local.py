"""Serve archived synthetic museum-trip notices through the local chat API."""

import os
import re
from dataclasses import dataclass
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import FastAPI

from school_reminders.database import connect_database
from school_reminders.rag.chat import ChatRequest, ChatResponse, ChatUnavailable, Citation, ParentScope
from school_reminders.rag.chat_api import create_local_bearer_app
from school_reminders.rag.embeddings import MODEL_ID, embed_passages
from school_reminders.rag.repository import PassageExcerpt, approved_passages_for_mail, hybrid_search_passages

LOCAL_PARENT = ParentScope(household_id="local-sample", year="Year 4")
SAMPLE_TITLE = "Year 4 museum trip"
EVENT = r"(?:the )?(?:year 4 )?(?:(?:oak|maple) class(?:['’]s)? )?museum (?:trip|visit)"
CLASS_PHRASE = re.compile(r"\b(?:oak|maple) class\b")
DATE_QUESTION = r"(?:when is|what (?:date|day) is)"
PACKING_QUESTION = (
    r"(?:what (?:should|do) (?:i|we|my child|the children) (?:need to )?(?:bring|pack|send)"
    r"|do (?:i|we) need to (?:bring|pack|send) (?:food|lunch|a packed lunch))"
)
SAMPLE_QUESTION = re.compile(rf"{DATE_QUESTION} {EVENT}|{PACKING_QUESTION} (?:for|on|to) {EVENT}")
FOLLOW_UP = re.compile(rf"{DATE_QUESTION} it|{PACKING_QUESTION}")
SCOPE_MESSAGE = "Ask about the date or what to bring for the Year 4 museum trip."


@dataclass(frozen=True)
class SamplePassageBackend:
    """Search explicitly configured synthetic sources for the local test identity."""

    gmail_message_ids: tuple[str, ...]

    def _citation_id(self, passage: PassageExcerpt) -> UUID:
        return uuid5(NAMESPACE_URL, f"school-reminders:sample:{passage.gmail_message_id}:{passage.passage_id}")

    def _citation(self, passage: PassageExcerpt) -> Citation:
        return Citation(
            id=self._citation_id(passage), title=SAMPLE_TITLE, quote=passage.body, source_kind="email",
        )

    def answer_for(self, parent: ParentScope, question: ChatRequest) -> ChatResponse:
        """Allow supported school questions before encoding or searching."""
        message = " ".join(question.message.casefold().split()).rstrip("?.!")
        if parent != LOCAL_PARENT:
            return ChatResponse(status="out_of_scope", answer=SCOPE_MESSAGE)
        source_ids = self.gmail_message_ids
        if not SAMPLE_QUESTION.fullmatch(message):
            if not FOLLOW_UP.fullmatch(message):
                return ChatResponse(status="out_of_scope", answer=SCOPE_MESSAGE)
            context_id = question.context_citation_id
            context = self._approved_excerpt(context_id) if context_id is not None else None
            if context is None:
                return ChatResponse(
                    status="clarification_required", answer="Which school event are you asking about?",
                )
            source_ids = (context.gmail_message_id,)
            if message.endswith(" it"):
                message = f"{message.removesuffix(' it')} the {SAMPLE_TITLE}"
            else:
                message = f"{message} for the {SAMPLE_TITLE}"

        try:
            query_vector, = embed_passages([message])
            named_class = CLASS_PHRASE.search(message)
            with connect_database() as connection:
                matches = hybrid_search_passages(
                    connection, message, query_vector, MODEL_ID, limit=1, gmail_message_ids=source_ids,
                    class_phrase=named_class.group() if named_class else None,
                )
            if matches:
                citation = self._citation(matches[0])
                return ChatResponse(status="answered", answer=citation.quote, citations=(citation,))
        except Exception as error:
            raise ChatUnavailable("Could not search the sample passage.") from error
        return ChatResponse(status="no_evidence", answer="I couldn't find an approved passage for the trip.")

    def citation_for(self, parent: ParentScope, citation_id: UUID) -> Citation | None:
        """Recheck source eligibility against Supabase whenever a citation is opened."""
        if parent != LOCAL_PARENT:
            return None
        passage = self._approved_excerpt(citation_id)
        return self._citation(passage) if passage is not None else None

    def _approved_excerpt(self, citation_id: UUID) -> PassageExcerpt | None:
        try:
            with connect_database() as connection:
                for passage in approved_passages_for_mail(connection, self.gmail_message_ids):
                    if self._citation_id(passage) == citation_id:
                        return passage
        except Exception as error:
            raise ChatUnavailable("Could not read the sample citation.") from error
        return None


def create_local_app() -> FastAPI:
    """Start the Supabase-backed preview with a local token and synthetic samples."""
    configured = os.getenv("SCHOOL_CHAT_SAMPLE_GMAIL_IDS") or os.getenv("SCHOOL_CHAT_SAMPLE_GMAIL_ID", "")
    message_ids = tuple(dict.fromkeys(value.strip() for value in configured.split(",")))
    if any(not re.fullmatch(r"synthetic-[a-z0-9-]+", message_id) for message_id in message_ids):
        raise ValueError("Set SCHOOL_CHAT_SAMPLE_GMAIL_ID or SCHOOL_CHAT_SAMPLE_GMAIL_IDS to synthetic message IDs.")
    return create_local_bearer_app(
        token_setting="SCHOOL_CHAT_LOCAL_TOKEN", parent=LOCAL_PARENT, backend=SamplePassageBackend(message_ids),
    )
