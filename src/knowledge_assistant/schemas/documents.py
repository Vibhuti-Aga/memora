from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class IngestResponse(BaseModel):
    id: UUID
    title: str
    doc_type: str
    original_filename: str
    duplicate: bool
    chunk_count: int
    graph_sync_status: str
    graph_sync_error: str | None
    extraction_stats: dict[str, int] | None


class TextIngestRequest(BaseModel):
    narrator: str | None = Field(default=None, max_length=100)
    text: str
    title: str = "Typed text"
    doc_type: str = "notes"
    tags: list[str] = Field(default_factory=list)
    document_date: date | None = None


class GraphSyncResponse(BaseModel):
    document_id: UUID
    graph_sync_status: str
    extraction_stats: dict[str, int] | None = None


class DocumentSummary(BaseModel):
    id: UUID
    title: str
    doc_type: str
    original_filename: str
    content_hash: str
    metadata: dict[str, Any]
    created_at: datetime
    graph_sync_status: str
    graph_synced_at: datetime | None
    graph_sync_error: str | None
