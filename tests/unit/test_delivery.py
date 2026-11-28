import os
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from school_reminders.cli import main
from school_reminders.email.delivery import DeliveryAuthenticationError, EmailDelivery
from school_reminders.gmail import normalize_message
from test_gmail import resource


class EmailDeliveryTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, dict(EMAIL_ENABLED="true", EMAIL_FROM="from@example.com",
                                         EMAIL_TO="family@example.com", SMTP_PASSWORD="test",
                                         SMTP_HOST="smtp.example.com", SMTP_PORT="465"))
        env.start()
        self.addCleanup(env.stop)
        files = patch("school_reminders.email.delivery.read_local_env", return_value={})
        files.start()
        self.addCleanup(files.stop)

    def test_message(self):
        with patch("school_reminders.email.delivery.smtplib.SMTP_SSL") as connect:
            EmailDelivery.configured().send(["1 matching email(s).", "Trip | Maple (Year 4)"])
        smtp = connect.return_value.__enter__.return_value
        smtp.login.assert_called_once_with("from@example.com", "test")
        digest, = smtp.send_message.call_args.args
        self.assertEqual(digest["To"], "family@example.com")
        self.assertEqual(digest["From"], "from@example.com")
        self.assertIn("Maple (Year 4)", digest.get_content())
        self.assertFalse(digest.is_multipart())

    def test_disabled_and_invalid_address(self):
        with patch.dict(os.environ, {"EMAIL_ENABLED": "false"}):
            self.assertIsNone(EmailDelivery.configured())
        with patch.dict(os.environ, {"EMAIL_TO": "a@example.com,b@example.com"}), self.assertRaises(ValueError):
            EmailDelivery.configured()

    def test_sends_only_after_successful_export(self):
        message = normalize_message(resource("private body"))
        with tempfile.TemporaryDirectory() as folder, patch("school_reminders.cli.connect"), patch(
            "school_reminders.cli.read_messages", return_value=[message]
        ), patch.object(EmailDelivery, "send") as send, patch("builtins.print"):
            output = Path(folder) / "scan.json"
            args = ["--sender", "school@example.com", "--output", str(output)]
            def check_export(lines):
                self.assertIn("private body", output.read_text())
                self.assertIn("Scanned 1 email.", lines)
            send.side_effect = check_export
            self.assertEqual(main(args), 0)
            with patch("school_reminders.cli._export_messages", side_effect=OSError("failed")):
                self.assertEqual(main(args), 1)
            send.assert_called_once()

    def test_daily_digest_covers_london_clock_change(self):
        with patch("school_reminders.cli.connect") as connect, patch(
            "school_reminders.cli.read_messages", return_value=[normalize_message(resource("private body"))]
        ) as read, patch.object(EmailDelivery, "send") as send, patch("builtins.print"):
            result = main(["--sender", "school@example.com", "--received-day", "2026-10-25",
                           "--non-interactive"])
        self.assertEqual(result, 0)
        self.assertIsNone(connect.call_args.args[0])
        self.assertIsNone(read.call_args.args[2])
        start, end = read.call_args.kwargs["received_between"]
        self.assertEqual(end - start, 25 * 3600)
        self.assertIn("Scanned 1 email for 2026-10-25 (Europe/London).", send.call_args.args[0])

    def test_empty_scheduled_scan_sends_digest_without_opening_model_or_database(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            redirect_stdout(StringIO()) as log,
            patch("school_reminders.cli.connect"),
            patch("school_reminders.cli.read_messages", return_value=[]),
            patch("school_reminders.cli.GroqNoticeModel.open") as open_model,
            patch("school_reminders.cli.connect_database") as open_database,
            patch("school_reminders.email.delivery.smtplib.SMTP_SSL") as connect_smtp,
        ):
            output = Path(folder) / "scan.json"
            args = ["--sender", "school@example.com", "--received-day", "2026-10-25",
                    "--non-interactive", "--safe-diagnostics", "--classify", "--store", "--output", str(output)]
            self.assertEqual(main(args), 0)
            self.assertEqual(output.read_text(), "[]")
        open_model.assert_not_called()
        open_database.assert_not_called()
        smtp = connect_smtp.return_value.__enter__.return_value
        smtp.send_message.assert_called_once()
        digest, = smtp.send_message.call_args.args
        self.assertEqual(digest.get_content(), "Scanned 0 emails for 2026-10-25 (Europe/London).\n\nNo content found\n")
        self.assertIn("SMTP server accepted the scan digest.", log.getvalue())
        self.assertTrue(log.getvalue().endswith("[scan] Scan complete.\n"))

    def test_unclassified_digest_includes_bounded_text_preview_and_marks_empty_body(self):
        first = replace(normalize_message(resource("Bring a coat. " * 100)), date="25 Oct 2026")
        second = replace(normalize_message(resource("   ")), subject="Empty email", date="26 Oct 2026")
        with patch("school_reminders.cli.connect"), patch(
            "school_reminders.cli.read_messages", return_value=[first, second]
        ), patch.object(EmailDelivery, "send") as send, patch("builtins.print"):
            self.assertEqual(main(["--sender", "school@example.com"]), 0)

        count, _, first_heading, preview_line, second_heading, empty_line = send.call_args.args[0]
        self.assertEqual(count, "Scanned 2 emails.")
        self.assertEqual(first_heading, "25 Oct 2026 | Year 4 trip")
        self.assertTrue(preview_line.startswith("  Email text preview: Bring a coat."))
        self.assertTrue(preview_line.endswith(" …"))
        self.assertLessEqual(len(preview_line.split(": ", 1)[1]), 240)
        self.assertEqual(second_heading, "26 Oct 2026 | Empty email")
        self.assertEqual(empty_line, "  No content found")

    def test_safe_diagnostics_hide_provider_errors(self):
        args = ["--sender", "school@example.com", "--safe-diagnostics", "--non-interactive"]
        with redirect_stdout(StringIO()) as log, patch.dict(os.environ, {"SMTP_PORT": "private invalid value"}):
            self.assertEqual(main(args), 1)
        self.assertEqual(log.getvalue().splitlines()[-1], "Error: SMTP_PORT must be an integer between 1 and 65535.")
        self.assertNotIn("private invalid value", log.getvalue())

        with redirect_stdout(StringIO()) as log, patch(
            "school_reminders.cli.connect", side_effect=RuntimeError("private OAuth response")
        ):
            self.assertEqual(main(args), 1)
        self.assertEqual(
            log.getvalue().splitlines()[-1],
            "Error: Gmail OAuth setup or refresh failed. Check GMAIL_TOKEN_JSON and reauthorize locally if needed.",
        )
        self.assertNotIn("private OAuth response", log.getvalue())

        with redirect_stdout(StringIO()) as log, patch("school_reminders.cli.connect"), patch(
            "school_reminders.cli.read_messages", return_value=[normalize_message(resource("private body"))]
        ), patch.object(EmailDelivery, "send", side_effect=DeliveryAuthenticationError("private SMTP response")):
            self.assertEqual(main(args), 1)
        self.assertEqual(log.getvalue().splitlines()[-1], "Error: SMTP authentication failed. Check EMAIL_FROM and SMTP_PASSWORD.")
        for private in ("private SMTP response", "private body", "school@example.com", "Year 4 trip"):
            self.assertNotIn(private, log.getvalue())
