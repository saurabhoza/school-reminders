"""Embed archived mail passages on the machine running this command."""

import argparse
from collections.abc import Sequence
from math import isfinite

from school_reminders.database import connect_database
from school_reminders.rag.repository import pending_embeddings, save_embeddings

MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
MODEL_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
MODEL_ID = f"{MODEL_NAME}@{MODEL_REVISION}"
VECTOR_DIMENSIONS = 384


def embed_passages(bodies: list[str], *, truncate: bool = False) -> list[list[float]]:
    """Use the same pinned local CPU model for mail passages and search queries."""
    from huggingface_hub import snapshot_download
    from sentence_transformers import SentenceTransformer

    model_directory = snapshot_download(
        MODEL_NAME,
        revision=MODEL_REVISION,
        token=False,
        allow_patterns=[
            "*.json", "vocab.txt", "model.safetensors", "1_Pooling/config.json",
        ],
    )
    model = SentenceTransformer(
        model_directory, device="cpu", local_files_only=True, trust_remote_code=False,
        model_kwargs={"use_safetensors": True},
    )
    if not truncate:
        tokens = model.tokenizer(bodies, truncation=False)["input_ids"]
        if any(len(sequence) > model.max_seq_length for sequence in tokens):
            raise ValueError("The text exceeds the embedding token limit.")
    vectors = model.encode(bodies, normalize_embeddings=True, show_progress_bar=False).tolist()
    if len(vectors) != len(bodies) or any(
        len(vector) != VECTOR_DIMENSIONS or not all(map(isfinite, vector)) or not any(vector)
        for vector in vectors
    ):
        raise ValueError("The embedding model returned invalid vectors.")
    return vectors


def main(argv: Sequence[str] | None = None) -> int:
    """Process a bounded batch. Failures leave pending passages available for retry."""
    parser = argparse.ArgumentParser(description="Embed archived school mail passages locally.")
    parser.add_argument("--limit", type=int, default=256, help="Maximum passages to process")
    args = parser.parse_args(argv)
    if args.limit < 1:
        parser.error("--limit must be positive")

    diagnostic = "Could not connect to Supabase. Check SUPABASE_DB_URL."
    try:
        with connect_database() as connection:
            diagnostic = "Could not read pending passages. Check the mail archive migration."
            passages = pending_embeddings(connection, args.limit)
            if not passages:
                print("[index] No passages awaiting embeddings.", flush=True)
                return 0
            print(f"[index] Embedding {len(passages)} passage(s).", flush=True)
            diagnostic = "Could not embed the batch. Check the pinned model and passage token limits."
            vectors = embed_passages([passage.body for passage in passages])
            diagnostic = "Could not store the embeddings. Check the database and pgvector installation."
            saved = save_embeddings(connection, passages, vectors, MODEL_ID)
    except ImportError:
        print('[index] Install the model dependencies with python -m pip install -e ".[embeddings]".', flush=True)
        return 1
    except Exception:
        print(f"[index] {diagnostic}", flush=True)
        return 1
    print(f"[index] Stored {saved} embedding(s).", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
