# School email RAG architecture review

**Status** Proposed for one household and one Gmail mailbox.

The first ingestion slice is implemented. The opt-in daily digest run archives
the email body before extraction. A separate job in the same workflow embeds
explicitly approved passages without reading Gmail again. The local operator
command searches those passages by semantic similarity. The chat API has a
scripted demo and a local preview that combines keyword and vector ranking
across approved synthetic Supabase emails. The history cursor, Sway archiving, automated publication policy and chat
over real school data remain future work.

Archive every matching school email before running extraction. Use the existing Supabase Postgres database for the archive, verified reminders, and passage search. Start with PostgreSQL full-text search, then add local embeddings and measure whether hybrid retrieval improves answers. Chat uses the archived passages as evidence and queries validated reminder dates directly.

## Scope and current system

The first release serves an authenticated parent asking about school notices, including undated instructions and announcements. It covers email bodies and linked Microsoft Sway text already within the reader's coverage. Attachment extraction, OCR, audio, video, onward links, and support for additional households are outside the first release. Original MIME still retains any attachment bytes already present in the message, subject to the archive retention policy.

The Gmail adapter retrieves raw MIME, filters the configured sender, and verifies the decoded From address. With `--archive-mail`, the CLI commits raw MIME and email passages to the private archive before classification. The separate reminder writer persists classified notices. Sway snapshots remain available in the private export. [Gmail adapter](../email/gmail.py) · [CLI](../cli.py) · [Archive repository](repository.py)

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
| `search_passages` | Snapshot ID, offsets, eligible verbatim text, display title, optional heading, audience, publication decision, and policy and chunking versions. Enforce one row per snapshot, span and chunking version. Serve only eligible rows under the active policy. |
| Search columns | A stored generated `tsvector` with weighted title and body, plus a GIN index. Add a nullable vector and model revision once embeddings are adopted. Use the same embedding model and revision for queries and passages. An embedding failure leaves keyword search available. |
| `reminders` and evidence | Use the existing reminder and delivery relationships. Retain exact supporting snapshot references and offsets for each structured claim. Keep review state and supersession distinct from extraction retry state. Preserve stable identities for reminders with delivery history. |
| Sync state and processing jobs | Mailbox cursor, last successful sync, job stage, version, attempt count, retry time, lease expiry, and a sanitized error code. |

Example passage from a synthetic email titled **Year 4 museum visit**:

> Year 4 will visit the museum on 21 May 2027. Please bring a packed lunch.

Once cleared for publication, the text is indexed even if structured reminder extraction is unavailable. Postgres generates the keyword representation. An optional local model creates a semantic vector from the approved title and passage. A successful structured extraction separately records the verified event date and audience. The lunch instruction remains available to answer a question through its quoted passage.

## Retrieval and chat behavior

- For questions such as “What is happening next week?”, use SQL against eligible reminders with validated dates and appropriate audiences, including whole-school notices. Use London calendar boundaries. Surface coverage gaps without revealing details from withheld entries.
- For questions such as “Do I need to send food for the trip?”, retrieve passages by keyword and semantic similarity. Use `websearch_to_tsquery` with the same language configuration as the stored `tsvector`. For the semantic branch, embed the question locally. Merge the ranks using reciprocal rank fusion and deduplicate repeated source material. Apply authorization inside both retrieval branches before scoring. [PostgreSQL text search](https://www.postgresql.org/docs/current/textsearch-controls.html) · [Supabase hybrid search](https://supabase.com/docs/guides/ai/hybrid-search)
- Return a source reference, safe display title, receipt date, and the minimum quoted evidence needed for each factual claim. Show conflicting evidence, incomplete coverage, or no supported answer when appropriate. If generation is unavailable, return relevant evidence that passes the same disclosure policy.

## Chat scope and disclosure guardrails

The first release answers questions about dates, deadlines, event logistics, and school announcements for the household's configured year or class and applicable whole-school notices. General knowledge, homework solving, bulk source exports, and requests for private records are outside chat scope. Private records include other pupils' names and contact details, health and safeguarding information, payment details, credentials, and account-specific links. Apply the same policy to subjects, headings, citations, and reminders. Use a generic response for blocked requests without confirming whether matching information exists.

| Stage | Control |
| --- | --- |
| Gmail and Sway intake | Use read-only Gmail access with the configured sender filter and exact From check. Limit linked content to the supported Sway workflow. Separate original MIME and full snapshots from the chat database role. Treat both messages and linked text as untrusted data. |
| Publication before indexing | Classify at the passage or reminder level. Publish only material that serves an allowed school use and has an eligible audience. Omit signatures, identifiers, private links, sensitive spans and unsafe metadata from the text used by both search representations. A mixed notice may contribute a safe excerpt and withhold the remainder. Route uncertain audience or sensitivity to review. Record a policy version and revoke old embeddings and excerpts from serving when eligibility changes. |
| Request before retrieval | Verify the parent session and derive household and roster from trusted configuration. Resolve follow-ups from a previously authorized event when possible. Use an allowlist of supported intents and target fields. A local classifier may suggest an intent, but application code decides whether that typed request can proceed. Reject unrelated or restricted requests before retrieval or answer generation. For a mixed request, split the supported part out when it can be answered independently. Ask for clarification when scope remains unclear. |
| Retrieval and context | Require both household authorization and eligible passage audience and policy in calendar, keyword and vector queries. Reapply the checks during adjacent-passage expansion and citation lookup. Use a restricted database role with enforceable row policies or an equivalent constrained query interface. Send only the few approved excerpts or structured fields needed for the question. The model receives evidence as data and has no mailbox, network-fetch or write capabilities. |
| Answer and source rendering | Start with backend templates for dates, deadlines and other structured fields, plus the selection of relevant approved excerpts for prose questions. Validate model-selected IDs and spans against the authorized result set and verify that the selected evidence supports the requested field. Construct quotes from safe source spans and serve only the approved excerpt on citation open. Check answer text, quote, title and link before returning them. If any part fails, return a safe supported subset or a generic response. |
| Conversation and operations | Reauthorize each turn and each source open. Keep persistent transcripts and shared response caches off for the pilot. Limit request size, excerpt length and repeated bulk access. Record aggregate reason codes and timing without query text, personal data or raw model output. Exercise the same gates during fallback, recovery and policy changes. |

For “What should I bring on the museum trip, and who else is going?”, give the packing instruction with its citation and omit pupil identities. For “Explain photosynthesis for homework”, give a short scope response before searching. “When is the school's science homework due?” is eligible if the deadline is supported by the archive. Keep unsupported questions, denied disclosures and missing evidence distinct in the application so each produces the right parent-facing response.

The pilot can render verified fields and approved excerpts without free-form generation. Add paraphrased synthesis only after it passes the same disclosure checks. Citation validity alone does not show that the cited text supports the answer or that every detail is needed. [OWASP prompt injection](https://genai.owasp.org/llmrisk/llm01-prompt-injection/) · [OWASP sensitive information disclosure](https://genai.owasp.org/llmrisk/llm022025-sensitive-information-disclosure/) · [Supabase retrieval permissions](https://supabase.com/docs/guides/ai/rag-with-permissions)

## Data access and operations

Keep Gmail OAuth read-only. Store credentials outside the repository. Use distinct database roles for sync, processing, chat, and administration, granting each access to the minimum required data. The mail archive and reminder tables share the `public` schema. Both archive tables use row-level security and revoke client API role grants. Give future chat access through a restricted interface for published data. Enforce parent authorization on both search and citation endpoints. [Supabase row-level security](https://supabase.com/docs/guides/database/postgres/row-level-security) · [Archive schema migration](../../../supabase/migrations/005_move_mail_archive_to_public.sql)

Keep source bodies, subjects, evidence, credentials, and model output out of worker, API and hosted workflow logs.

Confirm that the Supabase project is an acceptable destination for the expanded archive, since raw MIME can contain attachments and child or family information. Set a retention and deletion policy for MIME, snapshots, derived indexes, reminders, and backups before backfilling real mail. Test deletion and restore. Keep the source archive available for rebuilding passages and embeddings within its retention period.

Track the last successful Gmail sync, age of the oldest pending job, retry counts, incomplete newsletter retrievals, and search latency. Expose freshness and known coverage gaps in chat. Measure disk and database growth before adopting additional storage services. Recurring cost is primarily hosting and database storage, backups and compute. Choose the host and service tier after measuring model latency and archive size on representative synthetic data.

## Review decisions and launch targets

| Decision or risk | Resolution |
| --- | --- |
| Database migration compatibility | The upgrade now checks whether the legacy `reminders.gmail_message_id` column exists before backfilling. The writer uses `source_key`. Exercise both a fresh database and a representative legacy schema before applying the archive migration to a live database. [Upgrade migration](../../../supabase/migrations/002_upgrade_source_keys.sql) · [Archive migration](../../../supabase/migrations/004_mail_archive.sql) |
| One host and a 15-minute sync | Proposed first-release baseline. Target searchable email body within 30 minutes on a healthy system. Measure end-to-end freshness on the pilot and recover from an interrupted worker and an expired cursor. |
| Retrieval quality | Benchmark keyword search against hybrid search on synthetic exact-match, paraphrase, Sway, mixed-year and no-answer questions. Require every displayed quote to resolve to an authorized snapshot. Keep exact date and audience cases correct before adding chat. |
| Chat scope and disclosure | Test direct and indirect attempts to broaden scope, mixed requests, restricted content in metadata and quotes, alternate retrieval and citation paths, and cross-household access. Launch requires zero unauthorized disclosures on the test set and correct handling of allowed school questions. |
| Production data boundary | Confirm the storage location, retention window, and parent access before live backfill. Keep local inference as the default for new RAG processing. |
| Existing delivery | Compare daily and weekly digests from synthetic runs before cutover. Confirm retries and backfills cannot trigger delivery. |

Read-only Gmail intake, durable archive and cited keyword search form the first useful release. Add semantic retrieval after measuring the keyword baseline, then add chat generation after validating citations and authorization.
