import unittest
from importlib.util import find_spec
from unittest.mock import patch

import httpx

from school_reminders.rag.repository import PassageExcerpt

if find_spec("fastapi") is not None:
    from school_reminders.rag import chat_local


SAMPLE_ID = "synthetic-museum-test"
TOKEN = "local-test-" + "a" * 32
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
QUERY = "/api/v1/chat/query"
QUOTE = "Year 4 will visit the museum on 21 May 2027. Please bring a packed lunch."


@unittest.skipUnless(find_spec("fastapi"), 'Install the chat extra with pip install -e ".[chat]"')
class LocalChatTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        with patch.dict("os.environ", SCHOOL_CHAT_LOCAL_TOKEN=TOKEN, SCHOOL_CHAT_SAMPLE_GMAIL_ID=SAMPLE_ID):
            app = chat_local.create_local_app()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)

    async def test_local_app_serves_the_chat_page_and_script_without_embedding_the_token(self):
        page = await self.client.get("/chat/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Ask about school mail", page.text)
        self.assertNotIn(TOKEN, page.text)
        self.assertEqual(page.headers["Cache-Control"], "no-store")
        script = await self.client.get("/chat/chat.js")
        self.assertEqual(script.status_code, 200)
        self.assertIn("/api/v1/chat/query", script.text)

    async def test_returns_the_ranked_excerpt_and_rechecks_citation_approval(self):
        match = PassageExcerpt(7, SAMPLE_ID, 0, len(QUOTE), QUOTE)
        with (
            patch.object(chat_local, "embed_passages", return_value=[[1.0]]) as embed,
            patch.object(chat_local, "connect_database") as connect,
            patch.object(chat_local, "hybrid_search_passages", return_value=[match]) as search,
            patch.object(chat_local, "approved_passages_for_mail", side_effect=[[match], []]) as lookup,
        ):
            response = await self.client.post(
                QUERY, json={"message": "Do I need to send food for the museum trip?"}, headers=HEADERS,
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["status"], "answered")
            self.assertEqual(response.json()["answer"], QUOTE)
            citation, = response.json()["citations"]
            self.assertEqual(citation["quote"], QUOTE)
            citation_path = f"/api/v1/chat/citations/{citation['id']}"
            self.assertEqual((await self.client.get(citation_path, headers=HEADERS)).json(), citation)
            self.assertEqual((await self.client.get(citation_path, headers=HEADERS)).status_code, 404)

        connection = connect.return_value.__enter__.return_value
        embed.assert_called_once_with(["do i need to send food for the museum trip"])
        search.assert_called_once_with(
            connection, "do i need to send food for the museum trip", [1.0], chat_local.MODEL_ID,
            limit=1, gmail_message_ids=(SAMPLE_ID,), class_phrase=None,
        )
        lookup.assert_called_with(connection, (SAMPLE_ID,))

    async def test_blocks_unrelated_requests_before_embedding_or_connecting(self):
        cases = (
            ("Explain photosynthesis", "out_of_scope"),
            ("Write a song about the museum trip", "out_of_scope"),
            ("When is the museum trip and who else is going?", "out_of_scope"),
            ("What should I bring?", "clarification_required"),
        )
        with patch.object(chat_local, "embed_passages") as embed, patch.object(chat_local, "connect_database") as connect:
            for message, status in cases:
                response = await self.client.post(QUERY, json={"message": message}, headers=HEADERS)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["status"], status)
                self.assertEqual(response.json()["citations"], [])
        embed.assert_not_called()
        connect.assert_not_called()
