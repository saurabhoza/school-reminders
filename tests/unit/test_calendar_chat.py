"""Verify calendar intent and the evidence-based list returned to chat."""

import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from school_reminders.domain.parent_scope import ParentScope
from school_reminders.domain.rag_calendar import ArchivedEvent, CalendarEvidence, CalendarQuery, CalendarSource
from school_reminders.domain.reminder import Reminder
from school_reminders.dto.calendar_intent import CalendarFilters
from school_reminders.rag.calendar_chat import list_events, reopen_event_citation
from school_reminders.rag.event_intent import calendar_query
from school_reminders.rag.event_repository import read_calendar_evidence


TODAY = date(2026, 12, 12)
PARENT = ParentScope(household_id="local-test", year="Year 4")
SOURCE = CalendarSource("synthetic-school", "school@example.com", "Weekly newsletter", "", "School event notice.", False)


class CalendarIntentTests(unittest.TestCase):
    def test_equivalent_question_wording_uses_the_same_calendar_action(self):
        expected = CalendarQuery(TODAY, date(2027, 1, 10))
        messages = ("events", "any event in school", "any school functions", "what's coming up", "what have we got lined up")
        with patch("school_reminders.rag.event_intent._model_route", return_value="upcoming") as route:
            for message in messages:
                self.assertEqual(calendar_query(message, TODAY), expected)
            self.assertEqual([call.args[0] for call in route.call_args_list], list(messages))

    def test_filters_and_specific_mail_question(self):
        with (
            patch("school_reminders.rag.event_intent._model_route", return_value="filtered"),
            patch("school_reminders.rag.event_intent._model_filters", side_effect=[
                CalendarFilters(scope="next_week", category="concerts"),
                CalendarFilters(scope="past_days", days=7),
                CalendarFilters(scope="latest_newsletter"),
                CalendarFilters(scope="unclear"),
            ]),
        ):
            concerts = calendar_query("any concerts next week", TODAY)
            self.assertEqual((concerts.start, concerts.end), (date(2026, 12, 14), date(2026, 12, 20)))
            self.assertEqual(concerts.category, "concerts")
            past = calendar_query("any events in the last 7 days", TODAY)
            self.assertEqual((past.start, past.end), (date(2026, 12, 5), date(2026, 12, 11)))
            self.assertTrue(calendar_query("list every event in the latest newsletter", TODAY).newsletter)
            with self.assertRaises(ValueError):
                calendar_query("list events this term", TODAY)

        with patch("school_reminders.rag.event_intent._model_route", side_effect=["mail", "all"]):
            self.assertIsNone(calendar_query("what should i bring to the carol concert", TODAY))
            self.assertTrue(calendar_query("show me all events", TODAY).all_dates)


class CalendarEvidenceTests(unittest.TestCase):
    def test_repeated_notice_needs_both_exact_quotes_in_one_same_sender_copy(self):
        db = MagicMock()
        date_quote = "Friday 11th December"
        notice_quote = "We invite you to our annual Carol concert."
        body = f"{date_quote}\n{notice_quote}"
        reminder_row = (
            17, "Carol concert", None, date_quote, [], [], [{"quote": notice_quote}], True, "gmail",
            "Older newsletter", date(2026, 12, 4), "pending", {"quote": date_quote}, "older", SOURCE.sender,
        )
        snapshot = (SOURCE.gmail_message_id, SOURCE.sender, SOURCE.subject, "", body, False)
        db.execute.return_value.fetchall.side_effect = [
            [snapshot], [reminder_row],
            [snapshot, ("second", *snapshot[1:])], [reminder_row],
        ]

        evidence = read_calendar_evidence(db, (SOURCE.gmail_message_id,))
        event, = evidence.events
        self.assertEqual(event.quote, notice_quote)
        self.assertEqual(event.reminder.scheduled_date(), date(2026, 12, 11))
        self.assertEqual(event.source.gmail_message_id, SOURCE.gmail_message_id)
        self.assertEqual(read_calendar_evidence(db, (SOURCE.gmail_message_id, "second")).events, ())

    def test_event_list_sorts_dates_scopes_audience_and_keeps_undated_sources(self):
        def event(event_id, title, day, years=(), classes=()):
            reminder = Reminder(title, day, None, years, classes, (), not (years or classes), "gmail", None, None)
            return ArchivedEvent(event_id, reminder, "pending", SOURCE, SOURCE.body)

        events = (
            event(1, "Unconfirmed event", None),
            event(2, "Later", date(2026, 12, 19), classes=("Oak",)),
            event(3, "Early", TODAY, years=("Whole school",)),
            event(4, "Other year", TODAY, years=("Year 6",)),
        )
        with patch(
            "school_reminders.rag.calendar_chat.read_calendar_evidence", return_value=CalendarEvidence((SOURCE,), events, 0),
        ):
            result = list_events(
                MagicMock(), (SOURCE.gmail_message_id,), PARENT, CalendarQuery(TODAY, date(2026, 12, 20)),
                today=TODAY, requested_class=None,
            )
            self.assertEqual([event.title for event in result.event_list.events], ["Early", "Later", "Unconfirmed event"])
            self.assertIn("list may be incomplete", result.answer)
            citation = result.event_list.events[0].citation
            self.assertEqual(reopen_event_citation(MagicMock(), (SOURCE.gmail_message_id,), PARENT, citation.id), citation)

    def test_all_dates_includes_past_and_undated_without_a_category_model(self):
        past = Reminder("Past concert", date(2026, 12, 11), None, (), (), (), True, "gmail", None, None)
        future = Reminder("Future concert", date(2026, 12, 15), None, (), (), (), True, "gmail", None, None)
        undated = Reminder("Undated concert", None, None, (), (), (), True, "gmail", None, None)
        evidence = CalendarEvidence((SOURCE,), tuple(
            ArchivedEvent(index, reminder, "pending", SOURCE, SOURCE.body)
            for index, reminder in enumerate((past, undated, future))
        ), 0)
        with (
            patch("school_reminders.rag.calendar_chat.read_calendar_evidence", return_value=evidence),
            patch("school_reminders.rag.calendar_chat.matching_event_titles") as match_types,
        ):
            result = list_events(
                MagicMock(), (SOURCE.gmail_message_id,), PARENT, CalendarQuery(), today=TODAY, requested_class=None,
            )
        self.assertTrue(result.event_list.grouped)
        self.assertEqual([event.group for event in result.event_list.events], ["upcoming", "past", "undated"])
        match_types.assert_not_called()
