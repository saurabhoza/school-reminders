"""Store private mail snapshots and manage passage embedding work in Postgres."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from school_reminders.domain.email_message import EmailMessage
from school_reminders.rag.passages import split_passages

if TYPE_CHECKING:
    from psycopg import Connection


@dataclass(frozen=True)
class PendingEmbedding:
    """An approved span and the approval version observed when reading it."""

    passage_id: int
    body: str
    approved_at: datetime


@dataclass(frozen=True)
class PassageExcerpt:
    """An approved excerpt with its exact coordinates in the archived mail."""

    passage_id: int
    gmail_message_id: str
    start_char: int
    end_char: int
    body: str


@dataclass(frozen=True)
class PassageMatch(PassageExcerpt):
    """A vector search result with its cosine similarity."""

    similarity: float


def archive_mail(connection: "Connection", messages: Sequence[EmailMessage]) -> int:
    """Save each mail and its unapproved passages atomically. Return the count of new mail."""
    archived = 0
    for message in messages:
        # PostgreSQL text cannot store NUL. Preserve it in the original MIME.
        body = message.text.replace("\0", "\ufffd")
        with connection.transaction():
            inserted = connection.execute(
                """
                INSERT INTO public.mail_snapshots (
                    gmail_message_id, thread_id, rfc_message_id, sender, subject,
                    date_header, internal_date_ms, raw_base64url, readable_body
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (gmail_message_id) DO NOTHING
                RETURNING gmail_message_id
                """,
                (
                    message.message_id, message.thread_id,
                    message.rfc_message_id.replace("\0", "\ufffd"),
                    message.sender.replace("\0", "\ufffd"), message.subject.replace("\0", "\ufffd"),
                    message.date.replace("\0", "\ufffd"), message.internal_date_ms,
                    message.raw_base64url, body,
                ),
            ).fetchone()
            if inserted is None:
                continue
            with connection.cursor() as cursor:
                cursor.executemany(
                    """
                    INSERT INTO public.mail_passages (gmail_message_id, start_char, end_char, body)
                    VALUES (%s, %s, %s, %s)
                    """,
                    [
                        (message.message_id, passage.start, passage.end, passage.text)
                        for passage in split_passages(body)
                    ],
                )
            archived += 1
    return archived


def pending_embeddings(connection: "Connection", limit: int) -> list[PendingEmbedding]:
    """Read a bounded batch of approved passages awaiting an embedding."""
    with connection.transaction():
        rows = connection.execute(
            """
            SELECT id, body, approved_at
            FROM public.mail_passages
            WHERE approved_at IS NOT NULL AND embedding IS NULL
            ORDER BY id
            LIMIT %s
            """,
            (limit,),
        ).fetchall()
    return [PendingEmbedding(*row) for row in rows]


def save_embeddings(
    connection: "Connection",
    passages: Sequence[PendingEmbedding],
    vectors: Sequence[Sequence[float]],
    model: str,
) -> int:
    """Write a batch while respecting approvals changed after it was read."""
    saved = 0
    with connection.transaction():
        for passage, vector in zip(passages, vectors, strict=True):
            saved += connection.execute(
                """
                UPDATE public.mail_passages
                SET embedding = %s::extensions.vector, embedding_model = %s
                WHERE id = %s AND approved_at = %s AND embedding IS NULL
                """,
                (str(list(vector)), model, passage.passage_id, passage.approved_at),
            ).rowcount
    return saved


def search_passages(
    connection: "Connection",
    query_vector: Sequence[float],
    model: str,
    *,
    limit: int,
    gmail_message_id: str | None = None,
) -> list[PassageMatch]:
    """Rank approved passages in the same embedding space by cosine similarity."""
    with connection.transaction():
        rows = connection.execute(
            """
            SELECT id, gmail_message_id, start_char, end_char, body,
                   embedding OPERATOR(extensions.<=>) %s::extensions.vector AS distance
            FROM public.mail_passages
            WHERE approved_at IS NOT NULL
              AND embedding IS NOT NULL
              AND embedding_model = %s
              AND (%s::text IS NULL OR gmail_message_id = %s)
            ORDER BY distance, id
            LIMIT %s
            """,
            (str(list(query_vector)), model, gmail_message_id, gmail_message_id, limit),
        ).fetchall()
    return [
        PassageMatch(passage_id, message_id, start, end, body, 1.0 - distance)
        for passage_id, message_id, start, end, body, distance in rows
    ]


def hybrid_search_passages(
    connection: "Connection",
    question: str,
    query_vector: Sequence[float],
    model: str,
    *,
    gmail_message_ids: Sequence[str],
    limit: int,
    class_phrase: str | None = None,
) -> list[PassageExcerpt]:
    """Merge keyword and cosine ranks within the approved source and class scope."""
    candidates = max(20, limit)
    with connection.transaction():
        rows = connection.execute(
            """
            WITH eligible AS NOT MATERIALIZED (
                SELECT id, gmail_message_id, start_char, end_char, body, fts, embedding, embedding_model
                FROM public.mail_passages
                WHERE approved_at IS NOT NULL AND gmail_message_id = ANY(%s::text[])
                  AND (%s::text IS NULL OR fts @@ phraseto_tsquery('english', %s))
            ), keyword_query AS (
                SELECT to_tsquery('simple', string_agg(quote_literal(term), ' | ')) AS terms
                FROM unnest(tsvector_to_array(to_tsvector('english', %s))) AS words(term)
            ), keyword_hits AS (
                SELECT id, ts_rank_cd(fts, terms) AS relevance
                FROM eligible CROSS JOIN keyword_query
                WHERE fts @@ terms
                ORDER BY relevance DESC, id
                LIMIT %s
            ), vector_hits AS (
                SELECT id, embedding OPERATOR(extensions.<=>) %s::extensions.vector AS distance
                FROM eligible
                WHERE embedding IS NOT NULL AND embedding_model = %s
                ORDER BY distance, id
                LIMIT %s
            ), ranks AS (
                SELECT id, row_number() OVER (ORDER BY relevance DESC, id) AS rank, true AS is_keyword
                FROM keyword_hits
                UNION ALL
                SELECT id, row_number() OVER (ORDER BY distance, id) AS rank, false AS is_keyword
                FROM vector_hits
            ), scores AS (
                SELECT id, sum(1.0 / (60 + rank)) AS score,
                       min(rank) FILTER (WHERE is_keyword) AS keyword_rank
                FROM ranks
                GROUP BY id
            )
            SELECT p.id, p.gmail_message_id, p.start_char, p.end_char, p.body
            FROM scores JOIN eligible AS p USING (id)
            ORDER BY scores.score DESC, scores.keyword_rank NULLS LAST, p.id
            LIMIT %s
            """,
            (
                list(gmail_message_ids), class_phrase, class_phrase, question,
                candidates, str(list(query_vector)), model, candidates, limit,
            ),
        ).fetchall()
    return [PassageExcerpt(*row) for row in rows]


def approved_passages_for_mail(
    connection: "Connection", gmail_message_ids: Sequence[str],
) -> list[PassageExcerpt]:
    """Read currently approved citation excerpts within the authorized sources."""
    with connection.transaction():
        rows = connection.execute(
            """
            SELECT id, gmail_message_id, start_char, end_char, body
            FROM public.mail_passages
            WHERE gmail_message_id = ANY(%s::text[])
              AND approved_at IS NOT NULL
            """,
            (list(gmail_message_ids),),
        ).fetchall()
    return [PassageExcerpt(*row) for row in rows]
