BEGIN;

SET LOCAL lock_timeout = '5s';

ALTER TABLE school_rag.mail_snapshots SET SCHEMA public;
ALTER TABLE school_rag.mail_passages SET SCHEMA public;

ALTER TABLE public.mail_snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.mail_passages ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.mail_snapshots, public.mail_passages FROM PUBLIC;
REVOKE ALL ON SEQUENCE public.mail_passages_id_seq FROM PUBLIC;

-- Keep the raw archive and passage tables outside the client API's grants.
DO $$
DECLARE
    api_role NAME;
BEGIN
    FOR api_role IN
        SELECT rolname
        FROM pg_roles
        WHERE rolname IN ('anon', 'authenticated', 'authenticator', 'service_role')
    LOOP
        EXECUTE format(
            'REVOKE ALL ON TABLE public.mail_snapshots, public.mail_passages FROM %I', api_role
        );
        EXECUTE format('REVOKE ALL ON SEQUENCE public.mail_passages_id_seq FROM %I', api_role);
    END LOOP;
END $$;

COMMIT;
