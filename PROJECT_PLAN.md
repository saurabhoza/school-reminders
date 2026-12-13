# Implementation plan

## Progress as of 22 November 2026

Milestone 1 is complete. All five offline tests passed, covering
sender verification and pagination, plain-text source preservation, HTML fallback,
invalid input, and an empty mailbox.

The live read-only check retrieved three messages from the confirmed sender.
All three contained HTML and readable text. For each message, the original MIME,
thread ID, and receipt timestamp matched a second Gmail read by message ID.

Milestone 2 now uses Groq for whole-email notice extraction. The earlier
passage-by-passage classifier was retired. Offline tests cover Gmail reading,
extraction with a simulated Groq endpoint, and the per-email classification display.
The three-message live check above verified Gmail. A separate live Groq test
on synthetic text retained two dated events and omitted an undated book appeal.

Development guidance: repository Python skills are installed under `.agents/skills/`
and routed from AGENTS.md. They cover SOLID, patterns, style, typing, and validation;
application responsibilities now separate CLI, OAuth, Gmail I/O, and MIME parsing.
Email integration lives in `email/`; domain value objects live in `domain/`.
Daily and weekly jobs use the shared Supabase connector and the SMTP transport.
The persistence module owns reminder reads and writes.
Linting and static type-checking enforcement remain future development tooling work.
The refactor preserves CLI/export contracts and current interactive authorization
behavior. The daily workflow refreshes a locally authorized token unattended.

## 1. Gmail reading — complete

- [x] Establish src package layout and command-line interface.
- [x] Implement read-only desktop OAuth and local token reuse.
- [x] Filter by sender, verify From address, paginate, and limit results.
- [x] Extract MIME text/HTML and retain original content and email identifiers.
- [x] Support optional private JSON export and offline tests.
- [x] Confirm the exact sender with the user (`info@parentmail.co.uk`).
- [x] Confirm the default local credential and token files are present.
- [x] Verify read-only Gmail access with the local OAuth configuration.
- [x] Verify a small live batch, including HTML, against the mailbox.

Acceptance: retrieve matching emails with source evidence without modifying mail.

## 2. Extract notices with Groq — implemented, live verification pending

- [x] Use the supplied 2026–27 Reception to Year 6 roster and whole-school category.
- [x] Read direct public Microsoft Sway newsletters during classification and retain cited text snapshots.
- [x] Expose verified extraction as a Python helper for pasted email bodies or standalone Sway URLs.
- [ ] Decide scope for attachments, media, forwarded content, and other linked documents.
- [x] Use LangChain's `ChatGroq` integration in `GroqNoticeModel` and strict structured output with
  `openai/gpt-oss-120b`. Extraction starts with the whole message and linked Sway text,
  then splits the source if Groq reports an input or output size limit.
- [x] Check the returned roster labels and exact supporting quotes locally.
- [x] Display each classified email's date and subject with the audience for each notice.
  Keep the original email and its Gmail references with the extracted notices.
- [x] Test the LangChain request, mixed notices, ambiguity, invalid quotes, and export failures offline.
- [x] Label source segments explicitly and retry an evidence failure once for the affected email.
- [x] Retain verified Sway events with missing audience citations and mark their recipients as unclear.
- [x] Accept weekday-prefixed ordinal dates and include optional participation days.
- [x] Run the synthetic live Groq test for dated events and audience assignments.
- [ ] Evaluate mixed-year newsletters for missed events and incorrect date or audience assignments.

## 3. Extract activities

- [ ] Define title, description, class/year, location, event dates, deadlines,
  parent actions, evidence quotes, and source references.
- [x] Extract scheduled events with a source-backed calendar day and month, skip
  undated requests, and limit audience evidence to short phrases.
- [ ] Resolve relative dates from email context; use Europe/London for school times.
- [ ] Distinguish receipt dates, event dates, and action deadlines.
- [x] Select Groq for notice extraction.

## 4. Database storage

- [x] Use the existing Supabase Postgres database and pgvector for the mail archive and passage vectors.
- [x] Use the reminders' `public` schema for both archive tables, with row-level
  security and no client API grants on the archive.
- [x] Add opt-in archiving of original MIME and readable email snapshots,
  keyed by Gmail message ID. Archive and stage derived passages before classification.
- [x] Add private passage storage, automatic full-text indexing,
  and a retryable MiniLM embedding job in the daily workflow.
- [x] Add a local command to embed questions with MiniLM and rank archived
  Supabase passages by cosine similarity.
- [ ] Apply and verify the archive migration on a disposable Postgres database
  and pilot the opt-in workflow in the configured environment.
- [ ] Persist Sway snapshots and link structured notice evidence to archived sources.
- [ ] Enforce audience and disclosure rules for authorized parent-facing search.
- [ ] Handle duplicate announcements, corrections, rescheduling, and cancellation.
- [ ] Agree retention and backups.

## 5. Reminders and operation

The daily digest workflow targets a private GitHub repository with a standard
Linux Actions runner. It is scheduled for 07:17 Europe/London on the default
branch and supports manual backfill by receipt date. Five minutes
per day is about 155 runner minutes in a 31-day month. Confirm available account
allowance and spending controls before enabling the workflow.
[GitHub Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions)

- [x] Implement unattended read-only Gmail OAuth, Actions secret inputs, private
  logging and SMTP digest delivery for the previous London calendar day.
- [ ] Configure repository secrets and verify the first hosted delivery.
- [x] Show scan progress and per-email counts without email subjects or Groq replies in hosted workflow logs.
- [ ] Persist checkpoints and sent-reminder IDs outside the temporary runner.
  Catch up after delayed or missed runs, and ensure retries do not send duplicates.
- [ ] Test a scheduled synthetic run and a repeated run before enabling live mail.

- [x] Send one plain-text email digest after a completed scan and requested export.
  Include the scan count, message subjects and dates, and classified findings or
  readable text previews. Send zero-count digests and mark absent findings as
  `No content found`.
  The SMTP sender and recipient are configured separately from read-only Gmail OAuth.
- [x] Build the Sunday evening weekly job to email active Supabase reminders for
  the upcoming London school week. Include year and class, verified details, and
  source email subject and receipt date where available. Send an empty digest
  when the week contains no scheduled reminders.
- [ ] Verify live delivery with the configured sender and recipient.
- [ ] Agree event reminder timing.
- [ ] Add incremental checkpoints and safe automated catch-up after missed runs.
- [ ] Prevent duplicate reminders; provide review for uncertain activities.
- [ ] Add explicitly invoked integration tests and deployment instructions.

## 6. Chat interaction API

- [x] Add versioned FastAPI endpoints for chat turns and citation lookup, with
  an OpenAPI contract for the future UI.
- [x] Define RAG domain values and chat REST DTOs in separate packages.
- [x] Exercise bearer authentication, follow-up context, citation authorization,
  and answer states offline using a local synthetic demo.
- [x] Connect the local preview to free-form hybrid search over scoped Supabase
  mail. Return exact passages and citations above the relevance threshold.
  Compare top results with vector-only search.
- [x] Add a local browser chat with clickable citations for synthetic samples
  or an explicitly configured school sender's archive.
- [x] Add token-free development access restricted to loopback and same-origin requests.
- [x] Use the local model to route event-list questions to cited reminder records, with a direct catalogue button.
- [x] Compose chat routing and retrieval with LangChain and export opt-in, metadata-only OpenTelemetry traces to local Phoenix.
- [x] Provide a local Phoenix Compose service with trace storage under `data/phoenix/`.
- [x] Include the email subject, received date and readable body in local preview citations.
- [ ] Connect parent sign-in and authorized calendar and passage retrieval before
  enabling parent-facing chat.
- [ ] Build the parent chat UI.

Archive work continues with migration verification and an ingestion pilot.
Attachment extraction, other linked-document handling, and event reminder timing
remain open decisions.
