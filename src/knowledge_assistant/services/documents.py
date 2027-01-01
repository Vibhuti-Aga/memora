from datetime import date
from uuid import UUID

from knowledge_assistant.config import Settings
from knowledge_assistant.schemas.documents import IngestResponse
from knowledge_assistant.services.graph_sync import (
    DocumentGraphSyncService,
    delete_document_from_postgres,
    finish_document_deletion,
    record_deletion_error,
)
from knowledge_assistant.services.ingestion import ingest_bytes


def ingest(
    settings: Settings,
    content: bytes,
    filename: str,
    *,
    title: str,
    doc_type: str,
    tags: list[str],
    document_date: date | None,
    narrator: str | None,
) -> IngestResponse:
    document_id, duplicate, chunk_count = ingest_bytes(
        content,
        filename,
        title=title,
        doc_type=doc_type,
        tags=tags,
        document_date=document_date,
        narrator=narrator,
        settings=settings,
    )
    return IngestResponse(
        id=UUID(document_id),
        title=title,
        doc_type=doc_type,
        original_filename=filename,
        duplicate=duplicate,
        chunk_count=chunk_count,
        graph_sync_status="pending",
        graph_sync_error=None,
        extraction_stats=None,
    )


def delete(settings: Settings, document_id: UUID) -> bool:
    if not delete_document_from_postgres(settings, document_id):
        return False
    try:
        DocumentGraphSyncService(settings).delete_graph_document(document_id)
        finish_document_deletion(settings, document_id)
    except Exception as exc:
        record_deletion_error(settings, document_id, str(exc))
        raise
    return True
