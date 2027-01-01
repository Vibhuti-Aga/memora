# Memora

Memora is a personal knowledge assistant for notes and documents. The Next.js and Streamlit frontends both connect to a FastAPI backend that combines PostgreSQL vector and keyword
search with Neo4j graph traversal. LangGraph coordinates extraction, evidence
review and cited answers.

## Start locally

Use Python 3.13 and Docker Compose. Run these commands from the project root.

```bash
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp -n .env.example .env
```

Set unique PostgreSQL and Neo4j passwords in `.env`. Set `DATABASE_URL` to
match the PostgreSQL credentials and port. Set `GROQ_API_KEY` for the default
models. An optional `GENERATION_API_KEY` overrides it for final answers.
The model provider receives relevant document text and memory context.

Cache the local reranker and start the services.

```bash
hf download cross-encoder/ms-marco-MiniLM-L-6-v2
docker compose up -d --wait
PYTHONPATH=src python -m alembic upgrade head
PYTHONPATH=src python scripts/run_local.py
```

### Next.js website

For the React and Tailwind interface, install Node.js 20.20 or later. After the Python and database setup above, use the following commands in place of the last launcher command.

```bash
npm ci --prefix web
PYTHONPATH=src python scripts/run_local.py --web
```

Visit http://127.0.0.1:3000 and sign in with your existing Memora account. If FastAPI is already running at the default address, you can also run `cd web && npm run build && npm start -- --hostname 127.0.0.1`. Set the server environment variable `MEMORA_API` to override the default API address. Keep Google and Groq credentials in the backend environment. The Calendar callback still goes to FastAPI.

### Streamlit

Open the Streamlit URL printed by the launcher (configured by `STREAMLIT_HOST` and `STREAMLIT_PORT` in `.env`). The launcher starts FastAPI on `API_HOST` and `API_PORT` first and keeps it running while Streamlit is open. Stop the combined application with Ctrl+C.

If Streamlit is already running, stop that process before starting the combined launcher. It reports a port conflict before starting another service.

## Narrators and long-term memory

In Documents, supply the same full narrator name for notes written by the same person.
A single line beginning with “My name is …” can supply the name automatically.
After account creation, choose a preferred name for new notes. Change it with **Edit name** in the sidebar. Document-specific names and self-introductions take precedence. Existing graph records stay unchanged. For an existing unassigned document, enter its
narrator and choose **Re-sync**. Duplicate uploads leave the original unchanged.
The API accepts an optional `narrator` field on file and text uploads, and an
optional JSON body `{"narrator":"Anita Rao"}` on `POST /documents/{id}/retry-sync`.
Names identify people across notes, so use distinct names for people who share a name.

LangGraph loads same-narrator background, extracts facts, checks for omissions
with at most one supplemental pass, writes the graph, and consolidates document
memories. The configured model receives this context.
Nonempty chunks also receive an independent structured verification pass using
`VERIFIER_PROVIDER` and `VERIFIER_MODEL` (defaults: Groq and Qwen 3.8 27B). The
verifier checks missing relations and entity aliases against the source and workspace
context. If an extracted relation endpoint was omitted from the entity list, sync
reuses a same-name graph entity or creates a generic `Entity` node so the relation
can still be written. In the Graph page, **Edit graph** lets you rename/type entities
and add or remove relationships. If verification hits provider limits, the first-pass
extraction is retained and the document's extraction counts report the verification
failure.
Automatic consolidation adds facts only. A failed memory pass leaves the graph usable
and reports `memory_failed` in extraction counts. Re-sync retries consolidation.
Manual consolidation can also update or retire memories. Deleting a document
deactivates memories that cite it.

Chat searches active memories for source chunks alongside vector, keyword and
graph retrieval. The critic and answer generator receive source-linked hints.
Original passages remain the evidence for citations. Thread checkpoints are separate.
Each conversation has a persistent LangGraph checkpoint in PostgreSQL. The chat page
keeps its thread id in the URL and restores the visible transcript after a refresh;
**New conversation** starts a fresh thread. Previous turns help
resolve follow-up references; current retrieved sources remain the evidence for answers.

## Background workers

Run `alembic upgrade head` before starting the API and workers. Restart any older API
process first to avoid competing with its embedded worker. The API writes the
document, chunks, reminder scan flag and graph job in one PostgreSQL transaction.
Use **Refresh document status** to check progress and **Re-sync** to retry.

`PYTHONPATH=src python scripts/run_local.py` launches independent PostgreSQL graph
and reminder workers alongside the app. Add `--sqs` to replace the graph worker
with a publisher and SQS consumer. Use only one launcher per database.
For a standalone API, run each of these in its own terminal instead:

```bash
PYTHONPATH=src python -m knowledge_assistant.workers publish
PYTHONPATH=src python -m knowledge_assistant.workers consume
PYTHONPATH=src python -m knowledge_assistant.workers reminders
```

The first two require an active `memora` login and the Standard queue
`memora-graph` in `ap-south-1`. Both need GetQueueUrl. The publisher needs
SendMessage and the consumer needs ReceiveMessage and DeleteMessage.
For offline use replace both with the `local` role. Reminder scans always use
PostgreSQL and serialize per workspace.

The graph job table doubles as the outbox. Messages contain only a workspace
schema and job UUID. Publication failures roll back the publication timestamp.
Delivery is at least once. A consumer locks the matching row before processing.
After 30 minutes the publisher can resend unclaimed jobs or recover expired
leases. Keep graph work under 30 minutes to avoid overlapping attempts.
Application failures retry through PostgreSQL with backoff up to five attempts.
Inspect failed jobs there. Messages that repeatedly fail before acknowledgment
go to `memora-graph-dlq` after five receives. Inspect the worker logs and
correct the cause before redriving.

### SQS cost estimate

One consumer long-polling for 20 seconds over 31 days allows for 133,920 idle
receives. Add three requests per small job for send, receive and delete.
At 10,000 jobs this estimates 163,920 requests and $0 in SQS request charges
within the [monthly free allowance](https://aws.amazon.com/sqs/pricing/).
This excludes retries, startup lookups, other project traffic and any applicable
data transfer. No AWS compute or managed database is required. Check AWS Settings
> Billing before scaling. Stop the publisher and consumer when idle to stop
polling. The estimate does not enforce a usage cap.

## Accounts

Apply `alembic upgrade head` before starting the API. Registration creates an
empty workspace for each user.

The API issues a 12-hour bearer token from `POST /auth/register` and
`POST /auth/login` with JSON username and password. Send the token in the Authorization header with the Bearer
scheme. Use `POST /auth/logout` to revoke a session. Next.js uses an HTTP-only session cookie and forwards requests through its server. Streamlit keeps tokens in
Streamlit session state. Reloading the tab may require a new sign-in.

The local server uses a shared database service account. Workspace isolation is
enforced by application code. Each new account has its own PostgreSQL schema
and checkpoint schema. Neo4j uses scoped identifiers and owner filters.
Host administrators and direct database access remain privileged. Existing
maintenance scripts default to the original workspace. Future migrations that
change knowledge tables must also upgrade the user schemas listed by accounts.
Keep both services on loopback unless deployed behind HTTPS with access controls.

## Voice notes

Set `WHISPER_API_KEY` in the local `.env` and restart the API. The default
`WHISPER_MODEL` is `whisper-large-v3`. In **Documents → Voice note**, record
with microphone permission on localhost or HTTPS, or upload an audio file
within `MAX_UPLOAD_BYTES`. **Transcribe** sends audio to Groq through the
authenticated `POST /voice/transcribe` endpoint. Edit the text and choose
**Save voice note** to use normal note ingestion, including graph sync and
memory consolidation. Memora does not keep an audio attachment.

### Note reminders and Google Calendar

Run the migrations before starting Memora. New documents of type notes, note, journal or diary queue a separate structured model call per note. This includes approved voice transcripts. Relative dates use the note date or save time in Asia/Kolkata. The prompt includes up to 80 tasks from the signed-in account, prioritizing open work. Retry interrupted scans in Reminders. Existing notes are not scanned automatically.

For optional Calendar publishing, enable Google Calendar API and create a Google OAuth web client. Register `http://127.0.0.1:8000/oauth2callback` exactly, add test users while in testing, and set CALENDAR_CLIENT_ID and CALENDAR_CLIENT_SECRET in the local .env. Generate CALENDAR_TOKEN_KEY once with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Keep this key private and stable. Use HTTPS for non-local deployments and exclude OAuth query strings from logs.

In Reminders, connect Google, grant access and refresh. Select a task and confirm a time. Only the task title and scheduling details go to the primary calendar. Events are private, last 15 minutes and have a popup 10 minutes before. Date-only tasks suggest 09:00 IST. Repeating actions produce one occurrence. Changes in Google do not sync back. Updating or removing a Calendar event requires confirmation in Memora. Disconnecting clears the stored grant and leaves events intact. Tasks and their activity history are independent records retained after source note deletion.

## Original documents in Amazon S3

After upgrading to migration 0010, start a fresh API and workers together with

```bash
ORIGINALS_BUCKET=your-originals-bucket PYTHONPATH=src python scripts/run_local.py --web --sqs
```

For standalone services, set ORIGINALS_BUCKET in the API environment and run
`PYTHONPATH=src python -m knowledge_assistant.workers originals` separately.
Use the memora login in ap-south-1. The worker needs s3:PutObject under
originals/ and the API needs s3:GetObject and s3:DeleteObject there.
Leaving the setting empty disables staging of new uploads. Existing S3-backed
documents still need AWS access for downloads and deletion.

Originals include uploaded files and text notes. PostgreSQL keeps the bytes
until S3 validates the SHA-256 checksum. A failed PUT leaves the bytes staged
for retry. Check worker logs and the number of documents with non-null
original_bytes if uploads stall. A persistent failure on the oldest file can
delay later uploads. Search continues to use PostgreSQL chunks.

Use authenticated GET /documents/{document_id}/original to download the bytes.
Documents ingested before S3 was enabled require a byte-identical reupload.
Reuploading restores the original without repeating graph extraction.
Delete through the API so the S3 object is removed before the document row.
Retry a failed delete through the same endpoint. Bucket versioning is off.

At Mumbai S3 Standard rates, 1,000 files of 1 MiB each retained for a month
with one PUT and GET each cost about $0.03 before credits and any transfer
charges. Retained data accumulates across months. Check AWS Settings > Billing
for remaining credits and plan expiry. This configuration sets no spending cap.

Private deployment, database transfer and live checks are in [deploy/README.md](deploy/README.md).
