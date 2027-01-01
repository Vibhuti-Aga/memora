from uuid import UUID

from knowledge_assistant.config import Settings
from knowledge_assistant.repositories import memory
from knowledge_assistant.schemas.memory import MemoryPatch
from knowledge_assistant.services.extraction import load_ontology


def edit_memory(settings: Settings, memory_id: UUID, body: MemoryPatch) -> dict | None:
    if not body.model_fields_set:
        raise ValueError("At least one memory field is required")
    if body.content is not None and not body.content.strip():
        raise ValueError("Memory content must not be blank")
    if body.category is not None and body.category not in load_ontology().memory_categories:
        raise ValueError("Memory category is not configured in ontology.yaml")
    return memory.update_memory(
        settings,
        memory_id,
        content=body.content.strip() if body.content is not None else None,
        category=body.category,
        is_active=body.is_active,
    )
