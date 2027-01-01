from datetime import date
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class RetrievalFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doc_types: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    date_from: date | None = None
    date_to: date | None = None
    document_ids: list[UUID] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_date_range(self) -> "RetrievalFilters":
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from must be on or before date_to")
        return self


class RetrievedChunk(BaseModel):
    chunk_id: UUID
    document_id: UUID
    title: str
    doc_type: str
    original_filename: str
    page: int | None
    heading: str | None
    text: str
    metadata: dict[str, Any]
    provenance: list[str]
    semantic_score: float | None
    query_similarity_score: float | None
    lexical_score: float | None
    rrf_score: float
    rerank_score: float


class RetrievalResponse(BaseModel):
    query: str
    results: list[RetrievedChunk]
    branch_counts: dict[str, int]
