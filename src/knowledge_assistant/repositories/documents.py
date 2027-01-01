from knowledge_assistant.config import Settings
from knowledge_assistant.database import postgres_connection


def list_documents(settings: Settings) -> list[dict]:
    schema = settings.postgres_schema
    with postgres_connection(settings) as connection:
        cursor = connection.execute(
            f"""SELECT id, title, doc_type, original_filename, content_hash, metadata,
                       created_at, graph_sync_status, graph_synced_at, graph_sync_error
                FROM \"{schema}\".documents
                ORDER BY created_at DESC, id
                LIMIT %s""",
            (settings.document_list_limit,),
        )
        columns = [column.name for column in cursor.description]
        rows = cursor.fetchall()
    return [dict(zip(columns, row, strict=True)) for row in rows]
