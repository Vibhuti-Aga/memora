"""Build the FastAPI application and manage shared resources."""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from knowledge_assistant.config import Settings
from knowledge_assistant.database import close_connection_pools
from knowledge_assistant.routes import (
    auth,
    calendar,
    chat,
    documents,
    graph,
    health,
    memory,
    reminders,
    voice,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.settings = Settings()
    try:
        yield
    finally:
        close_connection_pools()


app = FastAPI(title="Local Knowledge Assistant", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(voice.router)
app.include_router(reminders.router)
app.include_router(calendar.router)
app.include_router(health.router)
app.include_router(documents.router)
app.include_router(chat.router)
app.include_router(memory.router)
app.include_router(graph.router)
