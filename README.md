# School Reminders

Read school emails from a configured Gmail sender and extract notices with Groq.
Activity dates, storage, and delivery are tracked in [PROJECT_PLAN.md](PROJECT_PLAN.md).

## Requirements

- Python 3.10 or newer

## Setup

Create a virtual environment from the project folder:

```sh
python -m venv .venv
```

Activate it on Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

Or on macOS/Linux:

```sh
source .venv/bin/activate
```

Install the package and its Google API dependencies:

```sh
python -m pip install -e .
```

## Gmail authorization

Follow the [Google Python quickstart](https://developers.google.com/workspace/gmail/api/quickstart/python):
enable the Gmail API in a Google Cloud project, configure OAuth consent (add your
account as a test user if using testing mode), and create a **Desktop app** OAuth
client. Download its JSON to `.secrets/credentials.json`.

The first run opens browser sign-in and saves a reusable token to `.secrets/token.json`.
The `gmail.readonly` scope cannot change or send mail. It permits mailbox reading;
the sender restriction is enforced by this application, not Google's permission.
Testing-mode OAuth apps may require periodic reauthorization.

## Run

```sh
python -m school_reminders --sender school@example.com --limit 20 --output data/emails.json
```

## Project structure

```text
school-reminders/
├── src/school_reminders/  # CLI, OAuth, and Gmail reader
├── tests/unit/           # Offline tests
├── AGENTS.md             # Coding instructions
├── PROJECT_PLAN.md       # Implementation milestones
├── pyproject.toml   # Project metadata
├── README.md        # Setup and usage
└── .gitignore       # Files excluded from Git
```

Application responsibilities are organized as follows:

```text
src/school_reminders/
├── cli.py
├── domain/
│   ├── __init__.py
│   └── email_message.py  # Email value object
├── email/
│   ├── __init__.py
│   ├── auth.py           # OAuth and token persistence
│   ├── gmail.py          # Gmail requests and sender filtering
│   └── mime.py           # Pure MIME parsing
└── gmail.py              # Compatibility imports for original callers
```

The CLI handles arguments, JSON export, and presentation. Domain classes do not
depend on Gmail transport, OAuth, or the CLI.

Replace the example sender with the school's exact address. The installed
`school-reminders` command accepts the same options. Credential paths are relative
to the working directory; override using `--credentials PATH` and `--token PATH`.

The reader follows result pages and verifies the From address. Archived and read
mail are included; spam and trash are excluded. It prints dates, subjects, and IDs.
Optional JSON exports preserve Gmail IDs, the original Date header, receipt timestamp,
plain text, HTML, and original MIME content as base64url. Attachments are retained
in raw MIME but not analyzed. HTML-derived text is separate from original content.
Repeated runs reread emails; deduplication will be added with storage.

Keep credentials and emails private. `.secrets/` and `data/` are ignored by Git;
custom output paths need their own ignore rules.

## Classify notices by audience

Classification returns scheduled appointments and school events with an explicit
calendar day and month in the email or newsletter. The export includes the original
date wording in `event_date` and an exact source reference in `date_evidence`.
Undated appeals, standalone deadlines, and relative-only dates such as “next Friday”
are outside this filter. Repeated instructions for one appointment belong in one entry.
Audience evidence is limited to two short phrases naming the intended recipients.
If Groq supplies extra citations, the reader verifies them and keeps the first
two distinct source spans in each evidence list.
Dated theme days and optional dress-up days are included. A date such as
“Monday 16th November” retains its weekday and ordinal when quoted from the source.
For Sway newsletters, the reader also checks for dated, named day headings
immediately followed by an explicit invitation to all pupils or families at school.

```powershell
python -m school_reminders --sender info@parentmail.co.uk --limit 3 --classify --output data/notices.json
```

Save your Groq key in `.secrets/.env` in the project folder:

```dotenv
GROQ_API_KEY=your_key_here
```

Replace the placeholder with the key from your Groq Free organization. Run commands
from the project folder. Git ignores this file. A key supplied in the environment
takes precedence. The command above sends each subject, body and linked Sway newsletter text together to
`openai/gpt-oss-120b` using LangChain's `ChatGroq` integration in `GroqNoticeModel`. Groq applies the
quota and billing plan of the key's organization. The app supplies the 2026–27
roster shown below. Ordinary Gmail reads without `--classify` use Gmail only.
As each email is classified, the terminal shows its original date and subject,
then each notice title and its assigned audience. Uncertain audiences are marked
for review, and an email with no notices is labelled accordingly.

| Year group | Classes |
| --- | --- |
| Reception (EYFS / Foundation) | Ash, Beech |
| Year 1 | Chestnut, Damson |
| Year 2 | Elm, Fig |
| Year 3 | Holly, Juniper |
| Year 4 | Maple, Oak |
| Year 5 | Pine, Rowan |
| Year 6 | Silver Birch, Willow |

The request contains the subject and HTML text nodes, or the plain-text body
when HTML is absent. Gmail IDs, raw MIME, attachments and HTML attributes stay
local. The notice list links back to its exported email. Each notice includes
a title, audience, exact evidence quotes and source offsets. The application
checks quotes against the decoded source and checks labels against the roster.
Unclear audiences carry a review flag. These checks establish that quotes exist;
the model still interprets what they mean. If a quote fails verification or an
assigned audience lacks evidence, the app asks Groq once to correct that email.
A failed request or unresolved validation error
leaves the previous report intact.

If Groq rejects the request size or reaches its output token limit, the reader
processes smaller portions and combines the verified notices in source order.
An explicit context-length error also triggers splitting. If Groq rejects its
own generated JSON, the app retries once. Other HTTP 400 failures report the
provider error code and request ID when supplied.
For long newsletters, Groq selects numbered source passages and the reader copies
the selected text directly. Short newsletters also use this fallback if a quote
still fails verification after correction.
When passage selection returns an event without an audience citation, the app
clears the proposed recipients and flags the audience for review. The event
still requires verified activity and date evidence.
Evidence offsets still refer to the original email or newsletter snapshot.

During classification, the reader follows direct public Microsoft Sway links in the
email and reads each newsletter once, even if the thumbnail, title and button all
link to it. It includes the newsletter title, text cards and available image
descriptions. The private export stores each newsletter's URL and retrieved text
under `newsletters`. A citation with source `newsletter_1` uses offsets into
`newsletters.newsletter_1.text`. An unreadable Sway fails the scan so an incomplete
newsletter cannot be reported as having no notices. Image-only text, video/audio,
attachments and the contents of onward links are outside the current reader's coverage.

### Parse email content or a Sway URL from Python

In PyCharm, open the project-root `run_notices.py`, edit `EMAIL_CONTENT` and
optionally `EMAIL_SUBJECT`, then run the file. Set `EMAIL_IS_HTML = True` for an
HTML body. To process a newsletter directly, fill in `SWAY_URL`. Clear it to
switch back to the email. The Run window displays the notices. Keep real school
content and private newsletter links out of commits.

To save these parsed notices to Supabase, set `SUPABASE_DB_URL` in the process
environment or `.secrets/.env`. The shared database connector also supports an
existing `.secrets/supabase_config.py`, which takes precedence over `.secrets/.env`.
Run the schema migration in the Supabase SQL Editor first. The script saves only
when it finds validated notices. Pasted email and Sway sources are recorded with
their own source type and a stable content key, separate from Gmail message IDs.

With `GROQ_API_KEY` configured, call `parse_notices` directly from Python.
The helper runs independently of Gmail, the JSON export and email delivery.

```python
from school_reminders.extraction import parse_notices

report = parse_notices("Oak class will visit the museum on 12 May.", subject="Class trip")
for notice in report["notices"]:
    print(notice["title"], notice["audience"], notice["evidence"])

# With a public newsletter URL copied from an email
newsletter_report = parse_notices(sway_url)
```

Pass `html=True` for an HTML body. Both input forms return a dictionary with
`notices` and `newsletters`. The latter holds any linked source snapshots.
An empty notice list means the model found no notices. Input, retrieval and
model validation errors raise `ValueError`.

To test the model with a synthetic mixed-audience email after setting your key:

```sh
python -m unittest discover -s tests/integration -p test_groq_live.py -v
```

Run offline tests after installation:

```sh
python -m unittest discover -s tests/unit -v
```

## Email the completed scan

Append the following settings to the existing private `.secrets/.env`:

```dotenv
EMAIL_FROM=your-sending-account@gmail.com
EMAIL_TO=your-recipient@example.com
SMTP_PASSWORD=your-app-password
```

For Gmail, enable 2-Step Verification on the sending account and generate an
[app password](https://support.google.com/accounts/answer/185833) if your account
supports it. Enter it without the display spaces. The defaults are
`SMTP_HOST=smtp.gmail.com` and `SMTP_PORT=465`. Another provider can be used
with its implicit-TLS host and port, using the sender address as the login.
Environment variables take precedence over the file. Gmail scanning continues
to use its separate read-only OAuth credentials.

Set `EMAIL_ENABLED=true` for the daily scan, then run the usual scan command.
After the scan and any requested export finish, the
app sends one plain-text digest with the number of school emails scanned and
each email's date and subject. With `--classify`, each email lists its verified
notices with event dates, audience labels and evidence quotes. Scans without
`--classify` include a readable email text preview of up to 240 characters.
An email with no findings is marked `No content found`. A scan with zero
matching emails still sends a digest with the zero count and `No content found`.
A failed scan or export skips delivery. An SMTP failure returns an error and
preserves the export. Rerunning a successful scan sends a fresh digest.
Set `EMAIL_ENABLED=false` to disable sending.

## Daily digest on GitHub Actions

The **Daily school digest** workflow runs at **07:17 Europe/London** and emails
one digest for the previous London calendar day, including days with zero
matching messages. It includes each message's date and subject, followed by the
Groq findings and verified evidence. Gmail receipt time determines which day a
message belongs to.

1. Complete Gmail authorization locally using the steps above. In the private
   GitHub repository, open **Settings → Secrets and variables → Actions**.
2. Under **Secrets**, create `GMAIL_TOKEN_JSON` with the complete contents of
   the authorized `.secrets/token.json` (including its refresh token). Add
   `SMTP_PASSWORD` for the sending account configured in the shared workflow
   setup. If Google revokes the grant, authorize locally again and replace the
   token secret.
3. Under **Variables**, set `SCHOOL_SENDER` to the school's exact From address.
   You can also set it as a repository secret under **Secrets**. If both are
   present, the repository variable takes precedence. Use the repository
   settings because the workflow job has no GitHub environment assigned.
   Both digest workflows use the Gmail sender and recipient in
   `.github/scripts/configure-digest-settings.sh` and the shared SMTP default
   `smtp.gmail.com:465`. They pass `SUPABASE_DB_URL` directly to the shared
   database connector and check required settings before starting each job.
   The daily workflow uses `--classify` and requires a `GROQ_API_KEY` secret
   when there is matching mail. This enables sending the subject,
   body and linked Sway newsletter text to Groq on each run.
4. Enable Actions and merge the workflow and application changes into the
   default branch. For a first delivery, open **Actions → Daily school digest →
   Run workflow**. Leave the date blank for yesterday or enter a missed day
   as `YYYY-MM-DD`. Each successful invocation sends a digest, so check your
   inbox before repeating a date. Missed days require manual backfill.

The runner discards the temporary OAuth token and any classified export.
Watch the scan step in Actions for `[scan]` progress lines. They show Gmail
setup and matching counts, per-email newsletter retrieval, notice extraction,
storage, export and digest delivery as those stages run. Hosted scan logs omit
email subjects, bodies, evidence quotes and model replies. The CLI writes
progress to stderr locally and to stdout with `--safe-diagnostics`, so the
workflow can suppress provider stderr. GitHub may delay scheduled runs under load.
[GitHub schedule documentation](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)

## Archive and index school mail

The daily scan can archive each matching email in the same run that extracts
events. It saves raw Gmail MIME, identifying metadata and a readable body
snapshot before opening the event classifier. The archive tables share the
`public` schema with reminders and remain restricted to server-side database access.
The snapshot and its passages commit together. Replaying a Gmail message ID
leaves its archived snapshot and passages intact. Long bodies split at paragraph,
line, sentence or word boundaries under a 240-character cap. Each passage keeps
its exact offsets in the readable snapshot. Linked Sway content remains in the
existing classification and export flow.

1. Apply pending migrations through
   [migration 006](supabase/migrations/006_remove_mail_approval_gate.sql)
   in order. [Migration 005](supabase/migrations/005_move_mail_archive_to_public.sql)
   moves the archive tables to `public`. Migration 006 enables indexing on all
   archived passages. The pgvector extension stays in `extensions`.
2. Confirm the archive destination and retention policy before storing real
   mail. Set the GitHub repository variable `RAG_INGESTION_ENABLED=true` to
   enable the archive in the daily workflow. The same Gmail read feeds the
   archive and the digest.
3. Postgres generates full-text entries as passages are saved. Each new passage
   is automatically eligible for the private embedding job.
4. Set `RAG_EMBEDDINGS_ENABLED=true` to run the separate embedding job under the
   same daily schedule. It downloads pinned public MiniLM weights and runs
   inference on the runner CPU. The job works through up to 256 pending
   passages per run, with no Gmail or SMTP credentials. A failed run leaves
   the passages pending for retry.

To archive a missed date from PowerShell using the configured Supabase and
read-only Gmail credentials, disable digest delivery for that invocation:

```powershell
$env:EMAIL_ENABLED = "false"
python -m school_reminders --sender school@example.com --received-day 2026-12-01 --archive-mail --safe-diagnostics
```

To embed pending passages on a local machine, install the optional dependencies
and run the worker:

```powershell
python -m pip install -e ".[embeddings]"
python -m school_reminders.rag.embeddings
```

### Search archived passages locally

With the embedding dependencies installed and `SUPABASE_DB_URL` configured,
run the operator search from the project folder:

```powershell
python -m school_reminders.rag.search "Do I need to send food for the museum trip?" --limit 3
```

MiniLM embeds the question on your machine using the same pinned model as the
indexing job. Postgres compares that vector with passages that use the
same model revision. Results show the original passage text, cosine similarity,
Gmail ID, and character range in the readable snapshot. Use `--gmail-message-id`
to search just one archived message. This command runs without Groq or Gmail.
It returns ranked excerpts for local inspection. The local chat preview uses a
separate bearer token and a configured source scope.

The [architecture review](src/school_reminders/rag/architecture-review.md) and
[execution plan](src/school_reminders/rag/execution-plan.md) cover incremental
sync, disclosure rules and the private chat rollout.

## Develop a UI for school chat

RAG domain values live in [the domain package](src/school_reminders/domain).
The [chat DTO module](src/school_reminders/dto/chat.py) defines the REST request
and response fields, and the [calendar intent DTO](src/school_reminders/dto/calendar_intent.py)
validates the local model's filter payload.

The versioned FastAPI service provides two JSON endpoints for the chat UI. The
local demo uses scripted questions and a synthetic Year 4 notice. It runs without
Gmail, Supabase or a model. Parent-facing deployment requires the identity and
retrieval policies described in the execution plan. The private local preview
can search an explicitly configured school sender's archive.

Run these commands in PowerShell to start the demo.

```powershell
python -m pip install -e ".[chat]"
$env:SCHOOL_CHAT_DEMO_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
python -m uvicorn school_reminders.rag.chat_demo:create_demo_app --factory --host 127.0.0.1 --no-access-log
```

The local [OpenAPI schema](http://127.0.0.1:8000/openapi.json) describes request
and response types. Send `Authorization: Bearer <demo token>` on each request.
For a browser UI under development, proxy `/api` through the UI's dev server.

| Endpoint | Request and response |
| --- | --- |
| `POST /api/v1/chat/query` | Send `{"message":"When is the museum trip?"}` as JSON. The response contains `status`, `answer` and `citations`. Calendar queries also return `event_list` with a source for each event. The optional `context_citation_id` field supplies a citation from the previous passage answer. |
| `GET /api/v1/chat/events` | The local calendar endpoint lists the authorized catalogue across all dates. The **All events** button calls this endpoint directly. |
| `GET /api/v1/chat/citations/{citation_id}` | Returns the authorized citation with its `id`, `title`, exact `quote`, `source_kind`, optional `received_date`, and archived `email` details when available. The same citation appears in the query response. |

In the scripted demo, use “What should I bring?” with the trip's `context_citation_id` to exercise a
follow-up. The same question without context returns `clarification_required`.
“When is sports day?” returns `no_evidence` and “Explain photosynthesis” returns
`out_of_scope`. All four chat outcomes, including `answered`, use HTTP 200.
Errors use a `detail` string with HTTP 401 for authentication, 404 for an
unavailable citation, 422 for an invalid request or 503 for a backend outage.
The API accepts one message per turn and stores no chat history.
Email citations include the subject, Gmail receipt date in Europe/London,
and the readable email body. Opening a citation in the Supabase preview
rechecks that its passage still exists within the configured sources.

Install the `chat` extra before running the offline API tests with
`python -m unittest discover -s tests/unit -p test_chat_api.py -v`.

### Test chat against the Supabase sample

The Supabase-backed local preview accepts free-form questions and topic searches.
It combines PostgreSQL full-text ranking over email subjects and passages with
local MiniLM vector ranking. It returns a verbatim cited excerpt when a result
passes the relevance check. Questions without a strong match return
`no_evidence`. Explicit requests for restricted details and obvious writing
requests stop before search. The preview runs without Groq.

With `SUPABASE_DB_URL` configured, start the preview in PowerShell:

```powershell
python -m pip install -e ".[chat,embeddings]"
$env:SCHOOL_CHAT_ARCHIVE_SENDER = ""
$env:SCHOOL_CHAT_SAMPLE_GMAIL_ID = "synthetic-rag-local-0a282609b234"
$env:SCHOOL_CHAT_LOCAL_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
Write-Host $env:SCHOOL_CHAT_LOCAL_TOKEN
python -m uvicorn school_reminders.rag.chat_local:create_local_app --factory --host 127.0.0.1 --no-access-log
```

Open [the chat page](http://127.0.0.1:8000/chat/) and enter the value of
`SCHOOL_CHAT_LOCAL_TOKEN` from the server terminal. Try “trip” or “Tell me about
the trip” and open the email subject beneath the answer to see
the source email.
The browser keeps the token and chat turns in memory until you disconnect or
reload the page. To run the read-only integration check from a terminal with
the sample ID set:

```powershell
$env:SCHOOL_CHAT_SUPABASE_LIVE_TEST = "1"
python -m unittest discover -s tests/integration -p test_chat_supabase_live.py -v
```

Set `SCHOOL_CHAT_SAMPLE_GMAIL_IDS` to a comma-separated list of archived
synthetic message IDs to grant the preview access to several samples. To
compare vector-only and hybrid top results on three synthetic emails, use the
same live-test setting and run:

```powershell
python -m unittest discover -s tests/integration -p test_hybrid_search_live.py -v
```

The comparison uses the same local MiniLM embeddings for both methods, checks
the citations over the chat API, and rolls back its fixture rows.

### Search the archived school emails locally

Stop the preview and set `SCHOOL_CHAT_ARCHIVE_SENDER` to the same single From
address used for Gmail ingestion. This switches the local preview to that
sender's archived emails and excludes synthetic fixtures. Reuse the local
access token and launch from the same PowerShell terminal.

```powershell
$env:SCHOOL_CHAT_ARCHIVE_SENDER = "school@example.com"  # Use your scan sender here
python -m uvicorn school_reminders.rag.chat_local:create_local_app --factory --host 127.0.0.1 --port 8000 --no-proxy-headers --no-access-log
```

Use this loopback-only mode for the mailbox operator. The bearer token can
open cited email bodies from the configured sender. The preview searches the
existing Supabase archive without contacting Gmail.

Ask “Any school functions?” or “What’s on next week?” to list matching
reminders. The local model selects the action and optional filters. General
calendar questions include today and the next 29 days in Europe/London.
Ask for a specific week, month, ISO date range, or events in the latest
newsletter to change the scope. “Show me all events” and **All events** both
show the full authorized catalogue, grouped into upcoming, past and undated.
Results include the linked email for each event and flag missing extraction
records or source links. Questions about a particular event use passage search.

The pinned Qwen router runs on the local CPU from cached files. Download the
public weights once to enable chat routing. The download sends no school or
chat content. The **All events** button works without the model.

```powershell
python -c "from huggingface_hub import snapshot_download; from school_reminders.rag.event_intent import MODEL, REVISION; snapshot_download(MODEL, revision=REVISION, token=False, allow_patterns=['*.json', '*.safetensors', 'merges.txt'])"
```

For token-free local development, set `$env:SCHOOL_CHAT_LOCAL_NO_AUTH = "1"`
before running the preview command above. The chat opens directly on
`http://127.0.0.1:8000/chat/`. Keep `--host 127.0.0.1` and
`--no-proxy-headers` for this mode. Clear the setting to use bearer-token access.

### Inspect a RAG request in local Phoenix

The local chat uses a LangChain sequence to route each question to the
calendar or mail search. Opt-in OpenTelemetry spans record route and outcome
codes, source and result counts, and Qwen token counts. The trace payload
excludes questions, prompts, school email contents, IDs from source emails,
and exception messages. Phoenix runs on loopback and receives spans in the
background so chat can answer when the UI is down.

1. With Docker running, start Phoenix from the repository root. If a Phoenix
   server is already running on port 6006, stop it before starting the container.

   ```sh
   docker compose up -d phoenix
   ```

2. Add the tracing setting to the private `.secrets/.env` file. Keep the
   usual sender or sample settings for the chat preview.

   ```dotenv
   SCHOOL_CHAT_PHOENIX_TRACING=1
   ```

   From the chat's Python environment, install the chat extras and restart the
   preview with `--env-file` to load the local settings.

   ```sh
   python -m pip install -e ".[chat,embeddings]"
   python -m uvicorn school_reminders.rag.chat_local:create_local_app --factory --host 127.0.0.1 --port 8000 --no-proxy-headers --no-access-log --env-file .secrets/.env
   ```

3. Ask a question in [School Reminders chat](http://127.0.0.1:8000/chat/).
   In [Phoenix](http://127.0.0.1:6006/), open **Projects** and select
   **school-reminders-rag** and open the newest **school_chat.question** trace.
   Select a child span to see its duration and attributes. The chat response
   header `X-Trace-ID` matches the Phoenix trace ID.

| Span | What to look for |
| --- | --- |
| `chat.route_question` and `model.select_route` | Chosen path, Qwen timing and input token count. The first call can contain a `model.load_router` child for cold-start time. |
| `model.calendar_filters` | Time spent interpreting explicit filters, the selected date scope and generated token count. |
| `model.embed_query` and `supabase.hybrid_search` | MiniLM embedding time, database search time and the number of matching passages. |
| `supabase.calendar_query` | Calendar read time, candidate count, and the number of sources lacking a saved extraction record. |

Clicking **All events** produces a separate **school_chat.all_events** trace.
That path goes directly to the calendar. Opening a citation produces
**school_chat.citation** and measures the source lookup.

Compose runs the official Phoenix image and publishes its UI and OTLP receiver
on `127.0.0.1:6006`. The same `data/phoenix/traces.db` file is used for existing
and new traces. `docker compose stop phoenix` stops Phoenix and keeps the trace
database on disk. [Phoenix configuration](https://arize.com/docs/phoenix/self-hosting/configuration)

## Weekly reminders by email

The **Weekly school reminders** workflow runs on Sundays at **18:17 Europe/London**.
It reads active reminders from Supabase for the upcoming Monday–Sunday week across
all year groups. The email lists reminders in date order with their year and class,
verified details from the source, and the source email's subject and London receipt
date when available. Details such as times, locations, instructions and deadlines
appear when included in the saved quotes. An empty week shows `0 reminders this week`
and `No content found`.
The subject includes the selected week, for example
`School reminders weekly | 30 November–6 December 2026`.

The scheduler uses a saved calendar date when present. For an older date quote
with no year, it uses the September–August school year of the source email.
Reminders with unresolved dates, such as a weekday that conflicts with the
resolved date or a yearless quote that cannot be placed on or after its source
email date, count toward the date review total. Completed and cancelled reminders
are excluded.

The weekly scheduler always sends a digest after a successful read. It requires
the SMTP and Supabase settings described above. In a source checkout, the scheduler
can find the project's `.secrets` files when launched from another working
directory, including from PyCharm. Omit `--week-start` to use the upcoming London
week. On Monday, the default starts that day.

```sh
python -m school_reminders.schedulers.weekly.weekly_reminder --week-start 2026-11-30
```

In GitHub Actions, the weekly workflow requires the `SUPABASE_DB_URL` and
`SMTP_PASSWORD` repository secrets. The shared workflow setup supplies
`EMAIL_FROM` and `EMAIL_TO` using the same Gmail mailbox as the daily digest.
For a manual run, use
**Actions → Weekly school reminders → Run workflow** and optionally supply a Monday.
Each successful run sends a fresh email for the selected week.
The **Email the weekly reminders** step streams `[weekly]` logs for the Supabase
read, reminder counts, date selection, digest formatting, and SMTP acceptance.
The logs use aggregate counts for reminder data and keep email content private.

## Python development guidance

Repository skills in [.agents/skills](.agents/skills/) cover practical SOLID
principles, design patterns, Python style, typing, library choices, and validation.
[AGENTS.md](AGENTS.md) routes Python work through the project engineering skill.
The two community skills come from
[wshobson/agents](https://github.com/wshobson/agents/tree/main/plugins/python-development/skills);
see [provenance and local policy](.agents/skills/UPSTREAM.md).
You can explicitly request `$python-project-engineering`, `$python-design-patterns`,
or `$python-code-style`. Newly installed skills are available on the next turn.

These instructions preserve Python 3.10 support and unittest. Ruff and mypy are
recommended options, not installed or enforced checks. Adding skills does not
automatically enforce checks. The application has been refactored using these
skills while retaining its CLI options, export fields, and OAuth behavior.
