import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from io import StringIO
from unittest.mock import MagicMock, patch

from school_reminders.cli import main
from school_reminders.email.mime import normalize_message
from school_reminders.rag import embeddings
from school_reminders.rag.passages import MAX_PASSAGE_CHARS, split_passages
from school_reminders.rag.repository import PendingEmbedding, archive_mail, save_embeddings
from test_gmail import resource


class MailArchiveTests(unittest.TestCase):
    def test_split_keeps_exact_offsets_and_non_whitespace_content(self):
        text = "  A note about lunch. " * 9 + "\n\n" + "£🤍" * 250 + "\nPlease label bottles.  "
        passages = split_passages(text)
        self.assertGreater(len(passages), 1)
        for passage in passages:
            self.assertEqual(passage.text, text[passage.start:passage.end])
            self.assertLessEqual(len(passage.text), MAX_PASSAGE_CHARS)
        self.assertEqual(
            "".join("".join(passage.text.split()) for passage in passages),
            "".join(text.split()),
        )
        self.assertEqual(split_passages(" \n "), [])

    def test_archive_keeps_mime_and_skips_passages_on_replay(self):
        connection = MagicMock()
        message = normalize_message(resource("Bring a bottle."))
        connection.execute.return_value.fetchone.side_effect = [(message.message_id,), None]

        self.assertEqual(archive_mail(connection, [message, message]), 1)
        parameters = connection.execute.call_args.args[1]
        self.assertEqual(parameters[-2:], (message.raw_base64url, message.text))
        connection.cursor.return_value.__enter__.return_value.executemany.assert_called_once()
        batch = connection.cursor.return_value.__enter__.return_value.executemany.call_args.args[1]
        passage, = split_passages(message.text)
        self.assertEqual(batch, [(message.message_id, passage.start, passage.end, passage.text)])
        self.assertEqual(connection.transaction.call_count, 2)

    def test_archive_completes_before_classifier_is_opened(self):
        mail = [normalize_message(resource("Bring a bottle."))]
        order = []
        with (
            patch("school_reminders.cli.EmailDelivery.configured", return_value=None),
            patch("school_reminders.cli.connect"),
            patch("school_reminders.cli.read_messages", return_value=mail) as read,
            patch("school_reminders.cli.connect_database") as connect_database,
            patch("school_reminders.cli.archive_mail", side_effect=lambda *_: order.append("archive") or 1) as archive,
            patch("school_reminders.cli.GroqNoticeModel.open") as open_model,
            redirect_stdout(StringIO()) as log,
        ):
            def unavailable():
                order.append("classify")
                raise RuntimeError("private model error")

            open_model.side_effect = unavailable
            result = main([
                "--sender", "school@example.com", "--safe-diagnostics", "--archive-mail",
                "--classify", "--store", "--output", "unused.json",
            ])

        self.assertEqual(result, 1)
        self.assertEqual(order, ["archive", "classify"])
        read.assert_called_once()
        archive.assert_called_once_with(connect_database.return_value.__enter__.return_value, mail)
        self.assertNotIn("private model error", log.getvalue())

    def test_archive_without_classifier_or_export(self):
        mail = [normalize_message(resource("Bring a bottle."))]
        with (
            patch("school_reminders.cli.EmailDelivery.configured", return_value=None),
            patch("school_reminders.cli.connect"),
            patch("school_reminders.cli.read_messages", return_value=mail),
            patch("school_reminders.cli.connect_database"),
            patch("school_reminders.cli.archive_mail", return_value=1) as archive,
            patch("school_reminders.cli.GroqNoticeModel.open") as model,
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(main(["--sender", "school@example.com", "--safe-diagnostics", "--archive-mail"]), 0)
        archive.assert_called_once()
        model.assert_not_called()


class EmbeddingJobTests(unittest.TestCase):
    def test_no_approved_passages_skips_model_loading(self):
        with (
            patch.object(embeddings, "connect_database"),
            patch.object(embeddings, "pending_embeddings", return_value=[]),
            patch.object(embeddings, "embed_passages") as embed,
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(embeddings.main([]), 0)
        embed.assert_not_called()

    def test_model_failure_leaves_approved_passage_pending(self):
        passage = PendingEmbedding(1, "Bring a bottle.", datetime.now(timezone.utc))
        with (
            patch.object(embeddings, "connect_database"),
            patch.object(embeddings, "pending_embeddings", return_value=[passage]),
            patch.object(embeddings, "embed_passages", side_effect=RuntimeError("private content")),
            patch.object(embeddings, "save_embeddings") as save,
            redirect_stdout(StringIO()) as log,
        ):
            self.assertEqual(embeddings.main([]), 1)
        save.assert_not_called()
        self.assertIn("Could not embed the batch.", log.getvalue())
        self.assertNotIn("private content", log.getvalue())

    def test_approved_batch_is_written_with_the_pinned_model(self):
        passage = PendingEmbedding(1, "Bring a bottle.", datetime.now(timezone.utc))
        vectors = [[1.0] + [0.0] * 383]
        with (
            patch.object(embeddings, "connect_database") as connect,
            patch.object(embeddings, "pending_embeddings", return_value=[passage]),
            patch.object(embeddings, "embed_passages", return_value=vectors) as embed,
            patch.object(embeddings, "save_embeddings", return_value=1) as save,
            redirect_stdout(StringIO()) as log,
        ):
            self.assertEqual(embeddings.main(["--limit", "1"]), 0)
        embed.assert_called_once_with([passage.body])
        save.assert_called_once_with(
            connect.return_value.__enter__.return_value, [passage], vectors, embeddings.MODEL_ID,
        )
        self.assertIn("Stored 1 embedding(s).", log.getvalue())

    def test_embedding_write_requires_same_approval(self):
        connection = MagicMock()
        connection.execute.return_value.rowcount = 0
        approved_at = datetime.now(timezone.utc)
        passage = PendingEmbedding(7, "Bring a bottle.", approved_at)
        vector = [1.0] + [0.0] * 383
        self.assertEqual(save_embeddings(connection, [passage], [vector], embeddings.MODEL_ID), 0)
        sql, parameters = connection.execute.call_args.args
        self.assertIn("approved_at = %s AND embedding IS NULL", sql)
        self.assertEqual(parameters, (str(vector), embeddings.MODEL_ID, 7, approved_at))
