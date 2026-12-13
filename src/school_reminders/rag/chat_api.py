"""HTTP endpoints for chat messages and evidence excerpts."""

import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from secrets import compare_digest
from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Request, Response, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from school_reminders.domain.parent_scope import ParentScope
from school_reminders.dto.chat import ChatAccessMode, ChatError, ChatRequest, ChatResponse, Citation
from school_reminders.rag.chat import ChatBackend, ChatUnavailable
from school_reminders.rag.observability import create_phoenix_provider, trace_request

if TYPE_CHECKING:
    from opentelemetry.sdk.trace import TracerProvider


def create_local_chat_app(
    *,
    token_setting: str | None,
    parent: ParentScope,
    backend: ChatBackend,
    loopback_only: bool = False,
    event_listing: Callable[[ParentScope], ChatResponse] | None = None,
) -> FastAPI:
    """Serve the local UI with optional token-free loopback access."""
    expected = None
    if token_setting is not None:
        token = os.environ.get(token_setting, "")
        if len(token) < 32 or not token.isascii() or any(character.isspace() for character in token):
            raise ValueError(f"Set {token_setting} to an ASCII token of at least 32 characters without whitespace.")
        expected = token.encode("ascii")

    def authenticate(candidate: str) -> ParentScope | None:
        if expected is not None and compare_digest(candidate.encode("utf-8"), expected):
            return parent
        return None

    app = create_app(
        authenticate=authenticate, backend=backend, loopback_only=loopback_only,
        development_parent=parent if token_setting is None else None, event_listing=event_listing,
        trace_provider=create_phoenix_provider(),
    )

    @app.get("/api/v1/chat/access", include_in_schema=False)
    def read_access_mode() -> ChatAccessMode:
        return ChatAccessMode(token_required=token_setting is not None, calendar_available=event_listing is not None)

    app.mount("/chat", StaticFiles(directory=Path(__file__).with_name("web"), html=True), name="chat-ui")
    return app


def create_app(
    *,
    authenticate: Callable[[str], ParentScope | None],
    backend: ChatBackend,
    loopback_only: bool = False,
    development_parent: ParentScope | None = None,
    event_listing: Callable[[ParentScope], ChatResponse] | None = None,
    trace_provider: "TracerProvider | None" = None,
) -> FastAPI:
    """Create an API with a trusted credential verifier and scoped chat backend."""
    tracer = trace_provider.get_tracer("school_reminders.rag") if trace_provider is not None else None

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if trace_provider is not None:
                trace_provider.shutdown()

    app = FastAPI(title="School Reminders Chat API", version="1.0.0", lifespan=lifespan)
    bearer = HTTPBearer(auto_error=False)
    restrict_to_loopback = loopback_only or development_parent is not None
    if restrict_to_loopback:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]"])

    def require_parent(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)],
    ) -> ParentScope:
        if development_parent is not None:
            return development_parent
        parent = authenticate(credentials.credentials) if credentials else None
        if parent is None:
            raise HTTPException(401, "Authentication required.", headers={"WWW-Authenticate": "Bearer"})
        return parent

    @app.middleware("http")
    async def enforce_request_boundary(
        request: Request, call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if restrict_to_loopback:
            origin = request.headers.get("origin")
            same_origin = f"{request.url.scheme}://{request.url.netloc}"
            if (
                request.client is None or request.client.host not in {"127.0.0.1", "::1"}
                or (origin is not None and origin != same_origin)
                or request.headers.get("sec-fetch-site") in {"same-site", "cross-site"}
            ):
                return JSONResponse(status_code=403, content={"detail": "This preview is available locally only."})
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, _error: RequestValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": "Invalid chat request."})

    @app.exception_handler(ChatUnavailable)
    async def unavailable(_request: Request, _error: ChatUnavailable) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": "Chat is temporarily unavailable."})

    common_errors = {
        401: {"model": ChatError, "description": "Authentication required"},
        422: {"model": ChatError, "description": "Invalid request"},
        503: {"model": ChatError, "description": "Chat temporarily unavailable"},
    }

    def traced_answer(name: str, response: Response, answer: Callable[[], ChatResponse]) -> ChatResponse:
        with trace_request(tracer, name) as (trace_id, facts):
            result = answer()
            facts["outcome"] = result.status
            event_items = result.event_list.events if result.event_list is not None else ()
            facts["event_count"] = len(event_items)
            facts["citation_count"] = len(result.citations) + len(event_items)
            if trace_id is not None:
                response.headers["X-Trace-ID"] = trace_id
            return result

    @app.post("/api/v1/chat/query", responses=common_errors)
    def query_chat(
        question: ChatRequest, response: Response, parent: Annotated[ParentScope, Depends(require_parent)],
    ) -> ChatResponse:
        """Submit a question scoped to the authenticated parent."""
        return traced_answer("school_chat.question", response, lambda: backend.answer_for(parent, question))

    if event_listing is not None:
        @app.get("/api/v1/chat/events", responses=common_errors)
        def get_events(response: Response, parent: Annotated[ParentScope, Depends(require_parent)]) -> ChatResponse:
            """List the authorized calendar directly."""
            return traced_answer("school_chat.all_events", response, lambda: event_listing(parent))

    @app.get(
        "/api/v1/chat/citations/{citation_id}",
        responses={**common_errors, 404: {"model": ChatError, "description": "Citation unavailable"}},
    )
    def read_citation(
        citation_id: UUID, response: Response, parent: Annotated[ParentScope, Depends(require_parent)],
    ) -> Citation:
        """Open an excerpt after checking current access."""
        with trace_request(tracer, "school_chat.citation") as (trace_id, facts):
            citation = backend.citation_for(parent, citation_id)
            facts["found"] = citation is not None
            if trace_id is not None:
                response.headers["X-Trace-ID"] = trace_id
        if citation is None:
            raise HTTPException(404, "Citation unavailable.")
        return citation

    return app
