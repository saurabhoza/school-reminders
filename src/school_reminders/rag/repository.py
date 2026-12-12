"""Store private mail snapshots and manage passage embedding work in Postgres."""

from collections.abc import Sequence
from dataclasses import dataclass
from email.utils import getaddresses
from typing import TYPE_CHECKING

from school_reminders.domain.email_message import EmailMessage
from school_reminders.rag.passages import split_passages

if TYPE_CHECKING:
    from psycopg import Connection


# Short topical searches can use exact words even with a modest cosine score.
# A partial keyword match needs stronger semantic support.
SEMANTIC_SIMILARITY = 0.38
PARTIAL_KEYWORD_SIMILARITY = 0.43
QUERY_FILLER = "please tell show find know about anything information details email mail school latest coming up"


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


def archive_mail(connection: "Connection", messages: Sequence[EmailMessage]) -> int:
    """Save each mail and its passages atomically. Return the count of new mail."""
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
    """Read a bounded batch of passages awaiting an embedding."""
    with connection.transaction():
        rows = connection.execute(
            """
            SELECT id, body
            FROM public.mail_passages
            WHERE embedding IS NULL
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
    """Write a batch only for unchanged text that still needs an embedding."""
    saved = 0
    with connection.transaction():
        for passage, vector in zip(passages, vectors, strict=True):
            saved += connection.execute(
                """
                UPDATE public.mail_passages
                SET embedding = %s::extensions.vector, embedding_model = %s
                WHERE id = %s AND body = %s AND embedding IS NULL
                """,
                (str(list(vector)), model, passage.passage_id, passage.body),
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
    """Rank passages in the same embedding space by cosine similarity."""
    with connection.transaction():
        rows = connection.execute(
            """
            SELECT id, gmail_message_id, start_char, end_char, body,
                   embedding OPERATOR(extensions.<=>) %s::extensions.vector AS distance
            FROM public.mail_passages
            WHERE embedding IS NOT NULL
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
    """Merge keyword and cosine ranks and discard weak candidates."""
    candidates = max(20, limit)
    with connection.transaction():
        rows = connection.execute(
            """
            WITH eligible AS NOT MATERIALIZED (
                SELECT p.id, p.gmail_message_id, p.start_char, p.end_char, p.body, p.fts,
                       p.embedding, p.embedding_model,
                       setweight(p.fts, 'A') || to_tsvector('english', s.subject) AS search_text
                FROM public.mail_passages AS p
                JOIN public.mail_snapshots AS s USING (gmail_message_id)
                WHERE p.gmail_message_id = ANY(%s::text[])
                  AND (%s::text IS NULL OR p.fts @@ phraseto_tsquery('english', %s)
                       OR to_tsvector('english', s.subject) @@ phraseto_tsquery('english', %s))
            ), keyword_query AS (
                SELECT to_tsquery('simple', string_agg(quote_literal(term), ' | ')) AS any_term,
                       to_tsquery('simple', string_agg(quote_literal(term), ' & ')) AS all_terms
                FROM unnest(tsvector_to_array(to_tsvector('english', %s))) AS words(term)
                WHERE term <> ALL(tsvector_to_array(to_tsvector('english', %s)))
            ), keyword_hits AS (
                SELECT id, ts_rank_cd(search_text, any_term) AS relevance, search_text @@ all_terms AS exact
                FROM eligible CROSS JOIN keyword_query
                WHERE search_text @@ any_term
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
            LEFT JOIN keyword_hits AS k USING (id)
            LEFT JOIN vector_hits AS v USING (id)
            WHERE k.exact OR 1.0 - v.distance >=
                  CASE WHEN k.id IS NULL THEN %s ELSE %s END
            ORDER BY scores.score DESC, scores.keyword_rank NULLS LAST, p.id
            LIMIT %s
            """,
            (
                list(gmail_message_ids), class_phrase, class_phrase, class_phrase, question, QUERY_FILLER,
                candidates, str(list(query_vector)), model, candidates,
                SEMANTIC_SIMILARITY, PARTIAL_KEYWORD_SIMILARITY, limit,
            ),
        ).fetchall()
    return [PassageExcerpt(*row) for row in rows]


def archived_ids_for_sender(connection: "Connection", sender: str) -> tuple[str, ...]:
    """Resolve the exact From address for the private local archive view."""
    with connection.transaction():
        rows = connection.execute(
            """
            SELECT gmail_message_id, sender
            FROM public.mail_snapshots
            WHERE gmail_message_id NOT LIKE 'synthetic-%'
            """,
        ).fetchall()
    return tuple(
        message_id for message_id, from_header in rows
        if sender.casefold() in {address.casefold() for _, address in getaddresses([from_header])}
    )


def passages_for_mail(
    connection: "Connection", gmail_message_ids: Sequence[str],
) -> list[PassageExcerpt]:
    """Read citation excerpts within the authorized sources."""
    with connection.transaction():
        rows = connection.execute(
            """
            SELECT id, gmail_message_id, start_char, end_char, body
            FROM public.mail_passages
            WHERE gmail_message_id = ANY(%s::text[])
            """,
            (list(gmail_message_ids),),
        ).fetchall()
    return [PassageExcerpt(*row) for row in rows]


def archived_email_details(connection: "Connection", passage: PassageExcerpt) -> ArchivedEmailDetails | None:
    """Return email details for the exact stored passage and source pair."""
    with connection.transaction():
        row = connection.execute(
            """
            SELECT s.subject, s.internal_date_ms, s.readable_body
            FROM public.mail_snapshots AS s
            JOIN public.mail_passages AS p USING (gmail_message_id)
            WHERE s.gmail_message_id = %s AND p.id = %s
            """,
            (passage.gmail_message_id, passage.passage_id),
        ).fetchone()
    return ArchivedEmailDetails(*row) if row is not None else None
