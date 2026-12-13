import unittest
from importlib.util import find_spec
from unittest.mock import Mock, patch
from uuid import uuid4

import httpx

from school_reminders.domain.parent_scope import ParentScope
from school_reminders.dto.chat import ChatRequest
from school_reminders.rag.chat import ChatUnavailable

if find_spec("fastapi") is not None:
    from school_reminders.rag.chat_api import create_app
    from school_reminders.rag.chat_demo import DEMO_PARENT, TRIP, DemoChatBackend, create_demo_app


QUERY = "/api/v1/chat/query"
CITATIONS = "/api/v1/chat/citations"
DEMO_HEADERS = {"Authorization": "Bearer demo-token"}
OTHER_HEADERS = {"Authorization": "Bearer other-token"}
OTHER_PARENT = ParentScope(household_id="other", year="Year 4")


@unittest.skipUnless(find_spec("fastapi"), 'Install the chat extra with pip install -e ".[chat]"')
class ChatApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.backend = Mock(wraps=DemoChatBackend())
        self.authenticate = Mock(side_effect={"demo-token": DEMO_PARENT, "other-token": OTHER_PARENT}.get)
        self.app = create_app(authenticate=self.authenticate, backend=self.backend)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)

    async def test_turn_returns_an_exact_citation_and_supports_a_scoped_follow_up(self):
        result = await self.client.post(QUERY, json={"message": " When is the museum trip? "}, headers=DEMO_HEADERS)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers["Cache-Control"], "no-store")
        answer = result.json()
        self.assertEqual(answer["status"], "answered")
        self.assertEqual(answer["citations"], [TRIP.model_dump(mode="json")])
        self.backend.answer_for.assert_called_once_with(DEMO_PARENT, ChatRequest(message="When is the museum trip?"))

        citation_id = answer["citations"][0]["id"]
        opened = await self.client.get(f"{CITATIONS}/{citation_id}", headers=DEMO_HEADERS)
        self.assertEqual(opened.status_code, 200)
        self.assertEqual(opened.json(), answer["citations"][0])
        self.assertEqual(opened.headers["Cache-Control"], "no-store")

        follow_up = {"message": "What should I bring?", "context_citation_id": citation_id}
        continued = await self.client.post(QUERY, json=follow_up, headers=DEMO_HEADERS)
        self.assertEqual(continued.json()["answer"], "Please bring a packed lunch.")
        other = await self.client.post(QUERY, json=follow_up, headers=OTHER_HEADERS)
        self.assertEqual(other.json()["citations"], [])
        follow_up["context_citation_id"] = str(uuid4())
        guessed = await self.client.post(QUERY, json=follow_up, headers=DEMO_HEADERS)
        self.assertEqual(guessed.json()["status"], "clarification_required")

    async def test_requires_authentication_before_backend_calls(self):
        no_token = await self.client.post(QUERY, json={"message": "When is the museum trip?"})
        invalid = await self.client.get(f"{CITATIONS}/{TRIP.id}", headers={"Authorization": "Bearer invalid"})
        for result in (no_token, invalid):
            self.assertEqual(result.status_code, 401)
            self.assertEqual(result.headers["WWW-Authenticate"], "Bearer")
        self.assertEqual(self.backend.mock_calls, [])

    async def test_unknown_and_cross_household_citations_return_the_same_404(self):
        unknown = await self.client.get(f"{CITATIONS}/{uuid4()}", headers=DEMO_HEADERS)
        withheld = await self.client.get(f"{CITATIONS}/{TRIP.id}", headers=OTHER_HEADERS)
        self.assertEqual(unknown.status_code, 404)
        self.assertEqual(withheld.status_code, 404)
        self.assertEqual(unknown.json(), withheld.json())

    async def test_invalid_input_is_rejected_without_echoing_private_data(self):
        for payload in ({"message": "   "}, {"message": "private " * 100},
                        {"message": "Private question", "household_id": "override"},
                        {"message": "Private question", "context_citation_id": "invalid"}):
            with self.subTest(payload=payload):
                result = await self.client.post(QUERY, json=payload, headers=DEMO_HEADERS)
                self.assertEqual(result.status_code, 422)
                self.assertEqual(result.json(), {"detail": "Invalid chat request."})
        malformed = await self.client.post(
            QUERY, content='{"message":"Private question"',
            headers={**DEMO_HEADERS, "Content-Type": "application/json"},
        )
        self.assertEqual(malformed.status_code, 422)
        self.assertEqual(malformed.json(), {"detail": "Invalid chat request."})
        self.backend.answer_for.assert_not_called()

    async def test_distinct_non_answer_outcomes_and_safe_service_failure(self):
        for message, status in (
            ("What should I bring?", "clarification_required"),
            ("When is sports day?", "no_evidence"),
            ("Explain photosynthesis", "out_of_scope"),
        ):
            result = await self.client.post(QUERY, json={"message": message}, headers=DEMO_HEADERS)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()["status"], status)
            self.assertEqual(result.json()["citations"], [])

        self.backend.answer_for.side_effect = ChatUnavailable("Private provider detail")
        outage = await self.client.post(QUERY, json={"message": "When is the museum trip?"}, headers=DEMO_HEADERS)
        self.assertEqual(outage.status_code, 503)
        self.assertEqual(outage.json(), {"detail": "Chat is temporarily unavailable."})

    async def test_openapi_documents_bearer_auth_and_the_error_contract(self):
        openapi = (await self.client.get("/openapi.json")).json()
        query = openapi["paths"][QUERY]["post"]
        self.assertEqual(query["security"], [{"HTTPBearer": []}])
        self.assertEqual(set(query["responses"]), {"200", "401", "422", "503"})

    async def test_local_demo_uses_the_configured_token(self):
        token = "test-" + "a" * 32
        with patch.dict("os.environ", {"SCHOOL_CHAT_DEMO_TOKEN": ""}):
            with self.assertRaisesRegex(ValueError, "SCHOOL_CHAT_DEMO_TOKEN"):
                create_demo_app()
        with patch.dict("os.environ", {"SCHOOL_CHAT_DEMO_TOKEN": token}):
            app = create_demo_app()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            result = await client.post(QUERY, json={"message": "When is the museum trip?"},
                                       headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(result.status_code, 200)
