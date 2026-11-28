"""Format the weekly reminder email using stored details and source metadata."""

from collections.abc import Sequence

from school_reminders.domain.audience import CLASS_YEARS
from school_reminders.domain.reminder import Reminder, SchoolWeek
from school_reminders.schedulers.weekly.weekly_reminder.models import ScheduledReminder, WeeklyDigest


def _audience_label(reminder: Reminder) -> str:
    if "Whole school" in reminder.years:
        audience = "Whole school"
    else:
        groups = [f"{year}, all classes" for year in reminder.years]
        for name in reminder.classes:
            year = CLASS_YEARS.get(name)
            groups.append(f"{year}, {name} class" if year else f"{name} class")
        audience = " / ".join(groups) or "Audience unclear"
    if reminder.review_required:
        audience += " (needs review)"
    return audience


def _source_line(reminder: Reminder) -> str:
    label = "Source newsletter" if reminder.source_type == "sway" else "Source email"
    details = [f"“{reminder.source_subject}”" if reminder.source_subject else "(no subject)"]
    received = reminder.source_received_on
    if received is not None:
        details.append(f"received {received.day} {received:%B %Y}")
    elif reminder.source_type != "sway":
        details.append("date unavailable")
    return f"{label} — " + " · ".join(details)


def format_digest(
    week: SchoolWeek, reminders: Sequence[ScheduledReminder], *, unresolved_dates: int,
) -> WeeklyDigest:
    """Return the subject and plain-text body for the selected week's reminders."""
    start = week.start
    end = week.end
    start_label = str(start.day)
    if start.year != end.year or start.month != end.month:
        start_label += f" {start:%B}"
    if start.year != end.year:
        start_label += f" {start.year}"
    subject = f"School reminders weekly | {start_label}–{end.day} {end:%B %Y}"

    count = len(reminders)
    noun = "reminder" if count == 1 else "reminders"
    lines = [f"{count} {noun} this week"]
    if not reminders:
        lines.extend(["", "No content found"])
    for scheduled in reminders:
        event_date = scheduled.event_date
        reminder = scheduled.reminder
        lines.extend([
            "",
            f"{event_date:%A} {event_date.day} {event_date:%B} — {reminder.title or '(untitled reminder)'}",
            f"For — {_audience_label(reminder)}",
        ])
        lines.extend(f"Details — “{quote}”" for quote in reminder.evidence)
        lines.append(_source_line(reminder))

    if unresolved_dates:
        review_label = "reminder needs" if unresolved_dates == 1 else "reminders need"
        lines.extend(["", f"{unresolved_dates} active {review_label} date review."])
    return WeeklyDigest(subject=subject, lines=lines)
