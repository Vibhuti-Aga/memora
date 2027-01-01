from uuid import UUID

from knowledge_assistant.config import Settings
from knowledge_assistant.database import postgres_connection


def list_memory(settings: Settings) -> list[dict]:
    schema = settings.postgres_schema
    with postgres_connection(settings) as connection:
        cursor = connection.execute(
            f'''SELECT id,content,category,source_chunk_ids,is_active,created_at,updated_at
                FROM "{schema}".memory_items ORDER BY updated_at DESC,id'''
        )
        names = [column.name for column in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


def update_memory(
    settings: Settings,
    memory_id: UUID,
    *,
    content: str | None,
    category: str | None,
    is_active: bool | None,
) -> dict | None:
    schema = settings.postgres_schema
    with postgres_connection(settings) as connection:
        cursor = connection.execute(
            f'''UPDATE "{schema}".memory_items
                SET content=COALESCE(%s,content),category=COALESCE(%s,category),
                    is_active=COALESCE(%s,is_active),updated_at=now()
                WHERE id=%s RETURNING id,content,category,source_chunk_ids,is_active,created_at,updated_at''',
            (content, category, is_active, str(memory_id)),
        )
        row = cursor.fetchone()
        names = [column.name for column in cursor.description]
    return dict(zip(names, row, strict=True)) if row is not None else None


def deactivate_memory(settings: Settings, memory_id: UUID) -> bool:
    schema = settings.postgres_schema
    with postgres_connection(settings) as connection:
        row = connection.execute(
            f'''UPDATE "{schema}".memory_items SET is_active=false,updated_at=now()
                WHERE id=%s RETURNING id''',
            (str(memory_id),),
        ).fetchone()
    return row is not None
