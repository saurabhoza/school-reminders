"""Metadata-only OpenTelemetry spans for the local Phoenix UI."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Literal

from opentelemetry.context import Context
from opentelemetry.trace import Span, StatusCode, Tracer, format_trace_id, get_current_span

if TYPE_CHECKING:
    from opentelemetry.sdk.trace import TracerProvider

PHOENIX_TRACES_URL = "http://127.0.0.1:6006/v1/traces"
PHOENIX_PROJECT = "school-reminders-rag"
TraceFacts = dict[str, str | int | bool]
_active_tracer: ContextVar[Tracer | None] = ContextVar("active_school_chat_tracer", default=None)


def create_phoenix_provider() -> "TracerProvider | None":
    """Enable an isolated, batched exporter to the local Phoenix endpoint."""
    if os.getenv("SCHOOL_CHAT_PHOENIX_TRACING") != "1":
        return None

    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from requests import Session

    provider = TracerProvider(resource=Resource({
        "service.name": "school-reminders-chat",
        "openinference.project.name": PHOENIX_PROJECT,
    }), shutdown_on_exit=False)
    session = Session()
    session.trust_env = False
    session.max_redirects = 0
    exporter = OTLPSpanExporter(
        endpoint=PHOENIX_TRACES_URL,
        headers={"Content-Type": "application/x-protobuf"},
        timeout=2,
        session=session,
    )
    provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=500))
    return provider


@contextmanager
def trace_request(tracer: Tracer | None, name: str) -> Iterator[tuple[str | None, TraceFacts]]:
    """Start a chat trace with no incoming request data or trace context."""
    if tracer is None:
        yield None, {}
        return

    token = _active_tracer.set(tracer)
    try:
        with _record(tracer, name, {"openinference.span.kind": "CHAIN"}, context=Context()) as (span, facts):
            span_context = span.get_span_context()
            yield format_trace_id(span_context.trace_id) if span_context.is_valid else None, facts
    finally:
        _active_tracer.reset(token)


@contextmanager
def trace_step(
    name: str,
    *,
    model: str | None = None,
    run_type: Literal["chain", "llm", "embedding", "retriever"] = "chain",
) -> Iterator[TraceFacts]:
    """Time a child span. Callers add fixed outcome codes and aggregate counts."""
    tracer = _active_tracer.get()
    if tracer is None:
        yield {}
        return

    attributes: TraceFacts = {"openinference.span.kind": run_type.upper()}
    if model is not None:
        attributes["embedding.model_name" if run_type == "embedding" else "llm.model_name"] = model
    with _record(tracer, name, attributes) as (_, facts):
        yield facts


def record_model_tokens(input_count: int, generated_count: int) -> None:
    """Record OpenInference counters so Phoenix can display model token usage."""
    if _active_tracer.get() is not None:
        get_current_span().set_attributes({
            "llm.token_count.prompt": input_count,
            "llm.token_count.completion": generated_count,
            "llm.token_count.total": input_count + generated_count,
        })


@contextmanager
def _record(
    tracer: Tracer, name: str, attributes: TraceFacts, *, context: Context | None = None,
) -> Iterator[tuple[Span, TraceFacts]]:
    facts: TraceFacts = {}
    with tracer.start_as_current_span(
        name, context=context, attributes=attributes, record_exception=False, set_status_on_exception=False,
    ) as span:
        try:
            yield span, facts
        except BaseException:
            # Exception messages and stack traces may contain private content.
            span.set_status(StatusCode.ERROR, "stage_failed")
            raise
        finally:
            span.set_attributes(facts)
