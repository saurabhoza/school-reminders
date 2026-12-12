BEGIN;

CREATE SCHEMA IF NOT EXISTS extensions;
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA extensions;

CREATE SCHEMA school_rag;
REVOKE ALL ON SCHEMA school_rag FROM PUBLIC;

CREATE TABLE school_rag.mail_snapshots (
    gmail_message_id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    rfc_message_id TEXT NOT NULL,
    sender TEXT NOT NULL,
    subject TEXT NOT NULL,
    date_header TEXT NOT NULL,
    internal_date_ms TEXT NOT NULL,
    raw_base64url TEXT NOT NULL,
    readable_body TEXT NOT NULL,
    archived_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE school_rag.mail_passages (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    gmail_message_id TEXT NOT NULL
        REFERENCES school_rag.mail_snapshots(gmail_message_id) ON DELETE CASCADE,
    start_char INTEGER NOT NULL CHECK (start_char >= 0),
    end_char INTEGER NOT NULL CHECK (end_char > start_char),
    body TEXT NOT NULL CHECK (char_length(body) = end_char - start_char),
    approved_at TIMESTAMPTZ,
    fts TSVECTOR GENERATED ALWAYS AS (
        CASE WHEN approved_at IS NOT NULL THEN to_tsvector('english', body) END
    ) STORED,
    embedding extensions.VECTOR(384),
    embedding_model TEXT,
    UNIQUE (gmail_message_id, start_char, end_char),
    CHECK ((embedding IS NULL) = (embedding_model IS NULL)),
    CHECK (embedding IS NULL OR approved_at IS NOT NULL)
);

CREATE INDEX mail_passages_fts_idx ON school_rag.mail_passages USING GIN (fts)
    WHERE approved_at IS NOT NULL;
CREATE INDEX mail_passages_pending_idx ON school_rag.mail_passages (id)
    WHERE approved_at IS NOT NULL AND embedding IS NULL;

REVOKE ALL ON ALL TABLES IN SCHEMA school_rag FROM PUBLIC;
ALTER TABLE school_rag.mail_snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE school_rag.mail_passages ENABLE ROW LEVEL SECURITY;

COMMIT;
