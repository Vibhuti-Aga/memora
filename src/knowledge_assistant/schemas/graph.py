from datetime import date

from pydantic import BaseModel, Field


class RelationReviewRequest(BaseModel):
    status: str
    valid_from: date | None = None
    valid_to: date | None = None


class GraphEntityEdit(BaseModel):
    name: str = Field(min_length=1, max_length=500)
    entity_type: str = Field(min_length=1, max_length=100)


class GraphRelationEdit(BaseModel):
    source_entity_id: str = Field(min_length=1, max_length=100)
    target_entity_id: str = Field(min_length=1, max_length=100)
    relation_type: str = Field(min_length=1, max_length=100)
    quote: str = Field(default="", max_length=5000)
