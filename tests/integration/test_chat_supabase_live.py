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
        with patch.dict("os.environ", SCHOOL_CHAT_LOCAL_TOKEN=token):
            app = chat_local.create_local_app()
        expected = "Year 4 will visit the museum on 21 May 2027. Please bring a packed lunch."
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {token}"},
        ) as client:
            response = await client.post(
                "/api/v1/chat/query", json={"message": "Do I need to send food for the museum trip?"},
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["status"], "answered")
            self.assertEqual(response.json()["answer"], expected)
            citation, = response.json()["citations"]
            self.assertEqual(citation["quote"], expected)
            citation_path = f"/api/v1/chat/citations/{citation['id']}"
            opened = await client.get(citation_path)
            self.assertEqual(opened.status_code, 200)
            self.assertEqual(opened.json(), citation)
            self.assertEqual((await client.get(citation_path, headers={"Authorization": ""})).status_code, 401)

            with (
                patch.object(chat_local, "embed_passages") as embed,
                patch.object(chat_local, "connect_database") as connect,
            ):
                unrelated = await client.post("/api/v1/chat/query", json={"message": "Explain photosynthesis"})
            self.assertEqual(unrelated.status_code, 200)
            self.assertEqual(unrelated.json()["status"], "out_of_scope")
            self.assertEqual(unrelated.json()["citations"], [])
            embed.assert_not_called()
            connect.assert_not_called()
