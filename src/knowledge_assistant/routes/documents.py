from datetime import date
from uuid import UUID

from fastapi import (
    APIRouter,
    Body,
    Depends,
    File,
    Form,
    HTTPException,
    Response,
    UploadFile,
)
from psycopg import Error as PsycopgError
from starlette.concurrency import run_in_threadpool

from knowledge_assistant.config import Settings
from knowledge_assistant.repositories import documents
from knowledge_assistant.routes.dependencies import get_settings
from knowledge_assistant.schemas.documents import (
    DocumentSummary,
    GraphSyncResponse,
    IngestResponse,
    TextIngestRequest,
)
from knowledge_assistant.services import documents as service
from knowledge_assistant.services.graph_jobs import enqueue_graph_sync
from knowledge_assistant.services.ingestion import safe_filename
from knowledge_assistant.services.originals import read_original

router = APIRouter()


@router.post("/documents", response_model=IngestResponse)
async def upload_document(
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
        result = await run_in_threadpool(
            service.ingest,
            settings,
            content,
            filename,
            title=document_title,
            doc_type=doc_type,
            tags=tags or [],
            document_date=document_date,
            narrator=narrator,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except PsycopgError as exc:
        raise HTTPException(status_code=503, detail=f"Postgres ingestion failed: {exc}") from exc
    response.status_code = 200 if result.duplicate else 201
    return result


@router.post("/documents/text", response_model=IngestResponse)
def ingest_text(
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
        result = service.ingest(
            settings,
            content,
            filename,
            title=title,
            doc_type=body.doc_type.strip() or "notes",
            tags=body.tags,
            document_date=body.document_date,
            narrator=body.narrator,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except PsycopgError as exc:
        raise HTTPException(status_code=503, detail=f"Postgres ingestion failed: {exc}") from exc
    response.status_code = 200 if result.duplicate else 201
    return result


@router.get("/documents", response_model=list[DocumentSummary])
def list_documents(settings: Settings = Depends(get_settings)) -> list[DocumentSummary]:
    return [DocumentSummary.model_validate(row) for row in documents.list_documents(settings)]


@router.post("/documents/{document_id}/retry-sync", response_model=GraphSyncResponse)
def retry_document_sync(
    document_id: UUID,
    narrator: str | None = Body(None, embed=True, max_length=100),
    settings: Settings = Depends(get_settings),
) -> GraphSyncResponse:
    try:
        enqueue_graph_sync(settings, document_id, narrator)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail=f"Graph sync failed and can be retried: {exc}"
        ) from exc
    return GraphSyncResponse(document_id=document_id, graph_sync_status="pending")


@router.get("/documents/{document_id}/original", response_class=Response)
def download_original(document_id: UUID, settings: Settings = Depends(get_settings)) -> Response:
    try:
        content = read_original(settings, document_id)
    except Exception as exc:
        raise HTTPException(503, "Original file temporarily unavailable") from exc
    if content is None:
        raise HTTPException(404, "Original file unavailable")
    return Response(
        content,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{document_id}"',
            "Cache-Control": "private, no-store",
        },
    )


@router.delete("/documents/{document_id}", status_code=204)
def delete_document(document_id: UUID, settings: Settings = Depends(get_settings)) -> Response:
    try:
        deleted = service.delete(settings, document_id)
    except Exception as exc:
        raise HTTPException(503, detail=f"Document deletion is pending retry: {exc}") from exc
    if not deleted:
        raise HTTPException(404, detail=f"Document {document_id} does not exist")
    return Response(status_code=204)
