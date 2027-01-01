"""S3 originals scoped to the authenticated workspace and document UUID."""
import base64
from functools import lru_cache
from uuid import UUID

from knowledge_assistant.database import postgres_connection


@lru_cache(maxsize=1)
def storage():
    from knowledge_assistant.integrations.aws_clients import client
    return client("s3")


def location(schema, document_id, bucket):
    return {"Bucket": bucket, "Key": f"originals/{schema}/{UUID(str(document_id))}"}


def stage_original(conn, settings, document_id, content):
    if settings.originals_bucket and content is not None:
        conn.execute(f'''UPDATE "{settings.postgres_schema}".documents
            SET original_bucket=%s, original_bytes=%s
            WHERE id=%s AND original_bucket IS NULL AND graph_sync_status <> 'deleting' ''',
            (settings.originals_bucket, content, document_id))


def upload_one(settings):
    schema = settings.postgres_schema
    # Serialize publication with deletion. A retry overwrites the same key.
    with postgres_connection(settings) as conn, conn.transaction():
        row = conn.execute(f'''SELECT id, original_bytes, content_hash, original_bucket
            FROM "{schema}".documents WHERE original_bytes IS NOT NULL
            AND graph_sync_status <> 'deleting' ORDER BY created_at
            LIMIT 1 FOR UPDATE SKIP LOCKED''').fetchone()
        if not row:
            return False
        uid, content, digest, bucket = row
        storage().put_object(**location(schema, uid, bucket), Body=content,
                             ChecksumSHA256=base64.b64encode(bytes.fromhex(digest)).decode(),
                             ServerSideEncryption="AES256")
        conn.execute(f'UPDATE "{schema}".documents SET original_bytes=NULL WHERE id=%s', (uid,))
    return True


def read_original(settings, uid):
    schema = settings.postgres_schema
    with postgres_connection(settings) as conn:
        row = conn.execute(f'''SELECT original_bucket, original_bytes FROM "{schema}".documents
            WHERE id=%s AND graph_sync_status <> 'deleting' ''', (uid,)).fetchone()
    if not row or not row[0]:
        return None
    if row[1] is not None:
        return row[1]
    body = storage().get_object(**location(schema, uid, row[0]))["Body"]
    try:
        return body.read()
    finally:
        body.close()


def remove_original(conn, schema, uid):
    row = conn.execute(f'SELECT original_bucket FROM "{schema}".documents WHERE id=%s FOR UPDATE',
                       (uid,)).fetchone()
    if row and row[0]:
        storage().delete_object(**location(schema, uid, row[0]))
