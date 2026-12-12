"""Opt-in read-only test of the local chat API using the stored synthetic email."""

import os
import unittest
from secrets import token_urlsafe
from unittest.mock import patch

import httpx


@unittest.skipUnless(
    os.environ.get("SCHOOL_CHAT_SUPABASE_LIVE_TEST") == "1",
    "Set SCHOOL_CHAT_SUPABASE_LIVE_TEST=1 to use the configured Supabase project.",
)
class SupabaseChatLiveTests(unittest.IsolatedAsyncioTestCase):
    async def test_chat_search_and_citation_with_local_embeddings(self):
        from school_reminders.rag import chat_local

        token = token_urlsafe(32)
        with patch.dict(
            "os.environ", SCHOOL_CHAT_LOCAL_TOKEN=token, SCHOOL_CHAT_ARCHIVE_SENDER="", SCHOOL_CHAT_LOCAL_NO_AUTH="",
        ):
            app = chat_local.create_local_app()
        expected = "Year 4 will visit the museum on 21 May 2027. Please bring a packed lunch."
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {token}"},
        ) as client:
            for question in ("trip", "Tell me about the trip", "Do I need to send food for the museum trip?"):
                with self.subTest(question=question):
                    response = await client.post("/api/v1/chat/query", json={"message": question})
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.json()["status"], "answered")
                    self.assertEqual(response.json()["answer"], expected)
                    citation, = response.json()["citations"]
            self.assertEqual(citation["quote"], expected)
            self.assertEqual(citation["email"]["subject"], "Synthetic Year 4 museum trip")
            self.assertEqual(citation["email"]["received_date"], "2027-05-10")
            self.assertEqual(citation["email"]["body"].strip(), expected)
            citation_path = f"/api/v1/chat/citations/{citation['id']}"
            opened = await client.get(citation_path)
            self.assertEqual(opened.status_code, 200)
            self.assertEqual(opened.json(), citation)
            self.assertEqual((await client.get(citation_path, headers={"Authorization": ""})).status_code, 401)

            for question in (
                "Explain photosynthesis", "When is sports day?", "How much does the museum trip cost?",
                "Is there a trip to Spain?",
            ):
                with self.subTest(question=question):
                    miss = await client.post("/api/v1/chat/query", json={"message": question})
                    self.assertEqual(miss.status_code, 200)
                    self.assertEqual(miss.json()["status"], "no_evidence")
                    self.assertEqual(miss.json()["citations"], [])
