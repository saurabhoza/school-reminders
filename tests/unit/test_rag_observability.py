"""Verify the OpenTelemetry payload at the chat boundary offline."""

import json
import unittest
from importlib.util import find_spec
from unittest.mock import Mock, patch

import httpx
from opentelemetry.trace import StatusCode, format_trace_id

from school_reminders.domain.rag_passage import ArchivedEmailDetails, PassageExcerpt
from school_reminders.rag.observability import create_phoenix_provider, record_model_tokens

if find_spec("fastapi") is not None:
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor, SpanExporter, SpanExportResult
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from school_reminders.rag import chat_local
    from school_reminders.rag.chat_api import create_app


@unittest.skipUnless(find_spec("fastapi"), 'Install the chat extra with pip install -e ".[chat]"')
class RagObservabilityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.exporter = InMemorySpanExporter()
        self.provider = TracerProvider(shutdown_on_exit=False)
        self.provider.add_span_processor(SimpleSpanProcessor(self.exporter))
        self.addCleanup(self.provider.shutdown)
        self.backend = chat_local.LocalPassageBackend(("synthetic-private-source-id",))
        self.app = self.app_with_provider(self.provider)

    def app_with_provider(self, provider):
        return create_app(
            authenticate=lambda token: chat_local.LOCAL_PARENT if token == "test-private-bearer" else None,
            backend=self.backend,
            trace_provider=provider,
        )

    async def ask(self, message):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test",
            headers={"Authorization": "Bearer test-private-bearer"},
        ) as client:
            return await client.post("/api/v1/chat/query", json={"message": message})

    async def test_mail_retrieval_exports_only_stage_metadata(self):
        passage = PassageExcerpt(1, "synthetic-private-source-id", 0, 20, "Private evidence")
        details = ArchivedEmailDetails("Private subject", "1000", "Private mail body")

        def model_route(_message):
            record_model_tokens(25, 0)
            return "mail"

        with (
            patch.dict("os.environ", LANGSMITH_TRACING="true", LANGCHAIN_TRACING_V2="true"),
            patch("langchain_core.tracers.langchain.LangChainTracer") as automatic_tracer,
            patch("school_reminders.rag.event_intent._model_route", side_effect=model_route),
            patch.object(chat_local, "connect_database"),
            patch.object(chat_local, "embed_passages", return_value=[[0.5]]),
            patch.object(chat_local, "hybrid_search_passages", return_value=[passage]),
            patch.object(chat_local, "archived_email_details", return_value=details),
        ):
            response = await self.ask("Private question about school history")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["answer"], "Private evidence")
        automatic_tracer.assert_not_called()
        spans = {span.name: span for span in self.exporter.get_finished_spans()}
        root = spans["school_chat.question"]
        router = spans["model.select_route"]
        embedding = spans["model.embed_query"]
        search = spans["supabase.hybrid_search"]
        self.assertEqual(response.headers["X-Trace-ID"], format_trace_id(root.context.trace_id))
        self.assertIsNone(root.parent)
        self.assertEqual(router.parent, spans["chat.route_question"].context)
        self.assertEqual(embedding.parent, spans["chat.search_school_mail"].context)
        self.assertEqual(search.context.trace_id, root.context.trace_id)
        self.assertGreaterEqual(search.end_time, search.start_time)
        self.assertEqual(root.attributes, {
            "openinference.span.kind": "CHAIN", "outcome": "answered", "event_count": 0, "citation_count": 1,
        })
        self.assertEqual(search.attributes, {"openinference.span.kind": "RETRIEVER", "match_count": 1})
        self.assertEqual(router.attributes["llm.token_count.prompt"], 25)
        self.assertEqual(router.attributes["llm.token_count.completion"], 0)

        exports = json.dumps([span.to_json() for span in spans.values()]).casefold()
        for private in ("private question", "private evidence", "private subject", "private mail body",
                        "test-private-bearer", "synthetic-private-source-id"):
            self.assertNotIn(private, exports)

    async def test_model_failure_trace_uses_a_fixed_error_code(self):
        with (
            patch("school_reminders.rag.event_intent._model_route", side_effect=OSError("private model error")),
            patch.object(chat_local, "connect_database") as database,
        ):
            response = await self.ask("Any things coming up at school?")

        self.assertEqual(response.status_code, 503)
        database.assert_not_called()
        spans = self.exporter.get_finished_spans()
        self.assertEqual(len(spans), 3)
        for span in spans:
            self.assertEqual(span.status.status_code, StatusCode.ERROR)
            self.assertEqual(span.status.description, "stage_failed")
            self.assertFalse(span.events)
            self.assertNotIn("private model error", span.to_json())

    async def test_chat_remains_available_if_the_trace_exporter_fails(self):
        exporter = Mock(spec=SpanExporter)
        exporter.export.return_value = SpanExportResult.FAILURE
        provider = TracerProvider(shutdown_on_exit=False)
        provider.add_span_processor(BatchSpanProcessor(exporter))
        self.addCleanup(provider.shutdown)
        self.app = self.app_with_provider(provider)

        response = await self.ask("Write a song about the school trip")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "out_of_scope")
        self.assertIn("X-Trace-ID", response.headers)
        self.assertTrue(provider.force_flush())
        exporter.export.assert_called_once()

    def test_phoenix_export_is_opt_in_and_targets_loopback(self):
        with patch.dict("os.environ", {"SCHOOL_CHAT_PHOENIX_TRACING": "0"}):
            self.assertIsNone(create_phoenix_provider())

        with (
            patch.dict("os.environ", {
                "SCHOOL_CHAT_PHOENIX_TRACING": "1",
                "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "https://external.example/v1/traces",
            }),
            patch("opentelemetry.exporter.otlp.proto.http.trace_exporter.OTLPSpanExporter") as exporter,
        ):
            provider = create_phoenix_provider()
        self.addCleanup(provider.shutdown)
        exporter.assert_called_once()
        options = exporter.call_args.kwargs
        self.assertEqual(options["endpoint"], "http://127.0.0.1:6006/v1/traces")
        self.assertEqual(options["headers"], {"Content-Type": "application/x-protobuf"})
        self.assertFalse(options["session"].trust_env)
        self.assertEqual(options["session"].max_redirects, 0)
        self.assertEqual(provider.resource.attributes["openinference.project.name"], "school-reminders-rag")
