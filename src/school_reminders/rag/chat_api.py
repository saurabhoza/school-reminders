"""HTTP endpoints for chat messages and evidence excerpts."""

import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from secrets import compare_digest
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Request, Response, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from school_reminders.rag.chat import (
    ChatBackend,
    ChatRequest,
    ChatResponse,
    ChatUnavailable,
    Citation,
    ParentScope,
)


class ChatError(BaseModel):
    """A public error message safe to display in the client."""

    detail: str


def create_local_bearer_app(*, token_setting: str, parent: ParentScope, backend: ChatBackend) -> FastAPI:
    """Wire a single local test identity to a token kept in the process environment."""
    token = os.environ.get(token_setting, "")
    if len(token) < 32 or not token.isascii() or any(character.isspace() for character in token):
        raise ValueError(f"Set {token_setting} to an ASCII token of at least 32 characters without whitespace.")
    expected = token.encode("ascii")

    def authenticate(candidate: str) -> ParentScope | None:
        if compare_digest(candidate.encode("utf-8"), expected):
            return parent
        return None

    app = create_app(authenticate=authenticate, backend=backend)
    app.mount("/chat", StaticFiles(directory=Path(__file__).with_name("web"), html=True), name="chat-ui")
    return app


def create_app(
    *,
    authenticate: Callable[[str], ParentScope | None],
    backend: ChatBackend,
) -> FastAPI:
    """Create an API with a trusted credential verifier and scoped chat backend."""
    app = FastAPI(title="School Reminders Chat API", version="1.0.0")
    bearer = HTTPBearer(auto_error=False)

    def require_parent(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)],
    ) -> ParentScope:
        parent = authenticate(credentials.credentials) if credentials else None
        if parent is None:
            raise HTTPException(401, "Authentication required.", headers={"WWW-Authenticate": "Bearer"})
        return parent

    @app.middleware("http")
    async def prevent_caching(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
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

    @app.post("/api/v1/chat/query", responses=common_errors)
    def query_chat(question: ChatRequest, parent: Annotated[ParentScope, Depends(require_parent)]) -> ChatResponse:
        """Submit a question scoped to the authenticated parent."""
        return backend.answer_for(parent, question)

    @app.get(
        "/api/v1/chat/citations/{citation_id}",
        responses={**common_errors, 404: {"model": ChatError, "description": "Citation unavailable"}},
    )
    def read_citation(citation_id: UUID, parent: Annotated[ParentScope, Depends(require_parent)]) -> Citation:
        """Open an excerpt after checking current access."""
        citation = backend.citation_for(parent, citation_id)
        if citation is None:
            raise HTTPException(404, "Citation unavailable.")
        return citation

    return app
