# School email RAG architecture review

**Status** Proposed for one household and one Gmail mailbox.

Archive every matching school email before running extraction. Use the existing Supabase Postgres database for the archive, verified reminders, and passage search. Start with PostgreSQL full-text search, then add local embeddings and measure whether hybrid retrieval improves answers. Chat uses the archived passages as evidence and queries validated reminder dates directly.

## Scope and current system

The first release serves an authenticated parent asking about school notices, including undated instructions and announcements. It covers email bodies and linked Microsoft Sway text already within the reader's coverage. Attachment extraction, OCR, audio, video, onward links, and support for additional households are outside the first release. Original MIME still retains any attachment bytes already present in the message, subject to the archive retention policy.

The Gmail adapter already retrieves raw MIME, filters the configured sender, and verifies the decoded From address. The current CLI writes source text and reminders only after classification succeeds. Raw MIME and Sway snapshots can be present in the private export, while the existing source writer stores the body text and metadata. The new archive moves ahead of classification and gives each citation a durable source. [Gmail adapter](../email/gmail.py) · [CLI](../cli.py) · [Persistence](../persistence.py)

The daily and weekly digests are existing delivery paths. The archive and chat components do not call SMTP. If the daily scan adopts the archive service, its digest window and sending behavior must be verified separately from the worker's replay behavior.

## Components and deployment

```mermaid
flowchart LR
    Gmail["Gmail read-only"] --> Sync["Scheduled Python sync"]
    Sync --> Archive["Postgres source archive"]
    Sync --> Jobs["Postgres jobs and cursor"]
    Archive --> Worker["Python processing worker"]
    Jobs --> Worker
    Worker --> Passages["Text passages and search indexes"]
    Worker --> Reminders["Verified reminders"]
    Parent["Parent"] --> API["Authenticated chat API"]
    Passages --> API
    Reminders --> API
    API --> Answer["Cited answer or source results"]
```

| Component | Proposed choice | Reason |
| --- | --- | --- |
| Gmail sync | Existing Python adapter and a 15-minute scheduler | A single mailbox can use polling and recover from a missed run using its cursor. If measured freshness later requires push, Gmail watch and Pub/Sub can trigger the same sync. [Gmail sync](https://developers.google.com/workspace/gmail/api/guides/sync) · [Gmail push](https://developers.google.com/workspace/gmail/api/guides/push) |
| Runtime | One private, always-on host with Docker Compose | Run a scheduled sync, a processing worker, and eventually a FastAPI service. Use dedicated credentials per responsibility. The host is the single point of failure for fresh indexing and chat. The database keeps work durable during a restart. |
| Database | Supabase Postgres with psycopg and repository SQL migrations | Store the archive, queue, citations, and reminders transactionally. Place MIME bytes in a restricted table for the first release if this storage boundary is approved. Reassess object storage if attachment volume materially affects database size or restore time. |
| Retrieval | GIN-indexed `tsvector`, then exact cosine search with `pgvector` | Bring up keyword search with no inference dependency. Add approximate vector indexing only when measured query latency exceeds the target at the actual corpus size. [Supabase hybrid search](https://supabase.com/docs/guides/ai/hybrid-search) |
| Models | Local Sentence Transformers for embeddings and a local generation runtime for chat | Benchmark on the deployment host. Keep external AI processing on the existing explicitly enabled extraction path within its current scope. Any expansion to additional content, chat queries, or embeddings requires a separate product decision. |

## Ingestion and recovery

1. Establish a Gmail history baseline before the first bounded backfill. Page through the chosen receipt window, verify the sender, and save each matching message. Replay changes from the baseline after the backfill so mail arriving during it is covered. Start with one school term as the proposed backfill window.
2. For each archived message, commit the metadata, original MIME, and pending processing work together. Use the Gmail message ID within the configured mailbox as the logical identity. Verify the sender before archiving. If the sender is verified and body conversion fails, retain the original with a processing failure that can be retried. Record unresolved fetch or sender-verification failures without admitting their content to the archive.
3. Poll `history.list` from the stored mailbox cursor, page through message additions, and deduplicate IDs. Serialize syncs per mailbox. Advance the cursor only when the batch has been fully enumerated and each relevant message is either archived, conclusively skipped, or recorded for durable fetch retry. Never advance it on a partial history read. If the cursor expires, reconcile the entire configured intake window and establish a new baseline with the same replay procedure. [Gmail history API](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.history/list)
4. Claim jobs with a database lease, retry transient failures with bounded backoff, and make exhausted failures visible for replay. Use idempotent writes keyed by source, stage and processing version. Commit each stage's output and completion status together. A worker restart can replay a job without duplicating passages or reminders.

## Data transformation and provenance

Python performs deterministic content conversion. The MIME parser decodes the original message and selects the plain-text body or derives readable text from HTML. The Sway adapter retrieves supported newsletter text and records the URL and fetch time. Preserve a content hash and parser version with each immutable snapshot. An unchanged snapshot can be reused on replay.

The passage worker splits the snapshot by headings and paragraphs, with long sections divided to stay within the selected tokenizer budget. A short email can be one passage. Store its verbatim text and zero-based start-inclusive, end-exclusive character offsets into that snapshot. Title and heading may influence ranking without changing the quote. For HTML-derived bodies, label citations as quoting the readable snapshot. Existing extractor offsets into HTML, subject, or Sway text must retain their original coordinate system. [MIME parser](../email/mime.py) · [Evidence segments](../email/notices.py) · [Sway reader](../email/sway.py)

The structured notice job can reuse the current extractor and its local evidence checks. The extractor proposes title, audience and date text. Python validates the evidence span, checks the audience against the roster, and resolves supported dates using school calendar rules and Europe/London. Event dates, action deadlines and Gmail receipt time have distinct meanings. Add deadline fields when their own evidence can be verified. Preserve ambiguity for review. Link confirmed corrections and cancellations to the original notice and retain both sources. A later receipt timestamp alone is insufficient evidence of a correction. [Notice extraction](../extraction.py) · [Calendar rules](../domain/calendar_date.py)

| Record | Contents and identity |
| --- | --- |
| `source_emails` and restricted MIME storage | Reuse the existing source key for the current mailbox and preserve Gmail message ID, thread ID, RFC Message-ID, sender, subject, and receipt instant. Store the original decoded MIME bytes and hash in a restricted row keyed to the email. Keep pasted sources distinguishable. |
| `source_snapshots` | Email source key, source kind, optional linked URL, capture time, text, content hash, and parser version. Keep the exact representation identified by each evidence span. |
| `search_passages` | Snapshot ID, offsets, verbatim body, title, optional heading, and chunking version. Enforce one row per snapshot, span and chunking version. Each served row belongs to a published processing version. |
| Search columns | A stored generated `tsvector` with weighted title and body, plus a GIN index. Add a nullable vector and model revision once embeddings are adopted. Use the same embedding model and revision for queries and passages. An embedding failure leaves keyword search available. |
| `reminders` and evidence | Use the existing reminder and delivery relationships. Retain exact supporting snapshot references and offsets for each structured claim. Keep review state and supersession distinct from extraction retry state. Preserve stable identities for reminders with delivery history. |
| Sync state and processing jobs | Mailbox cursor, last successful sync, job stage, version, attempt count, retry time, lease expiry, and a sanitized error code. |

Example passage from a synthetic email titled **Year 4 museum visit**:

> Year 4 will visit the museum on 21 May 2027. Please bring a packed lunch.

The text is indexed even if extraction is unavailable. Postgres generates the keyword representation. An optional local model creates a semantic vector from the title and passage. A successful structured extraction separately records the verified event date and audience. The lunch instruction remains available to answer a question through its quoted passage.

## Retrieval and chat behavior

- For questions such as “What is happening next week?”, use SQL against validated dates and appropriate audiences, including whole-school notices. Use London calendar boundaries and keep unknown audience or dates visible when they might affect completeness.
- For questions such as “Do I need to send food for the trip?”, retrieve passages by keyword and semantic similarity. Use `websearch_to_tsquery` with the same language configuration as the stored `tsvector`. For the semantic branch, embed the question locally. Merge the ranks using reciprocal rank fusion and deduplicate repeated source material. Apply authorization inside both retrieval branches before scoring. [PostgreSQL text search](https://www.postgresql.org/docs/current/textsearch-controls.html) · [Supabase hybrid search](https://supabase.com/docs/guides/ai/hybrid-search)
- Return a source reference, subject, receipt date, and quoted evidence for each factual claim. Validate cited IDs against the retrieved set and extract quotes from the stored snapshot. Show conflicting evidence, incomplete coverage, or no supported answer when appropriate. If generation is unavailable, return the authorized source results.

## Data access and operations

Keep Gmail OAuth read-only. Store credentials outside the repository. Use distinct database roles for sync, processing, chat, and administration, granting each access to the minimum required data. The chat role reads a restricted set of published sources and never receives raw MIME or Gmail credentials. Enforce parent authorization on both search and citation endpoints, and validate database grants and row policies where applicable. Keep private relations out of client-exposed schemas. [Supabase row-level security](https://supabase.com/docs/guides/database/postgres/row-level-security)

Treat email and newsletter text as untrusted input. Pass it as evidence to the model. The chat runtime has no Gmail, SMTP, web-fetch, or database-write tools. Restrict new fetches to the supported Sway workflow and keep source bodies, subjects, evidence, tokens, and model output out of operational logs.

Confirm that the Supabase project is an acceptable destination for the expanded archive, since raw MIME can contain attachments and child or family information. Set a retention and deletion policy for MIME, snapshots, derived indexes, reminders, and backups before backfilling real mail. Test deletion and restore. Keep the source archive available for rebuilding passages and embeddings within its retention period.

Track the last successful Gmail sync, age of the oldest pending job, retry counts, incomplete newsletter retrievals, and search latency. Expose freshness and known coverage gaps in chat. Measure disk and database growth before adopting additional storage services. Recurring cost is primarily hosting and database storage, backups and compute. Choose the host and service tier after measuring model latency and archive size on representative synthetic data.

## Review decisions and launch targets

| Decision or risk | Resolution |
| --- | --- |
| Database migration compatibility | The checked-in initial schema omits the legacy `reminders.gmail_message_id` column referenced by migration 002 and the current writer. Test a fresh database and a representative legacy schema. Align the upgrade path and writer before applying new archive migrations. [Initial migration](../../../supabase/migrations/001_reminder_storage.sql) · [Upgrade migration](../../../supabase/migrations/002_upgrade_source_keys.sql) · [Current writer](../persistence.py) |
| One host and a 15-minute sync | Proposed first-release baseline. Target searchable email body within 30 minutes on a healthy system. Measure end-to-end freshness on the pilot and recover from an interrupted worker and an expired cursor. |
| Retrieval quality | Benchmark keyword search against hybrid search on synthetic exact-match, paraphrase, Sway, mixed-year and no-answer questions. Require every displayed quote to resolve to an authorized snapshot. Keep exact date and audience cases correct before adding chat. |
| Production data boundary | Confirm the storage location, retention window, and parent access before live backfill. Keep local inference as the default for new RAG processing. |
| Existing delivery | Compare daily and weekly digests from synthetic runs before cutover. Confirm retries and backfills cannot trigger delivery. |

Read-only Gmail intake, durable archive and cited keyword search form the first useful release. Add semantic retrieval after measuring the keyword baseline, then add chat generation after validating citations and authorization.
