import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import MagicMock, patch

from school_reminders.domain.rag_passage import PassageExcerpt, PassageMatch
from school_reminders.rag import search
from school_reminders.rag.repository import archived_email_details, search_passages


class PassageSearchTests(unittest.TestCase):
    def test_full_email_body_is_loaded_for_the_exact_cited_passage_and_source(self):
        connection = MagicMock()
        quote = "Bring a packed lunch."
        body = f"{quote}\n\nMeet at the school gate.\n"
        excerpt = PassageExcerpt(3, "synthetic", 0, len(quote), quote)
        connection.execute.return_value.fetchone.side_effect = [("Trip", "1000", body), None]

        details = archived_email_details(connection, excerpt)
        statement, parameters = connection.execute.call_args.args
        self.assertIn("WHERE s.gmail_message_id = %s AND p.id = %s", statement)
        self.assertEqual(parameters, ("synthetic", 3))
        self.assertEqual((details.subject, details.received_ms, details.body), ("Trip", "1000", body))
        self.assertIsNone(archived_email_details(connection, excerpt))

    def test_repository_filters_and_ranks_passages_using_the_same_model(self):
        connection = MagicMock()
        connection.execute.return_value.fetchall.return_value = [
            (3, "synthetic", 0, 21, "Bring a packed lunch.", 0.25),
        ]

        matches = search_passages(connection, [1.0], "pinned-model", limit=2, gmail_message_id="synthetic")

        statement, parameters = connection.execute.call_args.args
        self.assertIn("embedding IS NOT NULL", statement)
        self.assertIn("embedding_model = %s", statement)
        self.assertIn("gmail_message_id = %s", statement)
        self.assertIn("ORDER BY distance, id", statement)
        self.assertEqual(parameters, ("[1.0]", "pinned-model", "synthetic", "synthetic", 2))
        self.assertEqual(matches, [PassageMatch(3, "synthetic", 0, 21, "Bring a packed lunch.", 0.75)])

    def test_cli_embeds_the_question_and_returns_the_original_passage(self):
        with (
            patch.object(search, "embed_passages", return_value=[[1.0]]) as embed,
            patch.object(search, "connect_database") as connect,
            patch.object(
                search, "search_passages",
                return_value=[PassageMatch(3, "synthetic", 0, 21, "Bring a packed lunch.", 0.75)],
            ) as find,
            redirect_stdout(StringIO()) as output,
        ):
            result = search.main([" Do I need to send food? ", "--limit", "1", "--gmail-message-id", "synthetic"])

        self.assertEqual(result, 0)
        embed.assert_called_once_with(["Do I need to send food?"])
        find.assert_called_once_with(
            connect.return_value.__enter__.return_value, [1.0], search.MODEL_ID,
            limit=1, gmail_message_id="synthetic",
        )
        self.assertIn("cosine similarity 0.7500", output.getvalue())
        self.assertEqual(output.getvalue().splitlines()[-1], "Bring a packed lunch.")

    def test_cli_reports_when_no_passages_are_eligible(self):
        with (
            patch.object(search, "embed_passages", return_value=[[1.0]]),
            patch.object(search, "connect_database"),
            patch.object(search, "search_passages", return_value=[]),
            redirect_stdout(StringIO()) as output,
        ):
            self.assertEqual(search.main(["When is the trip?"]), 0)

        self.assertIn("No passages with compatible embeddings found.", output.getvalue())
