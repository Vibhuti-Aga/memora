from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse

from knowledge_assistant.config import Settings
from knowledge_assistant.routes.dependencies import account, get_settings
from knowledge_assistant.routes.errors import translate_errors
from knowledge_assistant.schemas.calendar import Schedule
from knowledge_assistant.services import calendar as service

router = APIRouter()


@router.get("/calendar")
def connection(request: Request, user=Depends(account)):
    with translate_errors():
        return service.connection(request.app.state.settings, user)


@router.post("/calendar/connect")
def connect(request: Request, user=Depends(account)):
    with translate_errors():
        return service.connect(request.app.state.settings, user)


@router.delete("/calendar")
def disconnect(request: Request, user=Depends(account)):
    with translate_errors():
        return service.disconnect(request.app.state.settings, user)


@router.get("/oauth2callback", response_class=PlainTextResponse)
def callback(request: Request, state: str, code: str = ""):
    with translate_errors():
        return service.callback(request.app.state.settings, state, code)


@router.post("/reminders/{task_id}/calendar")
def publish(
    task_id: UUID,
    request: Request,
    body: Schedule | None = None,
    settings: Settings = Depends(get_settings),
    user=Depends(account),
):
    with translate_errors():
        return service.publish(task_id, request.app.state.settings, body, settings, user)
