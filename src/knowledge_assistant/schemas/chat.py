from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from knowledge_assistant.schemas.retrieval import RetrievalFilters


class ChatRequest(BaseModel):
    query: str
    filters: RetrievalFilters = Field(default_factory=RetrievalFilters)
    thread_id: UUID | None = None


class Citation(BaseModel):
    chunk_id: UUID
    document_id: UUID
    title: str
    original_filename: str
    page: int | None
    heading: str | None
    text: str
    metadata: dict[str, Any]


class ChatResult(BaseModel):
    answer: str
    citations: list[Citation]
    critique_trace: list[dict[str, Any]]
    insufficient_context: bool
    thread_id: str
