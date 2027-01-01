from datetime import datetime
from uuid import UUID

from pydantic import BaseModel


class MemoryItem(BaseModel):
    id: UUID
    content: str
    category: str
    source_chunk_ids: list[UUID]
    is_active: bool
    created_at: datetime
    updated_at: datetime


class MemoryPatch(BaseModel):
    content: str | None = None
    category: str | None = None
    is_active: bool | None = None


class ConsolidateRequest(BaseModel):
    document_id: UUID | None = None
