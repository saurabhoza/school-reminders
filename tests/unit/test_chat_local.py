import unittest
from datetime import datetime, timezone
from importlib.util import find_spec
from unittest.mock import patch

import httpx

from school_reminders.domain.rag_passage import ArchivedEmailDetails, PassageExcerpt
from school_reminders.dto.chat import ChatResponse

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
        with patch.dict(
            "os.environ", SCHOOL_CHAT_LOCAL_TOKEN=TOKEN, SCHOOL_CHAT_SAMPLE_GMAIL_IDS=SAMPLE_ID,
            SCHOOL_CHAT_ARCHIVE_SENDER="", SCHOOL_CHAT_LOCAL_NO_AUTH="",
        ):
            app = chat_local.create_local_app()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)
        route = patch("school_reminders.rag.event_intent._model_route", return_value="mail")
        self.route = route.start()
        self.addCleanup(route.stop)

    async def test_local_app_serves_the_chat_page_and_script_without_embedding_the_token(self):
        page = await self.client.get("/chat/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Ask about school mail", page.text)
        self.assertNotIn(TOKEN, page.text)
        self.assertEqual(page.headers["Cache-Control"], "no-store")
        script = await self.client.get("/chat/chat.js")
        self.assertEqual(script.status_code, 200)
        self.assertIn("/api/v1/chat/query", script.text)
        mode = await self.client.get("/api/v1/chat/access")
        self.assertEqual(mode.json(), {"token_required": True, "calendar_available": True})
        self.assertEqual((await self.client.post(QUERY, json={"message": "trip"})).status_code, 401)

    async def test_returns_the_ranked_excerpt_and_rechecks_citation_source(self):
        match = PassageExcerpt(7, SAMPLE_ID, 0, len(QUOTE), QUOTE)
        received = datetime(2026, 6, 1, 23, 30, tzinfo=timezone.utc)
        details = ArchivedEmailDetails("Museum trip letter", str(int(received.timestamp() * 1000)), QUOTE + "\n")
        with (
            patch.object(chat_local, "embed_passages", return_value=[[1.0]]) as embed,
            patch.object(chat_local, "connect_database") as connect,
            patch.object(chat_local, "hybrid_search_passages", return_value=[match]) as search,
            patch.object(chat_local, "passages_for_mail", side_effect=[[match], []]) as lookup,
            patch.object(chat_local, "archived_email_details", return_value=details) as email_lookup,
        ):
            response = await self.client.post(
                QUERY, json={"message": "Tell me about the trip"}, headers=HEADERS,
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["status"], "answered")
            self.assertEqual(response.json()["answer"], QUOTE)
            citation, = response.json()["citations"]
            self.assertEqual(citation["quote"], QUOTE)
            self.assertEqual(citation["email"], {
                "subject": "Museum trip letter", "received_date": "2026-06-02", "body": QUOTE + "\n",
            })
            citation_path = f"/api/v1/chat/citations/{citation['id']}"
            self.assertEqual((await self.client.get(citation_path, headers=HEADERS)).json(), citation)
            self.assertEqual((await self.client.get(citation_path, headers=HEADERS)).status_code, 404)

        connection = connect.return_value.__enter__.return_value
        embed.assert_called_once_with(["tell me about the trip"], truncate=True)
        search.assert_called_once_with(
            connection, "tell me about the trip", [1.0], chat_local.MODEL_ID,
            limit=1, gmail_message_ids=(SAMPLE_ID,), class_phrase=None,
        )
        lookup.assert_called_with(connection, (SAMPLE_ID,))
        email_lookup.assert_called_with(connection, match)

    async def test_all_events_button_and_model_share_the_calendar_action(self):
        self.route.return_value = "all"
        with (
            patch.object(chat_local, "connect_database"),
            patch.object(chat_local, "list_events", return_value=ChatResponse(status="answered", answer="Calendar")) as list_events,
        ):
            self.assertEqual((await self.client.get("/api/v1/chat/events")).status_code, 401)
            direct = await self.client.get("/api/v1/chat/events", headers=HEADERS)
            self.route.assert_not_called()
            chat = await self.client.post(QUERY, json={"message": "show me all events"}, headers=HEADERS)

        self.route.assert_called_once_with("show me all events")
        self.assertEqual(direct.json(), chat.json())
        self.assertEqual(list_events.call_count, 2)
        for call in list_events.call_args_list:
            self.assertTrue(call.args[3].all_dates)

    async def test_blocks_obvious_non_lookup_and_clarifies_ambiguous_follow_ups(self):
        cases = (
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

    async def test_free_form_question_without_matching_evidence_returns_no_source(self):
        with (
            patch.object(chat_local, "embed_passages", return_value=[[1.0]]) as embed,
            patch.object(chat_local, "connect_database"),
            patch.object(chat_local, "hybrid_search_passages", return_value=[]),
            patch.object(chat_local, "archived_email_details") as email_lookup,
        ):
            response = await self.client.post(QUERY, json={"message": "Explain photosynthesis"}, headers=HEADERS)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "no_evidence")
        self.assertEqual(response.json()["citations"], [])
        embed.assert_called_once_with(["explain photosynthesis"], truncate=True)
        email_lookup.assert_not_called()

    async def test_private_archive_is_loopback_only_and_passes_the_exact_sender_scope_to_search(self):
        with patch.dict(
            "os.environ", SCHOOL_CHAT_LOCAL_TOKEN=TOKEN, SCHOOL_CHAT_ARCHIVE_SENDER="school@example.com",
            SCHOOL_CHAT_LOCAL_NO_AUTH="",
        ):
            app = chat_local.create_local_app()

        with (
            patch.object(chat_local, "embed_passages", return_value=[[1.0]]),
            patch.object(chat_local, "connect_database") as connect,
            patch.object(chat_local, "archived_ids_for_sender", return_value=("1234",)) as sender_scope,
            patch.object(chat_local, "hybrid_search_passages", return_value=[]) as search,
        ):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("192.0.2.1", 5010)), base_url="http://localhost",
            ) as remote:
                response = await remote.post(QUERY, json={"message": "swimming"}, headers=HEADERS)
                self.assertEqual(response.status_code, 403)
                connect.assert_not_called()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://localhost",
            ) as local:
                response = await local.post(QUERY, json={"message": "swimming"}, headers=HEADERS)
                self.assertEqual(response.json()["status"], "no_evidence")

        connection = connect.return_value.__enter__.return_value
        sender_scope.assert_called_once_with(connection, "school@example.com")
        search.assert_called_once_with(
            connection, "swimming", [1.0], chat_local.MODEL_ID,
            limit=1, gmail_message_ids=("1234",), class_phrase=None,
        )

    async def test_token_free_mode_only_serves_local_same_origin_requests(self):
        with patch.dict(
            "os.environ", SCHOOL_CHAT_LOCAL_NO_AUTH="1", SCHOOL_CHAT_LOCAL_TOKEN="",
            SCHOOL_CHAT_SAMPLE_GMAIL_IDS=SAMPLE_ID, SCHOOL_CHAT_ARCHIVE_SENDER="",
        ):
            app = chat_local.create_local_app()

        with (
            patch.object(chat_local, "embed_passages", return_value=[[1.0]]),
            patch.object(chat_local, "connect_database"),
            patch.object(chat_local, "hybrid_search_passages", return_value=[]) as search,
        ):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000",
            ) as client:
                mode = await client.get("/api/v1/chat/access")
                self.assertEqual(mode.json(), {"token_required": False, "calendar_available": True})
                for headers, expected in (
                    ({"Origin": "https://example.com"}, 403),
                    ({"Origin": "http://127.0.0.1:8001"}, 403),
                    ({"Sec-Fetch-Site": "cross-site"}, 403),
                    ({"Host": "example.com"}, 400),
                ):
                    response = await client.post(QUERY, json={"message": "trip"}, headers=headers)
                    self.assertEqual(response.status_code, expected)
                search.assert_not_called()
                result = await client.post(
                    QUERY, json={"message": "trip"}, headers={"Origin": "http://127.0.0.1:8000"},
                )
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json()["status"], "no_evidence")
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("192.0.2.1", 5010)),
                base_url="http://127.0.0.1:8000",
            ) as remote:
                response = await remote.post(QUERY, json={"message": "trip"})
                self.assertEqual(response.status_code, 403)
            search.assert_called_once()
