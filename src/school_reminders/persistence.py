"""Read and write stored reminders and their source email records."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date, datetime, timezone
from typing import TYPE_CHECKING

from school_reminders.database import DatabaseConnectionError as DatabaseConnectionError
from school_reminders.database import connect_database as connect_database
from school_reminders.domain.email_message import EmailMessage
from school_reminders.domain.reminder import Reminder

if TYPE_CHECKING:
    from psycopg import Connection


def read_reminder_candidates(connection: Connection, start: date, end: date) -> list[Reminder]:
    """Read active reminders in the inclusive range and rows without a saved date."""
    rows = connection.execute(
        """
        SELECT r.title, r.event_date, r.event_date_text, r.years, r.classes,
               r.evidence, r.review_required, s.source_type, s.subject,
               (s.received_at AT TIME ZONE 'Europe/London')::date
        FROM reminders AS r
        LEFT JOIN source_emails AS s ON r.source_key = s.source_key
        WHERE (r.status IN ('pending', 'scheduled') OR r.status IS NULL)
          AND (r.event_date BETWEEN %s AND %s OR r.event_date IS NULL)
        ORDER BY r.id
        """,
        (start, end),
    ).fetchall()

    reminders = []
    for title, event_date, date_text, years, classes, evidence, review, source_type, subject, received in rows:
        quotes = tuple(
            item["quote"] for item in (evidence if isinstance(evidence, list) else ())
            if isinstance(item, dict) and isinstance(item.get("quote"), str) and item["quote"].strip()
        )
        reminders.append(Reminder(
            title=title,
            event_date=event_date,
            event_date_text=date_text,
            years=tuple(years or ()),
            classes=tuple(classes or ()),
            evidence=quotes,
            review_required=bool(review),
            source_type=source_type,
            source_subject=subject,
            source_received_on=received,
        ))
    return reminders


def save_email_and_reminders(
    connection: Connection,
    message: EmailMessage,
    notices: list[dict],
) -> None:
    """Upsert a source email and its validated notices in one transaction."""
    received_at = datetime.fromtimestamp(int(message.internal_date_ms) / 1000, timezone.utc)
    _save_source_and_reminders(
        connection, source_key=message.message_id, source_type="gmail",
        gmail_message_id=message.message_id, source_reference=message.message_id,
        source_text=message.text, thread_id=message.thread_id, sender=message.sender,
        subject=message.subject, received_at=received_at, rfc_message_id=message.rfc_message_id,
        notices=notices,
    )


def save_manual_notices(
    connection: Connection, *, source_type: str, source_reference: str,
    source_text: str, subject: str, notices: list[dict],
) -> None:
    """Save notices parsed from pasted email text or a public Sway URL."""
    identity = f"{source_type}\0{source_reference}\0{subject}\0{source_text}"
    source_key = f"{source_type}:{hashlib.sha256(identity.encode('utf-8')).hexdigest()}"
    _save_source_and_reminders(
        connection, source_key=source_key, source_type=source_type, gmail_message_id=None,
        source_reference=source_reference, source_text=source_text, thread_id="", sender="",
        subject=subject, received_at=None, rfc_message_id="", notices=notices,
    )


def _save_source_and_reminders(
    connection: Connection, *, source_key: str, source_type: str,
    gmail_message_id: str | None, source_reference: str, source_text: str,
    thread_id: str, sender: str, subject: str, received_at: datetime | None,
    rfc_message_id: str, notices: list[dict],
) -> None:
    """Upsert a source and its validated notices in one transaction."""
    stored_gmail_message_id = gmail_message_id or str(uuid.uuid4())
    with connection.transaction():
        source_row = connection.execute(
            """
            INSERT INTO source_emails
                (source_key, source_type, gmail_message_id, source_reference, source_text,
                 thread_id, sender, subject, received_at, rfc_message_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (source_key) DO UPDATE SET
                source_text = EXCLUDED.source_text,
                source_reference = EXCLUDED.source_reference,
                thread_id = EXCLUDED.thread_id,
                sender = EXCLUDED.sender,
                subject = EXCLUDED.subject,
                received_at = EXCLUDED.received_at,
                rfc_message_id = EXCLUDED.rfc_message_id
            RETURNING gmail_message_id
            """,
            (source_key, source_type, stored_gmail_message_id, source_reference, source_text,
             thread_id, sender, subject, received_at, rfc_message_id),
        ).fetchone()
        if source_row is None:
            raise RuntimeError("Supabase did not return the saved source row.")
        stored_gmail_message_id = source_row[0]
        for index, notice in enumerate(notices):
            audience = notice["audience"]
            years = list(audience["years"])
            if audience["whole_school"]:
                years = ["Whole school"]
            connection.execute(
                """
                INSERT INTO reminders
                    (gmail_message_id, source_key, notice_index, title, event_date_text, years, classes,
                     date_evidence, evidence, audience_evidence, review_required, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s, 'pending')
                ON CONFLICT (source_key, notice_index) DO UPDATE SET
                    gmail_message_id = EXCLUDED.gmail_message_id,
                    title = EXCLUDED.title,
                    event_date_text = EXCLUDED.event_date_text,
                    years = EXCLUDED.years,
                    classes = EXCLUDED.classes,
                    date_evidence = EXCLUDED.date_evidence,
                    evidence = EXCLUDED.evidence,
                    audience_evidence = EXCLUDED.audience_evidence,
                    review_required = EXCLUDED.review_required
                """,
                (stored_gmail_message_id, source_key, index, notice["title"], notice["event_date"],
                 years, audience["classes"], json.dumps(notice["date_evidence"]),
                 json.dumps(notice["evidence"]), json.dumps(notice["audience_evidence"]),
                 audience["review"]),
            )
