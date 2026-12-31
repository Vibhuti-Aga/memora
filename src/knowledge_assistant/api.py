from contextlib import asynccontextmanager
from datetime import date, datetime
import threading
from typing import Any
from uuid import UUID, uuid4

from fastapi import BackgroundTasks, Body, Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field
from psycopg import Error as PsycopgError
from starlette.concurrency import run_in_threadpool

from knowledge_assistant.config import Settings
from knowledge_assistant.auth import router as auth_router, get_settings
from knowledge_assistant.voice import router as voice_router
from knowledge_assistant.reminders import router as reminders_router, scan_notes
from knowledge_assistant.calendar_sync import router as calendar_router
from knowledge_assistant.database import close_connection_pools, postgres_connection
from knowledge_assistant.graph_sync import (
    DocumentGraphSyncService,
    delete_document_from_postgres,
    finish_document_deletion,
    record_deletion_error,
)
from knowledge_assistant.graph_jobs import enqueue_graph_sync, graph_worker_loop
from knowledge_assistant.health import check_llm_runtime, check_neo4j, check_postgres
from knowledge_assistant.ingestion import ingest_bytes, safe_filename
from knowledge_assistant.generation import ChatService, ChatResult
from knowledge_assistant.llm_errors import LLMRateLimitError
from knowledge_assistant.memory import MemoryService
from knowledge_assistant.retrieval import RetrievalFilters
from knowledge_assistant.extraction import load_ontology, workspace_ontology
from knowledge_assistant.graph_view import (
    add_graph_relation, delete_graph_relation, edit_graph_entity, get_graph,
)
from knowledge_assistant.temporal import pending_relation_reviews, review_relation


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.settings = Settings()
    stop_worker = threading.Event()
    worker = threading.Thread(
        target=graph_worker_loop,
        args=(app.state.settings, stop_worker),
        name="graph-sync-worker",
        daemon=True,
    )
    worker.start()
    try:
        yield
    finally:
        stop_worker.set()
        worker.join(timeout=30)
        if not worker.is_alive():
            close_connection_pools()


app = FastAPI(title="Local Knowledge Assistant", lifespan=lifespan)
app.include_router(auth_router)
app.include_router(voice_router)
app.include_router(reminders_router)
app.include_router(calendar_router)


class IngestResponse(BaseModel):
    id: UUID
    title: str
    doc_type: str
    original_filename: str
    duplicate: bool
    chunk_count: int
    graph_sync_status: str
    graph_sync_error: str | None
    extraction_stats: dict[str, int] | None


class TextIngestRequest(BaseModel):
    narrator: str | None = Field(default=None, max_length=100)
    text: str
    title: str = "Typed text"
    doc_type: str = "notes"
    tags: list[str] = Field(default_factory=list)
    document_date: date | None = None


class GraphSyncResponse(BaseModel):
    document_id: UUID
    graph_sync_status: str
    extraction_stats: dict[str, int] | None = None


class DocumentSummary(BaseModel):
    id: UUID
    title: str
    doc_type: str
    original_filename: str
    content_hash: str
    metadata: dict[str, Any]
    created_at: datetime
    graph_sync_status: str
    graph_synced_at: datetime | None
    graph_sync_error: str | None


class ChatRequest(BaseModel):
    query: str
    filters: RetrievalFilters = Field(default_factory=RetrievalFilters)
    thread_id: UUID | None = None


class MemoryItem(BaseModel):
    id: UUID
    content: str
    category: str
    source_chunk_ids: list[UUID]
    is_active: bool
    created_at: datetime
    updated_at: datetime


class MemoryPatch(BaseModel):
    content: str | None = None
    category: str | None = None
    is_active: bool | None = None


class ConsolidateRequest(BaseModel):
    document_id: UUID | None = None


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




@app.get("/health")
def health(request: Request) -> dict[str, object]:
    settings = request.app.state.settings
    checks = {}
    failures = []
    for name, check in (("postgres", check_postgres), ("neo4j", check_neo4j), ("llm_runtime", check_llm_runtime)):
        try:
            checks[name] = check(settings)
        except Exception as exc:
            checks[name] = {"status": "error"}
            failures.append(name)
    if failures:
        raise HTTPException(status_code=503, detail={"status": "unhealthy", "checks": checks})
    return {"status": "ok", "checks": checks}


@app.post("/documents", response_model=IngestResponse)
async def upload_document(
    background: BackgroundTasks,
    response: Response,
    file: UploadFile = File(...),
    doc_type: str = Form(...),
    title: str | None = Form(default=None),
    narrator: str | None = Form(default=None, max_length=100),
    tags: list[str] | None = Form(default=None),
    document_date: date | None = Form(default=None),
    settings: Settings = Depends(get_settings),
) -> IngestResponse:
    if file.filename is None:
        raise HTTPException(status_code=422, detail="An original filename is required")
    filename = safe_filename(file.filename)
    content = await file.read(settings.max_upload_bytes + 1)
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(status_code=413, detail="Uploaded file exceeds MAX_UPLOAD_BYTES")
    document_title = title if title is not None else filename.rsplit(".", 1)[0]
    try:
        document_id, duplicate, chunk_count = await run_in_threadpool(
            ingest_bytes,
            content,
            filename,
            title=document_title,
            doc_type=doc_type,
            tags=tags or [],
            document_date=document_date,
            settings=settings,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except PsycopgError as exc:
        raise HTTPException(status_code=503, detail=f"Postgres ingestion failed: {exc}") from exc
    response.status_code = 200 if duplicate else 201
    graph_status = "pending"
    graph_error = None
    if not duplicate:
        try:
            background.add_task(scan_notes, settings)
            enqueue_graph_sync(settings, document_id, narrator)
        except Exception as exc:
            graph_status = "failed"
            graph_error = f"Graph sync could not be queued: {type(exc).__name__}: {exc}"
    return IngestResponse(
        id=UUID(document_id),
        title=document_title,
        doc_type=doc_type,
        original_filename=filename,
        duplicate=duplicate,
        chunk_count=chunk_count,
        graph_sync_status=graph_status,
        graph_sync_error=graph_error,
        extraction_stats=None,
    )


@app.post("/documents/text", response_model=IngestResponse)
def ingest_text(
    background: BackgroundTasks,
    body: TextIngestRequest,
    response: Response,
    settings: Settings = Depends(get_settings),
) -> IngestResponse:
    content = body.text.encode("utf-8")
    if not body.text.strip():
        raise HTTPException(status_code=422, detail="Text must not be blank")
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(status_code=413, detail="Text exceeds MAX_UPLOAD_BYTES")
    title = body.title.strip() or "Typed text"
    filename = safe_filename(f"{title}.txt")
    try:
        document_id, duplicate, chunk_count = ingest_bytes(
            content, filename, title=title, doc_type=body.doc_type.strip() or "notes",
            tags=body.tags, document_date=body.document_date, settings=settings,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except PsycopgError as exc:
        raise HTTPException(status_code=503, detail=f"Postgres ingestion failed: {exc}") from exc
    response.status_code = 200 if duplicate else 201
    graph_status, graph_error = "pending", None
    if not duplicate:
        try:
            background.add_task(scan_notes, settings)
            enqueue_graph_sync(settings, document_id, body.narrator)
        except Exception as exc:
            graph_status = "failed"
            graph_error = f"Graph sync could not be queued: {type(exc).__name__}: {exc}"
    return IngestResponse(
        id=UUID(document_id), title=title, doc_type=body.doc_type.strip() or "notes",
        original_filename=filename, duplicate=duplicate, chunk_count=chunk_count,
        graph_sync_status=graph_status, graph_sync_error=graph_error,
        extraction_stats=None,
    )


@app.get("/documents", response_model=list[DocumentSummary])
def list_documents(settings: Settings = Depends(get_settings)) -> list[DocumentSummary]:
    schema = settings.postgres_schema
    with postgres_connection(settings) as connection:
        cursor = connection.execute(
            f"""SELECT id, title, doc_type, original_filename, content_hash, metadata,
                       created_at, graph_sync_status, graph_synced_at, graph_sync_error
                FROM \"{schema}\".documents
                ORDER BY created_at DESC, id
                LIMIT %s""",
            (settings.document_list_limit,),
        )
        columns = [column.name for column in cursor.description]
        rows = cursor.fetchall()
    return [DocumentSummary.model_validate(dict(zip(columns, row, strict=True))) for row in rows]


@app.post("/documents/{document_id}/retry-sync", response_model=GraphSyncResponse)
def retry_document_sync(document_id: UUID, narrator: str | None = Body(None, embed=True, max_length=100), settings: Settings = Depends(get_settings)) -> GraphSyncResponse:
    try:
        enqueue_graph_sync(settings, document_id, narrator)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Graph sync failed and can be retried: {exc}") from exc
    return GraphSyncResponse(document_id=document_id, graph_sync_status="pending")


@app.delete("/documents/{document_id}", status_code=204)
def delete_document(document_id: UUID, settings: Settings = Depends(get_settings)) -> Response:
    if not delete_document_from_postgres(settings, document_id):
        raise HTTPException(status_code=404, detail=f"Document {document_id} does not exist")
    try:
        DocumentGraphSyncService(settings).delete_graph_document(document_id)
        finish_document_deletion(settings, document_id)
    except Exception as exc:
        record_deletion_error(settings, document_id, str(exc))
        raise HTTPException(status_code=503, detail=f"Document deletion is pending retry: {exc}") from exc
    return Response(status_code=204)


@app.post("/chat", response_model=ChatResult)
def chat(body: ChatRequest, settings: Settings = Depends(get_settings)) -> ChatResult:
    if not body.query.strip():
        raise HTTPException(status_code=422, detail="query must not be blank")
    try:
        return ChatService(settings).chat_once(body.query, body.filters, str(body.thread_id or uuid4()))
    except LLMRateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Chat failed: {type(exc).__name__}: {exc}") from exc


@app.get("/chat/{thread_id}")
def get_chat(thread_id: UUID, settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    try:
        messages = ChatService(settings).conversation_messages(str(thread_id))
        return {"thread_id": str(thread_id), "messages": messages}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Chat history failed: {type(exc).__name__}: {exc}") from exc


@app.get("/memory", response_model=list[MemoryItem])
def list_memory(settings: Settings = Depends(get_settings)) -> list[MemoryItem]:
    schema = settings.postgres_schema
    with postgres_connection(settings) as connection:
        cursor = connection.execute(
            f'''SELECT id,content,category,source_chunk_ids,is_active,created_at,updated_at
                FROM "{schema}".memory_items ORDER BY updated_at DESC,id'''
        )
        names = [column.name for column in cursor.description]
        return [MemoryItem.model_validate(dict(zip(names, row, strict=True))) for row in cursor.fetchall()]


@app.patch("/memory/{memory_id}", response_model=MemoryItem)
def edit_memory(memory_id: UUID, body: MemoryPatch, settings: Settings = Depends(get_settings)) -> MemoryItem:
    if not body.model_fields_set:
        raise HTTPException(status_code=422, detail="At least one memory field is required")
    if body.content is not None and not body.content.strip():
        raise HTTPException(status_code=422, detail="Memory content must not be blank")
    if body.category is not None and body.category not in load_ontology().memory_categories:
        raise HTTPException(status_code=422, detail="Memory category is not configured in ontology.yaml")
    schema = settings.postgres_schema
    with postgres_connection(settings) as connection:
        cursor = connection.execute(
            f'''UPDATE "{schema}".memory_items
                SET content=COALESCE(%s,content),category=COALESCE(%s,category),
                    is_active=COALESCE(%s,is_active),updated_at=now()
                WHERE id=%s RETURNING id,content,category,source_chunk_ids,is_active,created_at,updated_at''',
            (body.content.strip() if body.content is not None else None, body.category, body.is_active, str(memory_id)),
        )
        row = cursor.fetchone()
        names = [column.name for column in cursor.description]
    if row is None:
        raise HTTPException(status_code=404, detail=f"Memory item {memory_id} does not exist")
    return MemoryItem.model_validate(dict(zip(names, row, strict=True)))


@app.delete("/memory/{memory_id}", status_code=204)
def delete_memory(memory_id: UUID, settings: Settings = Depends(get_settings)) -> Response:
    schema = settings.postgres_schema
    with postgres_connection(settings) as connection:
        row = connection.execute(
            f'''UPDATE "{schema}".memory_items SET is_active=false,updated_at=now()
                WHERE id=%s RETURNING id''', (str(memory_id),)
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Memory item {memory_id} does not exist")
    return Response(status_code=204)


@app.post("/memory/consolidate")
def consolidate_memory(body: ConsolidateRequest, settings: Settings = Depends(get_settings)) -> dict[str, int]:
    try:
        return MemoryService(settings).consolidate(body.document_id)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Memory consolidation failed: {type(exc).__name__}: {exc}") from exc


@app.get("/graph")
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
        raise HTTPException(status_code=503, detail=f"Graph retrieval failed: {type(exc).__name__}: {exc}") from exc


@app.get("/ontology")
def ontology_view(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    return workspace_ontology(settings).model_dump()


@app.get("/graph/reviews")
def graph_reviews(settings: Settings = Depends(get_settings)) -> list[dict]:
    return pending_relation_reviews(settings)


@app.patch("/graph/entities/{entity_id}")
def patch_graph_entity(entity_id: str, body: GraphEntityEdit,
                       settings: Settings = Depends(get_settings)) -> dict[str, str]:
    try:
        changed = edit_graph_entity(settings, entity_id, body.name, body.entity_type)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not changed:
        raise HTTPException(status_code=404, detail="Entity was not found in this workspace.")
    return {"entity_id": entity_id, "name": body.name.strip(), "entity_type": body.entity_type}


@app.post("/graph/relations")
def post_graph_relation(body: GraphRelationEdit, settings: Settings = Depends(get_settings)) -> dict[str, str]:
    try:
        manual_id = add_graph_relation(settings, body.source_entity_id, body.target_entity_id,
                                       body.relation_type, body.quote)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"manual_id": manual_id}


@app.delete("/graph/relations")
def remove_graph_relation(body: GraphRelationEdit, settings: Settings = Depends(get_settings)) -> dict[str, int]:
    try:
        deleted = delete_graph_relation(settings, body.source_entity_id, body.target_entity_id,
                                        body.relation_type)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"deleted": deleted}


@app.patch("/graph/reviews/{assertion_id}")
def decide_graph_review(assertion_id: UUID, body: RelationReviewRequest,
                        settings: Settings = Depends(get_settings)) -> dict[str, str]:
    try:
        changed = review_relation(
            settings, assertion_id, body.status, body.valid_from, body.valid_to,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not changed:
        raise HTTPException(status_code=404, detail="Pending relation review does not exist")
    return {"id": str(assertion_id), "status": body.status}
