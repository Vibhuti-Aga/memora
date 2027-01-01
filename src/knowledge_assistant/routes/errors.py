from contextlib import contextmanager

from fastapi import HTTPException

from knowledge_assistant.services.errors import ServiceError


@contextmanager
def translate_errors():
    try:
        yield
    except ServiceError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
