from fastapi import APIRouter, Depends, UploadFile

from knowledge_assistant.config import Settings
from knowledge_assistant.routes.dependencies import get_settings
from knowledge_assistant.routes.errors import translate_errors
from knowledge_assistant.services import voice as service

router = APIRouter()


@router.post("/voice/transcribe")
def transcribe(file: UploadFile, settings: Settings = Depends(get_settings)) -> dict[str, str]:
    with translate_errors():
        return service.transcribe(
            file.filename or "", file.file.read(settings.max_upload_bytes + 1), settings
        )
