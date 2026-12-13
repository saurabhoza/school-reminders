"""Read stored reminders that can be cited from the authorized school archive."""

import re
from datetime import date
from typing import TYPE_CHECKING

from school_reminders.domain.rag_calendar import ArchivedEvent, CalendarEvidence, CalendarSource
from school_reminders.domain.reminder import Reminder

if TYPE_CHECKING:
    from psycopg import Connection


def _quote(item: object) -> str:
    text = item.get("quote") if isinstance(item, dict) else None
    return text if isinstance(text, str) else ""


def read_calendar_evidence(
    connection: "Connection",
    gmail_message_ids: tuple[str, ...],
    *,
    start: date | None = None,
    end: date | None = None,
    newsletter: bool = False,
) -> CalendarEvidence:
    """Load catalogue entries with a direct or independently matched archive source."""
    if not gmail_message_ids:
        return CalendarEvidence((), (), 0)
    with connection.transaction():
        sources = tuple(CalendarSource(*row) for row in connection.execute(
            """
            SELECT a.gmail_message_id, a.sender, a.subject, a.internal_date_ms, a.readable_body,
                   s.processed_at IS NOT NULL
            FROM public.mail_snapshots AS a
            LEFT JOIN public.source_emails AS s USING (gmail_message_id)
            WHERE a.gmail_message_id = ANY(%s::text[])
            ORDER BY a.internal_date_ms DESC, a.gmail_message_id
            """,
            (list(gmail_message_ids),),
        ).fetchall())
        if newsletter:
            latest = next((source for source in sources if re.search(r"\bnewsletter\b", source.subject, re.I)), None)
            sources = (latest,) if latest else ()
        if not sources:
            return CalendarEvidence((), (), 0)

        by_id = {source.gmail_message_id: source for source in sources}
        rows = connection.execute(
            """
            SELECT r.id, r.title, r.event_date, r.event_date_text, r.years, r.classes, r.evidence,
                   r.review_required, s.source_type, s.subject, (s.received_at AT TIME ZONE 'Europe/London')::date,
                   r.status, r.date_evidence, s.gmail_message_id, s.sender
            FROM public.reminders AS r
            JOIN public.source_emails AS s USING (source_key)
            WHERE s.source_type = 'gmail' AND r.status IS DISTINCT FROM 'cancelled'
              AND (s.gmail_message_id = ANY(%s::text[]) OR s.sender = ANY(%s::text[]))
              AND (%s::date IS NULL OR r.event_date IS NULL OR r.event_date BETWEEN %s AND %s)
            ORDER BY r.id
            """,
            (list(by_id), list({source.sender for source in sources}), start, start, end),
        ).fetchall()
    events = []
    unlinked = 0
    for row in rows:
        (
            reminder_id, title, event_date, date_text, years, classes, evidence, review,
            source_type, subject, received_on, status, date_evidence, original_id, sender,
        ) = row
        if not title or not title.strip():
            continue
        quotes = tuple(quote for item in evidence if (quote := _quote(item))) if isinstance(evidence, list) else ()
        date_quote = _quote(date_evidence)
        reminder = Reminder(
            title, event_date, date_text, tuple(years or ()), tuple(classes or ()), quotes,
            bool(review), source_type, subject, received_on,
        )
        resolved_date = reminder.scheduled_date()
        if start is not None and end is not None and resolved_date is not None and not start <= resolved_date <= end:
            continue
        source = by_id.get(original_id)
        if source is None and date_quote:
            # A forwarded/repeated notice can be cited only if one scoped copy
            # from the same sender contains its exact date and a substantive quote.
            copies = [
                item for item in sources
                if item.sender == sender and date_quote in item.body
                and any(len(quote.strip()) >= 20 and quote in item.body for quote in quotes)
            ]
            if len(copies) == 1:
                source = copies[0]
        if source is None:
            unlinked += 1
            continue
        quote = next(
            (text for text in (*quotes, date_quote) if text.strip() and (text in source.body or text in source.subject)),
            None,
        )
        if quote is None:
            unlinked += 1
            continue
        events.append(ArchivedEvent(reminder_id, reminder, status, source, quote[:240]))
    return CalendarEvidence(sources, tuple(events), unlinked)
