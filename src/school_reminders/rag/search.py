"""Search approved archived passages from a local operator terminal."""

import argparse
import sys
from collections.abc import Sequence

from school_reminders.database import connect_database
from school_reminders.rag.embeddings import MODEL_ID, embed_passages
from school_reminders.rag.repository import search_passages


def main(argv: Sequence[str] | None = None) -> int:
    """Embed a question locally and print the ranked excerpts from Supabase."""
    parser = argparse.ArgumentParser(description="Search approved school mail passages using local embeddings.")
    parser.add_argument("question", help="Question to search for")
    parser.add_argument("--limit", type=int, default=5, help="Maximum number of passages to show")
    parser.add_argument("--gmail-message-id", help="Restrict the search to one archived Gmail message")
    args = parser.parse_args(argv)
    question = args.question.strip()
    if not question:
        parser.error("Provide a non-empty question")
    if args.limit < 1:
        parser.error("--limit must be positive")

    diagnostic = "Could not embed the question. Check the model installation and question length."
    try:
        query_vector, = embed_passages([question])
        diagnostic = "Could not connect to Supabase. Check SUPABASE_DB_URL."
        with connect_database() as connection:
            diagnostic = "Could not search passages. Check the mail archive migrations and pgvector installation."
            matches = search_passages(
                connection, query_vector, MODEL_ID, limit=args.limit, gmail_message_id=args.gmail_message_id,
            )
    except ImportError:
        print('[search] Install the model dependencies with python -m pip install -e ".[embeddings]".', file=sys.stderr)
        return 1
    except Exception:
        print(f"[search] {diagnostic}", file=sys.stderr)
        return 1

    if not matches:
        print("No approved passages with compatible embeddings found.")
    for match in matches:
        print(
            f"Passage {match.passage_id} | cosine similarity {match.similarity:.4f} | "
            f"Gmail ID {match.gmail_message_id} | characters [{match.start_char}, {match.end_char})"
        )
        print(match.body)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
