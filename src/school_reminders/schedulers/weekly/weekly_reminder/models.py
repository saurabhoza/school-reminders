"""Named values used to prepare and send the weekly reminder digest."""

from dataclasses import dataclass
from datetime import date

from school_reminders.domain.reminder import Reminder


@dataclass(frozen=True)
class ScheduledReminder:
    """A reminder and its resolved date in the selected week."""

    event_date: date
    reminder: Reminder


@dataclass(frozen=True)
class WeeklyDigest:
    """The subject and body lines for one weekly email."""

    subject: str
    lines: list[str]
