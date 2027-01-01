from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response

from knowledge_assistant.config import Settings
from knowledge_assistant.repositories import memory
from knowledge_assistant.routes.dependencies import get_settings
from knowledge_assistant.schemas.memory import (
    ConsolidateRequest,
    MemoryItem,
    MemoryPatch,
)
from knowledge_assistant.services import memory_items
from knowledge_assistant.services.memory import MemoryService

router = APIRouter()


@router.get("/memory", response_model=list[MemoryItem])
def list_memory(settings: Settings = Depends(get_settings)) -> list[MemoryItem]:
    return [MemoryItem.model_validate(row) for row in memory.list_memory(settings)]


@router.patch("/memory/{memory_id}", response_model=MemoryItem)
def edit_memory(
    memory_id: UUID, body: MemoryPatch, settings: Settings = Depends(get_settings)
) -> MemoryItem:
    try:
        row = memory_items.edit_memory(settings, memory_id, body)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if row is None:
        raise HTTPException(status_code=404, detail=f"Memory item {memory_id} does not exist")
    return MemoryItem.model_validate(row)


@router.delete("/memory/{memory_id}", status_code=204)
def delete_memory(memory_id: UUID, settings: Settings = Depends(get_settings)) -> Response:
    if not memory.deactivate_memory(settings, memory_id):
        raise HTTPException(status_code=404, detail=f"Memory item {memory_id} does not exist")
    return Response(status_code=204)


@router.post("/memory/consolidate")
def consolidate_memory(
    body: ConsolidateRequest, settings: Settings = Depends(get_settings)
) -> dict[str, int]:
    try:
        return MemoryService(settings).consolidate(body.document_id)
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail=f"Memory consolidation failed: {type(exc).__name__}: {exc}"
        ) from exc
