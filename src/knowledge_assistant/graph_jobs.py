from __future__ import annotations

import logging
import threading
from uuid import UUID

from knowledge_assistant.auth import scoped_settings
from knowledge_assistant.config import Settings
from knowledge_assistant.database import postgres_connection
from knowledge_assistant.graph_sync import DocumentGraphSyncService

logger = logging.getLogger(__name__)


def enqueue_graph_sync(settings: Settings, document_id: UUID | str, narrator: str | None = None) -> bool:
    schema = settings.postgres_schema
    with postgres_connection(settings) as connection:
        with connection.transaction():
            document = connection.execute(
                f'SELECT graph_sync_status FROM "{schema}".documents WHERE id=%s', (str(document_id),)
            ).fetchone()
            if document is None:
                raise LookupError(f"Document {document_id} does not exist")
            if document[0] == "deleting":
                raise ValueError(f"Document {document_id} is being deleted")
            connection.execute(
                f'''UPDATE "{schema}".documents
                    SET graph_sync_status='pending',graph_sync_error=NULL,graph_synced_at=NULL
                    WHERE id=%s''',
                (str(document_id),),
            )
            row = connection.execute(
                f'''INSERT INTO "{schema}".graph_sync_jobs(document_id,narrator)
                    VALUES (%s,%s)
                    ON CONFLICT (document_id) DO UPDATE SET
                        narrator=COALESCE(EXCLUDED.narrator,graph_sync_jobs.narrator),
                        status='pending',attempts=0,available_at=now(),locked_at=NULL,
                        last_error=NULL,updated_at=now()
                    WHERE graph_sync_jobs.status <> 'running'
                    RETURNING id''',
                (str(document_id), narrator),
            ).fetchone()
    return row is not None


def _workspace_settings(base: Settings) -> list[Settings]:
    workspaces = {base.postgres_schema: base}
    with postgres_connection(base) as connection:
        accounts = connection.execute(
            f'SELECT id,legacy,username,display_name FROM "{base.postgres_schema}".accounts ORDER BY created_at'
        ).fetchall()
    for account_id, legacy, username, display_name in accounts:
        scoped = scoped_settings(base, account_id, legacy, username, display_name)
        workspaces[scoped.postgres_schema] = scoped
    return list(workspaces.values())


def _claim_job(settings: Settings) -> dict | None:
    schema = settings.postgres_schema
    with postgres_connection(settings) as connection:
        with connection.transaction():
            expired = connection.execute(
                f'''UPDATE "{schema}".graph_sync_jobs
                    SET status='failed',last_error=COALESCE(last_error,'Worker lease expired after final attempt'),
                        locked_at=NULL,updated_at=now()
                    WHERE status='running' AND locked_at < now()-interval '30 minutes'
                      AND attempts >= max_attempts
                    RETURNING document_id,last_error'''
            ).fetchall()
            for document_id, error in expired:
                connection.execute(
                    f'''UPDATE "{schema}".documents
                        SET graph_sync_status='failed',graph_sync_error=%s,graph_synced_at=NULL
                        WHERE id=%s AND graph_sync_status <> 'deleting' ''',
                    (error, document_id),
                )
            row = connection.execute(
                f'''WITH candidate AS (
                      SELECT id FROM "{schema}".graph_sync_jobs
                      WHERE (status='pending' AND available_at <= now() AND attempts < max_attempts)
                         OR (status='running' AND locked_at < now()-interval '30 minutes'
                             AND attempts < max_attempts)
                      ORDER BY created_at
                      FOR UPDATE SKIP LOCKED
                      LIMIT 1
                    )
                    UPDATE "{schema}".graph_sync_jobs AS job
                    SET status='running',attempts=job.attempts+1,locked_at=now(),updated_at=now()
                    FROM candidate WHERE job.id=candidate.id
                    RETURNING job.id,job.document_id,job.narrator,job.attempts,job.max_attempts'''
            ).fetchone()
    if row is None:
        return None
    return {"id": row[0], "document_id": row[1], "narrator": row[2],
            "attempts": row[3], "max_attempts": row[4]}


def _finish_job(settings: Settings, job: dict, error: Exception | None = None) -> None:
    schema = settings.postgres_schema
    with postgres_connection(settings) as connection:
        with connection.transaction():
            if error is None:
                connection.execute(
                    f'''UPDATE "{schema}".graph_sync_jobs
                        SET status='completed',locked_at=NULL,last_error=NULL,updated_at=now()
                        WHERE id=%s''', (job["id"],)
                )
                return
            retry = job["attempts"] < job["max_attempts"]
            status = "pending" if retry else "failed"
            delay_seconds = min(10 * (2 ** job["attempts"]), 300)
            message = f"{type(error).__name__}: {error}"[:4000]
            connection.execute(
                f'''UPDATE "{schema}".graph_sync_jobs
                    SET status=%s,available_at=now()+(%s * interval '1 second'),locked_at=NULL,
                        last_error=%s,updated_at=now()
                    WHERE id=%s''',
                (status, delay_seconds if retry else 0, message, job["id"]),
            )
            connection.execute(
                f'''UPDATE "{schema}".documents
                    SET graph_sync_status=%s,graph_sync_error=%s,graph_synced_at=NULL
                    WHERE id=%s AND graph_sync_status <> 'deleting' ''',
                (status, message, str(job["document_id"])),
            )


def process_one_job(settings: Settings) -> bool:
    job = _claim_job(settings)
    if job is None:
        return False
    try:
        DocumentGraphSyncService(settings).sync_document(job["document_id"], job["narrator"])
    except Exception as exc:
        logger.exception("Graph sync job failed for document %s", job["document_id"])
        _finish_job(settings, job, exc)
    else:
        _finish_job(settings, job)
    return True


def graph_worker_loop(base: Settings, stop: threading.Event, poll_seconds: float = 1.0) -> None:
    while not stop.is_set():
        did_work = False
        try:
            for settings in _workspace_settings(base):
                if process_one_job(settings):
                    did_work = True
                    break
        except Exception:
            logger.exception("Graph sync worker poll failed")
        if not did_work:
            stop.wait(poll_seconds)
