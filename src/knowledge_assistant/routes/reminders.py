from uuid import UUID

from fastapi import APIRouter, Depends

from knowledge_assistant.config import Settings
from knowledge_assistant.routes.dependencies import get_settings
from knowledge_assistant.routes.errors import translate_errors
from knowledge_assistant.schemas.reminders import Edit
from knowledge_assistant.services import reminders as service

router = APIRouter(prefix="/reminders")


@router.get("")
def overview(settings: Settings = Depends(get_settings)):
    with translate_errors():
        return service.overview(settings)


@router.post("/scan/{document_id}")
def retry(document_id: UUID, settings: Settings = Depends(get_settings)):
    with translate_errors():
        return service.retry(document_id, settings)


@router.patch("/{task_id}")
def edit(task_id: UUID, body: Edit, settings: Settings = Depends(get_settings)):
    with translate_errors():
        return service.edit(task_id, body, settings)
