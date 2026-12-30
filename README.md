# Memora

Memora is a personal knowledge assistant for notes and documents. Streamlit
connects to a FastAPI backend that combines PostgreSQL vector and keyword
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

Open the Streamlit URL printed by the launcher (configured by `STREAMLIT_HOST` and `STREAMLIT_PORT` in `.env`). The launcher starts FastAPI on `API_HOST` and `API_PORT` first and keeps it running while Streamlit is open. Stop the combined application with Ctrl+C.

If Streamlit is already running, stop that process before starting the combined launcher. It reports a port conflict before starting another service.

## Narrators and long-term memory

In Documents, supply the same full narrator name for notes written by the same person.
A single line beginning with “My name is …” can supply the name automatically.
An unnamed note can inherit the sole known narrator in the workspace. For an existing unassigned document, enter its
narrator and choose **Re-sync**. Duplicate uploads leave the original unchanged.
The API accepts an optional `narrator` field on file and text uploads, and an
optional JSON body `{"narrator":"Anita Rao"}` on `POST /documents/{id}/retry-sync`.
Names identify people across notes, so use distinct names for people who share a name.

LangGraph loads same-narrator background, extracts facts, checks for omissions
with at most one supplemental pass, writes the graph, and consolidates document
memories. The configured model receives this context.
First-person chunks also receive an independent structured verification pass using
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

Document ingestion stores the document and queues graph extraction in PostgreSQL.
The API's background worker processes queued graph jobs and retries transient failures,
so uploads return without waiting for model extraction. Use **Refresh document status**
to see whether graph sync has completed or failed, and **Re-sync** to retry a document.

## Accounts

Apply `alembic upgrade head` before starting the API. Registration creates an
empty workspace. To link the original local workspace to a single account, run
`PYTHONPATH=src python scripts/create_claim_code.py` once on the host. Enter the
contents of the private `.legacy-claim` file during registration. The code is
removed after a successful claim. Never share the code or commit it.

The API issues a 12-hour bearer token from `POST /auth/register` and
`POST /auth/login` with JSON username and password. Registration accepts an
optional claim_code. Send the token in the Authorization header with the Bearer
scheme. Use `POST /auth/logout` to revoke a session. The UI keeps tokens in
Streamlit session state. Reloading the tab may require a new sign-in.

The local server uses a shared database service account. Workspace isolation is
enforced by application code. Each new account has its own PostgreSQL schema
and checkpoint schema. Neo4j uses scoped identifiers and owner filters.
Host administrators and direct database access remain privileged. Existing
maintenance scripts default to the original workspace. Future migrations that
change knowledge tables must also upgrade the user schemas listed by accounts.
Keep both services on loopback unless deployed behind HTTPS with access controls.
