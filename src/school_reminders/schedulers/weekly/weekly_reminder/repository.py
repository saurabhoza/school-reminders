"""Load stored reminder candidates and report weekly data counts."""

import logging

from school_reminders.database import connect_database
from school_reminders.domain.reminder import Reminder, SchoolWeek
from school_reminders.persistence import read_reminder_candidates

logger = logging.getLogger(__name__)


def load_reminders(week: SchoolWeek) -> list[Reminder]:
    """Fetch active reminders in the week, plus older rows with only date text."""
    from psycopg import Error

    try:
        logger.info("Connecting to Supabase.")
        with connect_database() as connection:
            logger.info("Connected to Supabase. Querying active reminders for the week and rows with no saved date.")
            reminders = read_reminder_candidates(connection, week.start, week.end)
    except Error as error:
        raise ValueError("Could not read reminders from Supabase. Check the database schema and access.") from error

    logger.info("Supabase returned %d candidate reminders.", len(reminders))
    logger.info(
        "Loaded data counts. With a saved calendar date: %d. With audience labels: %d. "
        "With a source receipt date: %d. With evidence quotes: %d.",
        sum(reminder.event_date is not None for reminder in reminders),
        sum(bool(reminder.years or reminder.classes) for reminder in reminders),
        sum(reminder.source_received_on is not None for reminder in reminders),
        sum(bool(reminder.evidence) for reminder in reminders),
    )
    return reminders
