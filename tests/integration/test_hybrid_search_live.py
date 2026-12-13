"""Compare retrieval methods on synthetic Supabase rows rolled back after testing."""

import os
import unittest
from base64 import urlsafe_b64encode
from contextlib import nullcontext
from email.message import EmailMessage
from secrets import token_urlsafe
from unittest.mock import patch
from uuid import uuid4

import httpx

from school_reminders.domain.email_message import EmailMessage as ArchivedEmail
from school_reminders.domain.rag_passage import PendingEmbedding
from school_reminders.email.mime import normalize_message


def sample_mail(message_id: str, body: str, subject: str = "Synthetic museum trip notice") -> ArchivedEmail:
    """Build a synthetic message through the normal MIME parser."""
    message = EmailMessage()
    message["From"] = "School test <school@example.com>"
    message["Subject"] = subject
    message.set_content(body)
    return normalize_message({
        "id": message_id,
        "threadId": message_id,
        "raw": urlsafe_b64encode(message.as_bytes()).decode("ascii"),
    })


@unittest.skipUnless(
    os.getenv("SCHOOL_CHAT_SUPABASE_LIVE_TEST") == "1",
    "Set SCHOOL_CHAT_SUPABASE_LIVE_TEST=1 to use the configured Supabase project.",
)
class HybridSearchLiveTests(unittest.IsolatedAsyncioTestCase):
    async def test_free_form_question_finds_a_different_school_topic(self):
        from school_reminders.database import connect_database
        from school_reminders.rag import chat_local
        from school_reminders.rag.embeddings import MODEL_ID, embed_passages
        from school_reminders.rag.repository import archive_mail, save_embeddings

        source_id = f"synthetic-swimming-{uuid4().hex}"
        quote = "Please bring a towel and swimwear for Thursday swimming."
        question = "What do the children need for swimming?"
        passage_vector, query_vector = embed_passages([quote, question.casefold().rstrip("?")])
        token = token_urlsafe(32)
        with connect_database() as connection, connection.transaction(force_rollback=True):
            self.assertEqual(archive_mail(connection, [sample_mail(source_id, quote, "Swimming lessons")]), 1)
            row = connection.execute(
                "SELECT id, body FROM public.mail_passages WHERE gmail_message_id = %s", (source_id,),
            ).fetchone()
            self.assertEqual(save_embeddings(connection, [PendingEmbedding(*row)], [passage_vector], MODEL_ID), 1)
            with patch.dict(
                "os.environ", SCHOOL_CHAT_LOCAL_TOKEN=token, SCHOOL_CHAT_SAMPLE_GMAIL_IDS=source_id,
                SCHOOL_CHAT_ARCHIVE_SENDER="", SCHOOL_CHAT_LOCAL_NO_AUTH="",
            ):
                app = chat_local.create_local_app()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test",
                headers={"Authorization": f"Bearer {token}"},
            ) as client:
                with (
                    patch.object(chat_local, "connect_database", side_effect=lambda: nullcontext(connection)),
                    patch.object(chat_local, "embed_passages", return_value=[query_vector]),
                ):
                    response = await client.post("/api/v1/chat/query", json={"message": question})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["answer"], quote)
            citation, = response.json()["citations"]
            self.assertEqual(citation["email"]["subject"], "Swimming lessons")

    async def test_rankings_and_citations_against_synthetic_mail(self):
        from school_reminders.database import connect_database
        from school_reminders.rag import chat_local
        from school_reminders.rag.embeddings import MODEL_ID, embed_passages
        from school_reminders.rag.repository import (
            archive_mail, hybrid_search_passages, save_embeddings, search_passages,
        )

        base = f"synthetic-hybrid-{uuid4().hex}"
        oak, maple, whole, excluded = (f"{base}-{suffix}" for suffix in ("oak", "maple", "whole", "excluded"))
        bodies = {
            oak: "Oak class museum trip. Oak class will visit on 24 May 2027. Bring a refillable water bottle. Lunch is provided.",
            maple: "Maple class museum trip on 25 May 2027. Send food for the museum trip. Bring a packed lunch and a warm coat.",
            whole: "Year 4 will visit the museum on 21 May 2027. Please bring a packed lunch.",
        }
        questions = [
            ("When is the Oak class museum trip?", oak),
            ("Do I need to send food for the Oak class museum trip?", oak),
            ("When is the Maple class museum trip?", maple),
            ("What should I bring for the Maple class museum trip?", maple),
            ("When is the Year 4 museum trip?", whole),
        ]
        texts = [question.casefold().rstrip("?") for question, _ in questions]
        embeddings = embed_passages([*bodies.values(), *texts])
        query_vectors = dict(zip(texts, embeddings[len(bodies):], strict=True))
        vector_correct = hybrid_correct = 0
        token = token_urlsafe(32)
        source_ids = tuple(bodies)
        with connect_database() as connection, connection.transaction(force_rollback=True):
            messages = [sample_mail(source_id, body) for source_id, body in bodies.items()]
            self.assertEqual(archive_mail(connection, messages), len(bodies))
            self.assertEqual(archive_mail(connection, [sample_mail(excluded, "Private: " + bodies[oak])]), 1)
            pending_by_source = {
                source_id: PendingEmbedding(passage_id, body)
                for passage_id, body, source_id in connection.execute(
                    """
                    SELECT id, body, gmail_message_id FROM public.mail_passages
                    WHERE gmail_message_id = ANY(%s::text[]) AND embedding IS NULL
                    """,
                    (list(source_ids),),
                )
            }
            self.assertEqual(set(pending_by_source), set(source_ids))
            self.assertEqual(save_embeddings(
                connection, [pending_by_source[source_id] for source_id in source_ids],
                embeddings[:len(bodies)], MODEL_ID,
            ), len(bodies))
            self.assertEqual(
                hybrid_search_passages(
                    connection, texts[0], query_vectors[texts[0]], MODEL_ID, limit=1,
                    gmail_message_ids=(maple,), class_phrase="oak class",
                ),
                [],
            )
            with patch.dict(
                "os.environ", SCHOOL_CHAT_LOCAL_TOKEN=token, SCHOOL_CHAT_SAMPLE_GMAIL_IDS=",".join(source_ids),
                SCHOOL_CHAT_ARCHIVE_SENDER="", SCHOOL_CHAT_LOCAL_NO_AUTH="",
            ):
                app = chat_local.create_local_app()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test",
                headers={"Authorization": f"Bearer {token}"},
            ) as client:
                # Reuse the same real MiniLM query vector in both ranking methods.
                # Share the open transaction so the API can see the temporary rows.
                with (
                    patch.object(chat_local, "connect_database", side_effect=lambda: nullcontext(connection)),
                    patch.object(
                        chat_local, "embed_passages",
                        side_effect=lambda inputs, *, truncate: [query_vectors[inputs[0]]],
                    ),
                ):
                    for (question, expected), text in zip(questions, texts, strict=True):
                        vector_matches = [
                            hit
                            for source_id in source_ids
                            for hit in search_passages(
                                connection, query_vectors[text], MODEL_ID, limit=1, gmail_message_id=source_id,
                            )
                        ]
                        vector = max(vector_matches, key=lambda hit: (hit.similarity, -hit.passage_id))
                        self.assertEqual(len(vector_matches), len(source_ids))
                        response = await client.post("/api/v1/chat/query", json={"message": question})
                        self.assertEqual(response.status_code, 200, response.text)
                        result = response.json()
                        self.assertEqual(result["status"], "answered")
                        citation, = result["citations"]
                        self.assertEqual(result["answer"], citation["quote"])
                        self.assertIn(citation["quote"], bodies.values())
                        opened = await client.get(f"/api/v1/chat/citations/{citation['id']}")
                        self.assertEqual(opened.status_code, 200)
                        self.assertEqual(opened.json(), citation)
                        vector_hit = vector.gmail_message_id == expected
                        hybrid_hit = citation["quote"] == bodies[expected]
                        vector_correct += vector_hit
                        hybrid_correct += hybrid_hit
                        print(f"{question} | vector {'hit' if vector_hit else 'miss'} | "
                              f"hybrid {'hit' if hybrid_hit else 'miss'}", flush=True)
            with connection.transaction(force_rollback=True):
                connection.execute(
                    "UPDATE public.mail_passages SET embedding = NULL, embedding_model = NULL WHERE gmail_message_id = %s",
                    (whole,),
                )
                keyword_match, = hybrid_search_passages(
                    connection, texts[-1], query_vectors[texts[-1]], MODEL_ID, limit=1, gmail_message_ids=(whole,),
                )
                self.assertEqual(keyword_match.body, bodies[whole])
        print(f"Top-1 matches on {len(questions)} questions: vector {vector_correct}, hybrid {hybrid_correct}.", flush=True)
