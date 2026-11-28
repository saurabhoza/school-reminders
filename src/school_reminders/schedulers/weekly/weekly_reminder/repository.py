"""Read reminder candidates and their source metadata from Supabase."""

import logging

from school_reminders.domain.reminder import Reminder, SchoolWeek
from school_reminders.persistence import connect_database

logger = logging.getLogger(__name__)


def load_reminders(week: SchoolWeek) -> list[Reminder]:
    """Fetch active reminders in the week, plus older rows with only date text."""
    from psycopg import Error

    try:
        logger.info("Connecting to Supabase.")
        with connect_database() as connection:
            logger.info("Connected to Supabase. Querying active reminders for the week and rows with no saved date.")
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
                (week.start, week.end),
            ).fetchall()
    except Error as error:
        raise ValueError("Could not read reminders from Supabase. Check the database schema and access.") from error

    logger.info("Supabase returned %d candidate reminders.", len(rows))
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
    logger.info(
        "Loaded data counts. With a saved calendar date: %d. With audience labels: %d. "
        "With a source receipt date: %d. With evidence quotes: %d.",
        sum(reminder.event_date is not None for reminder in reminders),
        sum(bool(reminder.years or reminder.classes) for reminder in reminders),
        sum(reminder.source_received_on is not None for reminder in reminders),
        sum(bool(reminder.evidence) for reminder in reminders),
    )
    return reminders
