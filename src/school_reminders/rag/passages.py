"""Split readable mail text while preserving snapshot coordinates."""

import re
from re import Pattern

from school_reminders.domain.rag_passage import Passage

# Conservative character cap for MiniLM. The encoder also checks its tokenizer.
MAX_PASSAGE_CHARS = 240
BOUNDARIES = (
    re.compile(r"\n[^\S\n]*\n"),
    re.compile(r"\n"),
    re.compile(r"[.!?](?=\s)"),
    re.compile(r"\s+"),
)


def _last_boundary(pattern: Pattern[str], window: str) -> int:
    """Return the last usable break without creating very short passages."""
    return max((match.end() for match in pattern.finditer(window, len(window) // 2)), default=0)


def split_passages(text: str) -> list[Passage]:
    """Prefer block, sentence, and whitespace boundaries under the size cap."""
    passages = []
    start = 0
    while start < len(text):
        end = min(start + MAX_PASSAGE_CHARS, len(text))
        if end < len(text):
            window = text[start:end]
            for pattern in BOUNDARIES:
                if boundary := _last_boundary(pattern, window):
                    end = start + boundary
                    break
        section = text[start:end]
        if body := section.strip():
            body_start = start + len(section) - len(section.lstrip())
            passages.append(Passage(body_start, body_start + len(body), body))
        start = end
    return passages
