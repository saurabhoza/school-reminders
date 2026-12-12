BEGIN;

SET LOCAL lock_timeout = '5s';

-- Preserve historical review timestamps without using them for indexing.
ALTER TABLE public.mail_passages DROP COLUMN fts;
DROP INDEX public.mail_passages_pending_idx;

DO $$
DECLARE
    approval_check NAME;
BEGIN
    SELECT c.conname INTO STRICT approval_check
    FROM pg_constraint AS c
    JOIN pg_attribute AS a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey)
    WHERE c.conrelid = 'public.mail_passages'::regclass
      AND c.contype = 'c'
      AND a.attname = 'approved_at';

    EXECUTE format('ALTER TABLE public.mail_passages DROP CONSTRAINT %I', approval_check);
END $$;

ALTER TABLE public.mail_passages
    ADD COLUMN fts TSVECTOR GENERATED ALWAYS AS (to_tsvector('english', body)) STORED;

CREATE INDEX mail_passages_fts_idx ON public.mail_passages USING GIN (fts);
CREATE INDEX mail_passages_pending_idx ON public.mail_passages (id) WHERE embedding IS NULL;

COMMENT ON COLUMN public.mail_passages.approved_at IS 'Legacy review timestamp. Indexing and retrieval do not use it.';

COMMIT;
