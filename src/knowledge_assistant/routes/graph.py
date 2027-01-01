from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from knowledge_assistant.config import Settings
from knowledge_assistant.routes.dependencies import get_settings
from knowledge_assistant.schemas.graph import (
    GraphEntityEdit,
    GraphRelationEdit,
    RelationReviewRequest,
)
from knowledge_assistant.services.extraction import workspace_ontology
from knowledge_assistant.services.graph_view import (
    add_graph_relation,
    delete_graph_relation,
    edit_graph_entity,
    get_graph,
)
from knowledge_assistant.services.temporal import (
    pending_relation_reviews,
    review_relation,
)

router = APIRouter()


@router.get("/graph")
def graph_view(
    entity_type: str | None = None,
    document_id: UUID | None = None,
    settings: Settings = Depends(get_settings),
) -> dict[str, list[dict]]:
    if entity_type is not None and entity_type not in workspace_ontology(settings).entity_types:
        raise HTTPException(status_code=422, detail="entity_type is not configured in ontology.yaml")
    try:
        return get_graph(settings, entity_type, document_id)
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail=f"Graph retrieval failed: {type(exc).__name__}: {exc}"
        ) from exc


@router.get("/ontology")
def ontology_view(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    return workspace_ontology(settings).model_dump()


@router.get("/graph/reviews")
def graph_reviews(settings: Settings = Depends(get_settings)) -> list[dict]:
    return pending_relation_reviews(settings)


@router.patch("/graph/entities/{entity_id}")
def patch_graph_entity(
    entity_id: str, body: GraphEntityEdit, settings: Settings = Depends(get_settings)
) -> dict[str, str]:
    try:
        changed = edit_graph_entity(settings, entity_id, body.name, body.entity_type)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not changed:
        raise HTTPException(status_code=404, detail="Entity was not found in this workspace.")
    return {"entity_id": entity_id, "name": body.name.strip(), "entity_type": body.entity_type}


@router.post("/graph/relations")
def post_graph_relation(
    body: GraphRelationEdit, settings: Settings = Depends(get_settings)
) -> dict[str, str]:
    try:
        manual_id = add_graph_relation(
            settings, body.source_entity_id, body.target_entity_id, body.relation_type, body.quote
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"manual_id": manual_id}


@router.delete("/graph/relations")
def remove_graph_relation(
    body: GraphRelationEdit, settings: Settings = Depends(get_settings)
) -> dict[str, int]:
    try:
        deleted = delete_graph_relation(
            settings, body.source_entity_id, body.target_entity_id, body.relation_type
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"deleted": deleted}


@router.patch("/graph/reviews/{assertion_id}")
def decide_graph_review(
    assertion_id: UUID, body: RelationReviewRequest, settings: Settings = Depends(get_settings)
) -> dict[str, str]:
    try:
        changed = review_relation(
            settings,
            assertion_id,
            body.status,
            body.valid_from,
            body.valid_to,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not changed:
        raise HTTPException(status_code=404, detail="Pending relation review does not exist")
    return {"id": str(assertion_id), "status": body.status}
