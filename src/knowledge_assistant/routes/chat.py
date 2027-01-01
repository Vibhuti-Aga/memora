from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException

from knowledge_assistant.config import Settings
from knowledge_assistant.integrations.llm_errors import LLMRateLimitError
from knowledge_assistant.routes.dependencies import get_settings
from knowledge_assistant.schemas.chat import ChatRequest, ChatResult
from knowledge_assistant.services.generation import ChatService

router = APIRouter()


@router.post("/chat", response_model=ChatResult)
def chat(body: ChatRequest, settings: Settings = Depends(get_settings)) -> ChatResult:
    if not body.query.strip():
        raise HTTPException(status_code=422, detail="query must not be blank")
    try:
        return ChatService(settings).chat_once(body.query, body.filters, str(body.thread_id or uuid4()))
    except LLMRateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Chat failed: {type(exc).__name__}: {exc}") from exc


@router.get("/chat/{thread_id}")
def get_chat(thread_id: UUID, settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    try:
        messages = ChatService(settings).conversation_messages(str(thread_id))
        return {"thread_id": str(thread_id), "messages": messages}
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail=f"Chat history failed: {type(exc).__name__}: {exc}"
        ) from exc
