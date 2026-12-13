"""Render scoped event listings and reauthorize their citations."""

from datetime import date, datetime, timezone
from typing import TYPE_CHECKING, Literal
from uuid import NAMESPACE_URL, UUID, uuid5
from zoneinfo import ZoneInfo

from school_reminders.domain.audience import CLASS_YEARS, ROSTER
from school_reminders.domain.parent_scope import ParentScope
from school_reminders.domain.rag_calendar import ArchivedEvent, CalendarQuery
from school_reminders.dto.chat import ChatEvent, ChatEventList, ChatResponse, Citation, CitedEmail
from school_reminders.rag.event_intent import matching_event_titles
from school_reminders.rag.event_repository import read_calendar_evidence
from school_reminders.rag.observability import trace_step

if TYPE_CHECKING:
    from psycopg import Connection


LONDON = ZoneInfo("Europe/London")


def email_received_date(received_ms: str) -> date | None:
    """Interpret Gmail's receipt timestamp as a London calendar date."""
    try:
        received = datetime.fromtimestamp(int(received_ms) / 1000, timezone.utc)
        return received.astimezone(LONDON).date()
    except (ValueError, OverflowError, OSError):
        return None


def _eligible(event: ArchivedEvent, parent: ParentScope, requested_class: str | None) -> bool:
    years = set(event.reminder.years)
    classes = set(event.reminder.classes)
    if requested_class == "Whole school":
        return "Whole school" in years
    if "Whole school" in years:
        return True
    if years and parent.year not in years:
        return False
    allowed_classes = set(ROSTER.get(parent.year, ()))
    school_class = requested_class or parent.school_class
    if school_class:
        return school_class in classes if classes else parent.year in years
    return not classes or bool(classes & allowed_classes)


def requested_audience(audience: str | None, parent: ParentScope) -> str | None:
    """Normalize the model's audience against the school roster and trusted scope."""
    if audience is None:
        return None
    requested = " ".join(audience.casefold().replace("_", " ").split()).removesuffix(" class")
    if requested == "whole school":
        return "Whole school"
    if requested == parent.year.casefold():
        return None
    school_class = next((name for name in CLASS_YEARS if name.casefold() == requested), None)
    if (
        school_class is not None and CLASS_YEARS[school_class] == parent.year
        and (parent.school_class is None or parent.school_class == school_class)
    ):
        return school_class
    raise ValueError("I can list events for your school year or class.")


def _event_citation_id(event: ArchivedEvent) -> UUID:
    return uuid5(NAMESPACE_URL, f"school-reminders:event:{event.source.gmail_message_id}:{event.reminder_id}")


def _event_citation(event: ArchivedEvent) -> Citation:
    source = event.source
    received = email_received_date(source.received_ms)
    return Citation(
        id=_event_citation_id(event),
        title=source.subject.strip()[:160] or "School email",
        quote=event.quote,
        source_kind="email",
        received_date=received,
        email=CitedEmail(subject=source.subject, received_date=received, body=source.body),
    )


def list_events(
    connection: "Connection",
    source_ids: tuple[str, ...],
    parent: ParentScope,
    query: CalendarQuery,
    *,
    today: date,
    requested_class: str | None,
) -> ChatResponse:
    """List eligible events chronologically and report archive processing gaps."""
    with trace_step("supabase.calendar_query") as facts:
        evidence = read_calendar_evidence(
            connection, source_ids, start=query.start, end=query.end, newsletter=query.newsletter,
        )
        facts["source_count"] = len(evidence.sources)
        facts["event_candidate_count"] = len(evidence.events)
        facts["unprocessed_source_count"] = sum(not source.processed for source in evidence.sources)
        facts["unlinked_event_count"] = evidence.unlinked
    if query.newsletter and not evidence.sources:
        return ChatResponse(status="no_evidence", answer="I couldn't identify a newsletter in the school mail archive.")
    if query.newsletter:
        scope = "in the latest archived newsletter"
    elif query.all_dates:
        scope = "in the authorized school archive"
    else:
        scope = f"from {query.start:%d %b %Y} through {query.end:%d %b %Y}"

    candidates = [event for event in evidence.events if _eligible(event, parent, requested_class)]
    if query.category:
        titles = list(dict.fromkeys((event.reminder.title or "").strip() for event in candidates))
        matching = matching_event_titles(query.category, titles)
        candidates = [event for event in candidates if (event.reminder.title or "").strip() in matching]
        scope += f" ({query.category})"
    events: dict[tuple[str, date | None, str], ChatEvent] = {}
    for event in candidates:
        reminder = event.reminder
        title = (reminder.title or "").strip()
        scheduled = reminder.scheduled_date()
        if event.status == "completed" and (scheduled is None or scheduled >= today):
            continue
        group: Literal["upcoming", "past", "undated"] = "undated"
        if scheduled is not None:
            group = "past" if scheduled < today else "upcoming"
        audience = ", ".join((
            *reminder.years, *(name + " class" for name in reminder.classes),
        )) or "Audience unconfirmed"
        if reminder.review_required and (reminder.years or reminder.classes):
            audience += " (review flagged)"
        key = (title.casefold(), scheduled, audience)
        events.setdefault(key, ChatEvent(
            title=title, event_date=scheduled, audience=audience, citation=_event_citation(event), group=group,
        ))

    group_order = {"upcoming": 0, "past": 1, "undated": 2}
    ordered = tuple(sorted(events.values(), key=lambda event: (
        group_order[event.group] if query.all_dates else 0,
        event.event_date is None, event.event_date or date.max, event.title.casefold(), str(event.citation.id),
    )))
    dated_count = sum(event.event_date is not None for event in ordered)
    answer = f"{dated_count} confirmed-date event(s) {scope}."
    if len(ordered) > dated_count:
        answer += " Undated mentions appear separately."
    unprocessed = sum(not source.processed for source in evidence.sources)
    if unprocessed:
        answer += f" {unprocessed} archived email(s) have no saved extraction record, so the list may be incomplete."
    if evidence.unlinked:
        answer += " Some catalogue entries could not be linked to the selected archive."
    return ChatResponse(
        status="answered" if ordered else "no_evidence", answer=answer,
        event_list=ChatEventList(events=ordered, grouped=query.all_dates),
    )


def reopen_event_citation(
    connection: "Connection", source_ids: tuple[str, ...], parent: ParentScope, citation_id: UUID,
) -> Citation | None:
    """Resolve the citation only while its evidence and audience are authorized."""
    events = read_calendar_evidence(connection, source_ids).events
    for event in events:
        if _event_citation_id(event) == citation_id and _eligible(event, parent, None):
            return _event_citation(event)
    return None
