import os
import unittest
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from smtplib import SMTPAuthenticationError
from tempfile import TemporaryDirectory
from unittest.mock import patch

from psycopg import OperationalError

from school_reminders.domain.calendar_date import parse_calendar_date
from school_reminders.domain.reminder import SchoolWeek
from school_reminders.schedulers.weekly.weekly_reminder.__main__ import main

WEEKLY_LOGGER = "school_reminders.schedulers.weekly.weekly_reminder"


class WeeklyCalendarTests(unittest.TestCase):
    def test_week_start_includes_monday_and_crosses_calendar_year(self):
        monday = date(2026, 12, 28)
        for today in (date(2026, 12, 27), monday):
            with self.subTest(today=today):
                week = SchoolWeek.upcoming(today)
                self.assertEqual(week.start, monday)
                self.assertEqual(week.end, date(2027, 1, 3))

    def test_yearless_dates_use_the_sources_school_year_and_check_the_weekday(self):
        source_date = date(2026, 11, 25)
        self.assertEqual(parse_calendar_date("Friday, 1st January").resolve(source_date), date(2027, 1, 1))
        self.assertEqual(parse_calendar_date("2026-12-02").resolve(None), date(2026, 12, 2))
        self.assertIsNone(parse_calendar_date("Tuesday 2nd December").resolve(source_date))
        self.assertIsNone(parse_calendar_date("2 December").resolve(None))
        self.assertIsNone(parse_calendar_date("29 February").resolve(source_date))
        self.assertIsNone(parse_calendar_date("2 September").resolve(date(2026, 8, 25)))


class WeeklyLocalConfigurationTests(unittest.TestCase):
    def test_loads_checkout_settings_when_launched_from_scheduler_directory(self):
        with (
            TemporaryDirectory() as folder,
            patch.dict(os.environ),
            patch("psycopg.connect") as database,
            patch("school_reminders.email.delivery.smtplib.SMTP_SSL") as smtp,
        ):
            project = Path(folder)
            secrets = project / ".secrets"
            secrets.mkdir()
            (secrets / ".env").write_text(
                "EMAIL_FROM=from@example.com\nEMAIL_TO=family@example.com\nSMTP_PASSWORD=synthetic\n"
                "SUPABASE_DB_URL=postgresql://env.example.com/school\n",
                encoding="utf-8",
            )
            database_url = "postgresql://test:synthetic@db.example.com:5432/school"
            (secrets / "supabase_config.py").write_text(f"SUPABASE_DB_URL = {database_url!r}\n", encoding="utf-8")
            package = project / "src" / "school_reminders"
            scheduler_directory = package / "schedulers" / "weekly" / "weekly_reminder"
            scheduler_directory.mkdir(parents=True)
            for key in ("EMAIL_FROM", "EMAIL_TO", "SMTP_PASSWORD", "SMTP_HOST", "SMTP_PORT", "SUPABASE_DB_URL"):
                os.environ.pop(key, None)
            database.return_value.__enter__.return_value.execute.return_value.fetchall.return_value = []

            original_directory = Path.cwd()
            os.chdir(scheduler_directory)
            try:
                with patch("school_reminders.local_config.__file__", str(package / "local_config.py")):
                    with self.assertLogs(WEEKLY_LOGGER, level="INFO"):
                        self.assertEqual(main(["--week-start", "2026-11-30"]), 0)
            finally:
                os.chdir(original_directory)

        database.assert_called_once_with(database_url, connect_timeout=15)
        connection = smtp.return_value.__enter__.return_value
        connection.login.assert_called_once_with("from@example.com", "synthetic")
        connection.send_message.assert_called_once()


class WeeklyReminderDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.args = ["--week-start", "2026-11-30"]
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.env = stack.enter_context(patch.dict(os.environ, {
            "EMAIL_FROM": "from@example.com", "EMAIL_TO": "family@example.com",
            "SMTP_PASSWORD": "test", "SMTP_HOST": "smtp.example.com", "SMTP_PORT": "465",
        }))
        self.env.pop("EMAIL_ENABLED", None)
        stack.enter_context(patch("school_reminders.email.delivery.read_local_env", return_value={}))
        self.connect = stack.enter_context(patch(
            "school_reminders.schedulers.weekly.weekly_reminder.repository.connect_database"
        ))
        self.connection = self.connect.return_value.__enter__.return_value
        self.smtp = stack.enter_context(patch("school_reminders.email.delivery.smtplib.SMTP_SSL"))
        self.send_message = self.smtp.return_value.__enter__.return_value.send_message

    def test_cli_emails_the_week_in_date_order_with_audience_details_and_source(self):
        rows = [
            ("Museum trip", date(2026, 12, 4), None, [], ["Oak"], [{"quote": "Bring a packed lunch."}],
             False, "gmail", "Oak class museum trip", date(2026, 11, 25)),
            ("Winter performance", None, "Wednesday 2nd December", ["Year 1"], [],
             [{"quote": "The performance starts at 10 am in the school hall."}],
             False, "gmail", "Year 1 winter performance", date(2026, 11, 24)),
            ("Last week's event", None, "Friday 27 November", ["Whole school"], None, None,
             False, "gmail", "Old announcement", date(2026, 11, 20)),
            ("Sunday event", None, "6 December 2026", ["Whole school"], None, None,
             False, "pasted_email", "Sunday update", None),
            ("Unresolved event", None, "5 December", None, None, None, True, "sway", None, None),
        ]
        self.connection.execute.return_value.fetchall.return_value = rows
        with self.assertLogs(WEEKLY_LOGGER, level="INFO") as log:
            self.assertEqual(main(self.args), 0)

        query, params = self.connection.execute.call_args.args
        self.assertIn("r.source_key = s.source_key", query)
        self.assertIn("s.received_at AT TIME ZONE 'Europe/London'", query)
        self.assertIn("r.status IN ('pending', 'scheduled')", query)
        self.assertEqual(params, (date(2026, 11, 30), date(2026, 12, 6)))
        self.send_message.assert_called_once()
        digest, = self.send_message.call_args.args
        self.assertEqual(digest["To"], "family@example.com")
        self.assertEqual(digest["Subject"], "School reminders weekly | 30 November–6 December 2026")
        self.assertEqual(digest.get_content().splitlines(), [
            "3 reminders this week", "",
            "Wednesday 2 December — Winter performance",
            "For — Year 1, all classes",
            "Details — “The performance starts at 10 am in the school hall.”",
            "Source email — “Year 1 winter performance” · received 24 November 2026", "",
            "Friday 4 December — Museum trip",
            "For — Year 4, Oak class",
            "Details — “Bring a packed lunch.”",
            "Source email — “Oak class museum trip” · received 25 November 2026", "",
            "Sunday 6 December — Sunday event",
            "For — Whole school",
            "Source email — “Sunday update” · date unavailable", "",
            "1 active reminder needs date review.",
        ])
        output = "\n".join(log.output)
        self.assertIn("Starting weekly digest for 2026-11-30 through 2026-12-06 (Europe/London).", output)
        self.assertIn("Supabase returned 5 candidate reminders.", output)
        self.assertIn("With a saved calendar date: 1. With audience labels: 4.", output)
        self.assertIn("With a source receipt date: 3. With evidence quotes: 2.", output)
        self.assertIn("In week: 3. Outside week: 1. Unresolved dates: 1.", output)
        self.assertIn("Sorting reminders by event date and formatting the digest.", output)
        self.assertIn("Sending via SMTP over TLS.", output)
        self.assertIn("SMTP server accepted the weekly digest.", output)
        self.assertIn("Reminders emailed: 3.", output)
        for private in ("Museum trip", "Bring a packed lunch.", "family@example.com"):
            self.assertNotIn(private, output)

    def test_empty_week_still_delivers(self):
        self.connection.execute.return_value.fetchall.return_value = []
        with self.assertLogs(WEEKLY_LOGGER, level="INFO") as log:
            self.assertEqual(main(self.args), 0)
        self.send_message.assert_called_once()
        digest, = self.send_message.call_args.args
        self.assertEqual(digest.get_content(), "0 reminders this week\n\nNo content found\n")
        self.assertIn("Reminders emailed: 0.", "\n".join(log.output))

    def test_database_error_returns_safe_error_and_skips_delivery(self):
        self.connection.execute.side_effect = OperationalError("private database diagnostic")
        with self.assertLogs(WEEKLY_LOGGER, level="INFO") as log:
            self.assertEqual(main(self.args), 1)
        output = "\n".join(log.output)
        self.assertIn("Could not read reminders from Supabase", output)
        self.assertNotIn("private database diagnostic", output)
        self.smtp.assert_not_called()

    def test_smtp_rejection_logs_failure_without_report_or_provider_response(self):
        self.connection.execute.return_value.fetchall.return_value = []
        smtp = self.smtp.return_value.__enter__.return_value
        smtp.login.side_effect = SMTPAuthenticationError(535, b"private SMTP diagnostic")
        with self.assertLogs(WEEKLY_LOGGER, level="INFO") as log:
            self.assertEqual(main(self.args), 1)
        output = "\n".join(log.output)
        self.assertIn("Sending via SMTP over TLS.", output)
        self.assertIn("SMTP authentication failed.", output)
        self.assertNotIn("private SMTP diagnostic", output)
        self.assertNotIn("accepted the weekly digest", output)
        self.send_message.assert_not_called()

    def test_legacy_email_enabled_setting_does_not_prevent_delivery(self):
        self.env["EMAIL_ENABLED"] = "false"
        self.connection.execute.return_value.fetchall.return_value = []
        with self.assertLogs(WEEKLY_LOGGER, level="INFO"):
            self.assertEqual(main(self.args), 0)
        self.send_message.assert_called_once()

    def test_missing_smtp_settings_fail_the_run(self):
        self.env.pop("SMTP_PASSWORD")
        with self.assertLogs(WEEKLY_LOGGER, level="INFO") as log:
            self.assertEqual(main(self.args), 1)
        self.assertIn("Set SMTP_PASSWORD for email delivery.", "\n".join(log.output))
        self.connect.assert_not_called()
        self.smtp.assert_not_called()

    def test_invalid_smtp_port_logs_the_setting_name_without_its_value(self):
        self.env["SMTP_PORT"] = "private invalid value"
        with self.assertLogs(WEEKLY_LOGGER, level="INFO") as log:
            self.assertEqual(main(self.args), 1)
        output = "\n".join(log.output)
        self.assertIn("SMTP_PORT must be an integer", output)
        self.assertNotIn("private invalid value", output)
        self.connect.assert_not_called()
        self.smtp.assert_not_called()
