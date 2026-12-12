# School email RAG execution plan

Implement the [architecture review](architecture-review.md) in order. The first release is a recoverable email archive with cited keyword search. Add semantic retrieval after establishing a quality baseline, then add authenticated chat. Until the live pilot, use synthetic email and newsletter fixtures and an isolated database.

## 1. Establish the baseline

- [ ] Read [AGENTS.md](../../../AGENTS.md) and apply the repository's Python engineering skills. Install the project in its virtual environment and run the existing offline suite. Record the results before changing behavior.
- [ ] Exercise the migration chain on an empty disposable Postgres database and on a representative legacy schema seeded with synthetic sources, reminders, and delivery records. Compare the writer with both schemas. In particular, trace the legacy `reminders.gmail_message_id` reference in migration 002 and the current writer.
- [ ] Capture baseline behavior for sender filtering, date windows, Gmail pagination, scan and export, the daily digest, and weekly reminder reads. Use fake Gmail, model and SMTP collaborators.
- [ ] Prepare synthetic cases for plain text, HTML-only MIME, undated instructions, linked Sway, mixed-year notices, missing dates, corrections, cancellations, repeated threads, malformed content, and a failed newsletter fetch.

**Exit check** The baseline and schema differences are reproducible. All fixtures contain synthetic data, and existing failures are recorded with their causes.

## 2. Make the schema safe to extend

- [ ] Repair the fresh and legacy migration paths using the failure reproduced in step 1. Preserve source keys, reminder IDs, and delivery relationships. Check migration history before changing a migration already applied to a database. Keep the Python writer compatible with the selected transition.
- [ ] Add restrictive storage for raw MIME, plus migrations for linked source snapshots, mailbox state, processing jobs, and passages. Keep the real Gmail message ID distinct from pasted or standalone Sway source keys. Add uniqueness for message identity, stage and processing version, and passage spans. Require each passage and evidence record to reference its source snapshot.
- [ ] Set up separate roles for sync, processing and future chat. Keep the archive tables in the reminders' `public` schema with row-level security and direct client API grants revoked. Give chat read access to eligible excerpts and verified fields through a constrained retrieval interface. Seed tests with two parent identities so that access failures can be tested even though the pilot has one household.
- [ ] Exercise the new migration path on both database shapes and rehearse a restore in an isolated environment. Verify that the old weekly reminder query still returns the same synthetic results.

**Exit check** Both database shapes migrate successfully. Existing delivery references survive. A chat role cannot retrieve raw MIME or write archive data.

## 3. Archive matching mail and add incremental sync

- [ ] Add a Python ingestion entry point that reuses the Gmail adapter and exact sender verification. Keep transport in `email/`, archive persistence behind the application boundary, and the CLI responsible for configuration and reporting. Use the same archive operation for scheduled sync, manual backfill, and the normal scan when archive storage is enabled.
- [ ] Persist the MIME bytes and Gmail metadata before calling newsletter or model processing. Commit the source and pending jobs in one transaction. For an email with a verified sender and a body-decoding failure, retain the original and record the failed processing stage.
- [ ] Implement bounded backfill by Gmail receipt time. Capture the history baseline before scanning, then replay changes from that baseline. For subsequent polls, page through Gmail history and persist progress only after the complete batch is accounted for. Record failed fetches durably and serialize sync for the mailbox.
- [ ] Recover from an expired Gmail cursor by reconciling the agreed intake window and replaying changes from a new baseline. Back off on transient API failures and report revoked OAuth as requiring reauthorization. Keep credentials and message details out of diagnostics.
- [ ] Test duplicate delivery of a Gmail history item, crash before and after the source commit, partial pagination, a message arriving during backfill, expired cursors, mismatched senders, and recovery of a failed fetch. Verify that sync and backfill never invoke SMTP. [Gmail sync guidance](https://developers.google.com/workspace/gmail/api/guides/sync)

**Exit check** Replaying the same batch produces one archive record and one job per stage and version. Model and Sway outages leave archiving available. An interrupted sync recovers every eligible synthetic message within the configured window.

## 4. Process snapshots, passages, and notices

- [ ] Add a worker that claims jobs with expiring leases. Commit output and completion together. Use bounded retries for transient errors and keep exhausted jobs visible for selective replay.
- [ ] Reuse MIME conversion and the supported Sway reader. Store versioned snapshots with source kind, text, hash, parser version, capture time, and URL where relevant. Record whether a quote points into decoded plain text, readable HTML-derived text, decoded HTML, subject, or a newsletter snapshot.
- [ ] Split readable snapshots into passages by section and paragraph. Record their spans and verify each against its archived snapshot. Apply the [chat scope and disclosure policy](architecture-review.md#chat-scope-and-disclosure-guardrails) before building the searchable view. Approve a safe display title and heading for each published passage. Check reminders and their evidence under the same policy.
- [ ] Record the audience, eligibility and policy version for each published excerpt. Keep private and uncertain spans outside keyword and vector inputs. Test a synthetic mixed notice where event logistics can be indexed and pupil details are withheld. Verify a policy change revokes an old citation and the associated vector from serving.
- [ ] Move notice extraction behind the archive and reuse existing quote and audience validation. Keep an unresolved date or audience visible for review. Reconcile extraction updates without changing delivered reminder IDs or resetting delivery status. Validate supported corrections and cancellations with explicit source evidence before updating active reminders. Keep action deadlines separate when supported.
- [ ] Test evidence with Unicode and HTML entities, distinct versions of a newsletter, duplicate worker claims, expired leases, and model outage. Verify that email passages publish while a linked Sway fetch or notice extraction is pending. Verify that a successful retry attaches the missing content.

**Exit check** Every displayed quote can be reproduced from its named snapshot. Eligible undated content is searchable and creates no scheduled event. Private metadata and text stay outside the published view. A failed worker run can be replayed without duplicate passages, reminders, or deliveries.

## 5. Release cited keyword search

- [ ] Add the stored generated `tsvector` column and GIN index. Weight the title and heading above body text, use the same language configuration at query time, and rank matching rows with `ts_rank_cd`. Use parameterized SQL and enforce source authorization in the retrieval query. [PostgreSQL text search](https://www.postgresql.org/docs/current/textsearch-controls.html)
- [ ] Add a shared request gate before parent-facing retrieval. Allow school-calendar, deadline, logistics and notice intents for the configured class or year and applicable whole-school material. Deny unrelated, sensitive and bulk requests before querying the archive. Ask for clarification when the scope cannot be established.
- [ ] Add a local search entry point that returns passages with subject, receipt date, source kind and verified quotes. Keep calendar queries on validated reminder dates and audiences. Handle whole-school notices and preserve uncertainty about unresolved items.
- [ ] Create a labeled set of at least 30 synthetic queries spanning exact terms, paraphrases, Year 4 and whole-school scope, dates, Sway, conflicts, and missing answers. Record expected passage IDs or date results. Capture recall at five results, exact date and audience correctness, and latency on the intended host.
- [ ] Show the latest successful sync and missing-source status when available. Verify constrained calendar and keyword queries cannot return withheld fields or another household's records. Check that source lookups return only eligible excerpts even when the caller supplies a known source ID.

**Exit check** The search entry point answers evidence lookups and date-window queries from the synthetic archive. All displayed citations are authorized and reproducible. Save retrieval scores as the baseline for step 7.

## 6. Pilot the archive and keyword search

- [ ] Confirm the archive destination, receipt window, retention and deletion rules, parent access, and backup policy before processing real content. Keep new RAG inference local unless the user explicitly approves another scope. Make sure scheduled workflows use sanitized diagnostics and remove detailed email and model-response logging before introducing the new archive.
- [ ] Perform an explicitly invoked live Gmail check using local read-only credentials. Separately record sender filtering, Gmail IDs, original MIME preservation, and incremental catch-up. Use counts and status only in the report.
- [ ] Backfill the agreed range. Compare archived message IDs and counts with the read-only Gmail scan and reconcile discrepancies. Compare new reminder output with the current daily and weekly output without sending extra digests.
- [ ] Enable the proposed 15-minute archive schedule after the pilot is stable. Check that healthy messages become searchable within the proposed 30-minute target, and confirm added mail is captured after a restart. Monitor sync freshness, oldest pending job, failed jobs, incomplete newsletters, and query latency.

**Exit check** The agreed backfill is reconciled, recurring ingestion has recovered successfully from interruption, and the parent can find cited sources using the search entry point.

## 7. Add local embeddings and compare retrieval

- [ ] Enable pgvector in the isolated environment. Benchmark a small local embedding model and pin its revision and dimension. If choosing `all-MiniLM-L6-v2`, use 384 dimensions and keep the combined title and passage input within the model's token budget. [Embedding model card](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2)
- [ ] Add a versioned embedding job that batches published passages and skips unchanged inputs for the same revision. Record failures for replay. Generate query vectors with the same model revision. During a model change, build vectors separately and switch only after the replacement index is ready.
- [ ] Retrieve eligible candidates with both full-text ranking and exact cosine similarity. Apply the same audience and disclosure restrictions in both branches before ranking, including fallback to keyword search when an embedding is unavailable. Combine ranks with reciprocal rank fusion. [Supabase hybrid search](https://supabase.com/docs/guides/ai/hybrid-search)
- [ ] Compare both approaches on the same evaluation set. Check that hybrid search improves retrieval on paraphrases, preserves exact-match and authorization behavior, and stays within the measured latency budget. Defer approximate vector indexing until exact search becomes a measured bottleneck.

**Exit check** Keep hybrid retrieval enabled only if the comparison shows a benefit at acceptable latency. Cited keyword search remains a usable release if the comparison favors it.

## 8. Add private parent chat

- [x] Add versioned FastAPI query and citation endpoints with a runnable synthetic demo and an OpenAPI contract for the UI. Pass identity and audience from a trusted credential verifier to both endpoints.
- [x] Connect the local preview to the approved synthetic Supabase sample. Gate the supported school questions before search and verify citation access using the current approval.
- [ ] Connect parent sign-in and the authorized evidence backend. Give the chat database role access to the minimal published retrieval data and verify the same authorization on direct citation requests.
- [ ] Reuse the search request gate before any chat retrieval or generation. Recheck follow-up questions against the active policy and authenticated identity. For a mixed request, handle only the independently supported part.
- [ ] Route calendar-window questions to eligible structured reminders and explanatory questions to passage retrieval. Send only the relevant approved excerpts to the local model. For the pilot, render verified fields using templates and let the model select supporting excerpts by ID. Validate relevance and IDs before display. Apply the same disclosure checks to quotes, titles, links, adjacent passages and failure responses.
- [ ] Test unrelated questions, legitimate school paraphrases, mixed requests, prompt instructions in emails and follow-ups, cross-account lookups, guessed citation IDs, and attempts to retrieve full messages or reconstruct them through repeated requests. Verify blocked queries make no retrieval or answer-model call. Keep persistent transcripts and shared caches off for the pilot.
- [ ] Deploy the API and worker on the private host. Test startup, job recovery, resource use, and chat latency under simultaneous backfill and queries. Keep credentials in the deployment secret store or protected local configuration.

**Exit check** All approved synthetic school scenarios return the expected evidence or coverage status. Denied requests make no retrieval or answer-model call. No restricted data appears in responses, citations, fallbacks or logs on the test set. Every displayed date and audience agrees with verified records.

## 9. Cut over chat and verify operations

- [ ] Enable chat access for the parent after step 8 passes. Verify the agreed questions against the live archive and record latency, source coverage, and citation results without retaining chat text in operational logs.
- [ ] Check that operational metrics record scope and disclosure outcomes by reason code without exposing the input, excerpts or blocked records. Re-run the guardrail suite on changes to policy, indexing, retrieval, or the model. Exercise the ability to disable generation and keep policy-filtered search available.
- [ ] If the daily scan now uses the archive service, verify one scheduled run against the existing digest contract. Confirm that ingestion, backfill, and worker retries remain independent of sending.
- [ ] Rehearse rollback by disabling the new schedule or chat and returning to the previous digest entry point. Preserve the archive, cursor and processing records for diagnosis and replay. Test restoring the archive and rebuilding passages within the approved retention policy. Update [README.md](../../../README.md) and [PROJECT_PLAN.md](../../../PROJECT_PLAN.md) as behavior ships.

**Exit check** The parent can answer the agreed pilot questions with evidence. Digest delivery has been verified without duplicates, and the archive can be restored and re-indexed.

## Verification commands

Run these from the repository root with the project environment active. On Windows, use `.venv\Scripts\python.exe` if needed.

```powershell
python -m pip install -e .
python -m unittest discover -s tests/unit -v
git diff --check
```

Record disposable database migration checks and retrieval evaluation separately from the offline unit suite. Keep live Gmail checks in `../../../tests/integration` and invoke them explicitly with authorized local credentials. Store synthetic fixtures in the repository and keep private credentials, email content, and database files outside Git.
