"""Passages, search results, and source details for archived school mail."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Passage:
    """Verbatim text with zero-based, end-exclusive character offsets."""

    start: int
    end: int
    text: str


@dataclass(frozen=True)
class PendingEmbedding:
    """A passage and the exact text to embed."""

    passage_id: int
    body: str


@dataclass(frozen=True)
class PassageExcerpt:
    """An excerpt with its exact coordinates in the archived mail."""

    passage_id: int
    gmail_message_id: str
    start_char: int
    end_char: int
    body: str


@dataclass(frozen=True)
class PassageMatch(PassageExcerpt):
    """A vector search result with its cosine similarity."""

    similarity: float


@dataclass(frozen=True)
class ArchivedEmailDetails:
    """Stored email metadata and the readable body."""

    subject: str
    received_ms: str
    body: str | None
