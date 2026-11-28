"""Select a week's reminders and deliver one summary."""

import logging

from school_reminders.domain.reminder import SchoolWeek
from school_reminders.email.delivery import EmailDelivery
from school_reminders.schedulers.weekly.weekly_reminder.formatter import format_digest
from school_reminders.schedulers.weekly.weekly_reminder.models import ScheduledReminder
from school_reminders.schedulers.weekly.weekly_reminder.repository import load_reminders

logger = logging.getLogger(__name__)


class WeeklyReminderScheduler:
    """Send the scheduled week from Supabase using the configured email adapter."""

    def __init__(self, delivery: EmailDelivery) -> None:
        self._delivery = delivery

    def send(self, week: SchoolWeek) -> int:
        """Send one digest, even for an empty week, and return its reminder count."""
        candidates = load_reminders(week)
        logger.info("Resolving event dates and selecting reminders for the week.")
        reminders: list[ScheduledReminder] = []
        unresolved_dates = 0
        for reminder in candidates:
            event_date = reminder.scheduled_date()
            if event_date is None:
                unresolved_dates += 1
            elif week.start <= event_date <= week.end:
                reminders.append(ScheduledReminder(event_date=event_date, reminder=reminder))

        outside_week = len(candidates) - len(reminders) - unresolved_dates
        logger.info("Selection complete. In week: %d. Outside week: %d. Unresolved dates: %d.",
                    len(reminders), outside_week, unresolved_dates)
        logger.info("Sorting reminders by event date and formatting the digest.")
        reminders.sort(key=lambda scheduled: scheduled.event_date)
        digest = format_digest(week, reminders, unresolved_dates=unresolved_dates)
        logger.info("Digest ready with %d body lines. Sending via SMTP over TLS.", len(digest.lines))
        self._delivery.send(digest.lines, subject=digest.subject)
        logger.info("SMTP server accepted the weekly digest.")
        return len(reminders)
