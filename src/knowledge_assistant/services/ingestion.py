from __future__ import annotations

import hashlib
import tempfile
import threading
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

import yaml
from langchain_community.document_loaders import PyMuPDFLoader, TextLoader
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter
from pgvector.psycopg import register_vector
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field
from transformers import AutoTokenizer

from knowledge_assistant.config import PROJECT_ROOT, Settings
from knowledge_assistant.database import postgres_connection
from knowledge_assistant.services.originals import stage_original


ALLOWED_EXTENSIONS = {".md", ".txt", ".pdf"}


class HeaderLevel(BaseModel):
    marker: str = Field(min_length=1)
    metadata_key: str = Field(min_length=1)


class ChunkingConfig(BaseModel):
    markdown_headers: list[HeaderLevel]


@dataclass(frozen=True)
class PreparedChunk:
    ordinal: int
    text: str
    page: int | None
    heading: str | None
    token_count: int
    embedding: list[float]


class BGEEmbeddings(Embeddings):
    """LangChain embeddings adapter with query-only BGE prefix and runtime checks."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.huggingface, self._model_lock = _embedding_model(
            settings.embedding_model, settings.embedding_batch_size
        )
        self.dimension = self.huggingface._client.get_embedding_dimension()
        if self.dimension is None:
            raise RuntimeError("The configured embedding model did not expose its embedding dimension")
        if self.dimension != settings.embedding_dimension:
            raise ValueError(
                f"Embedding model dimension {self.dimension} does not match configured database dimension "
                f"{settings.embedding_dimension}"
            )
        self.tokenizer = self.huggingface._client.tokenizer
        self.max_sequence_length = self.huggingface._client.max_seq_length
        if settings.chunk_size_tokens > self.max_sequence_length:
            raise ValueError(
                f"CHUNK_SIZE_TOKENS={settings.chunk_size_tokens} exceeds model max sequence length "
                f"{self.max_sequence_length}"
            )
        if settings.chunk_overlap_tokens >= settings.chunk_size_tokens:
            raise ValueError("CHUNK_OVERLAP_TOKENS must be less than CHUNK_SIZE_TOKENS")

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        with self._model_lock:
            return self.huggingface.embed_documents(texts)

    def embed_query(self, text: str) -> list[float]:
        with self._model_lock:
            return self.huggingface.embed_query(self.settings.bge_query_prefix + text)


@lru_cache(maxsize=4)
def _embedding_model(model_name: str, batch_size: int) -> tuple[HuggingFaceEmbeddings, threading.RLock]:
    model = HuggingFaceEmbeddings(
        model_name=model_name,
        encode_kwargs={"normalize_embeddings": True, "batch_size": batch_size},
    )
    return model, threading.RLock()


def clean_text(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def safe_filename(filename: str) -> str:
    return filename.replace("\\", "/").rsplit("/", 1)[-1]


def load_chunking_config() -> ChunkingConfig:
    path = PROJECT_ROOT / "config" / "chunking.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return ChunkingConfig.model_validate(raw)


def parse_uploaded_file(content: bytes, filename: str) -> list[Document]:
    normalized_name = safe_filename(filename)
    suffix = Path(normalized_name).suffix.casefold()
    if suffix not in ALLOWED_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_EXTENSIONS))
        raise ValueError(f"Unsupported file type {suffix or '(no extension)'!r}; supported types: {allowed}")
    with tempfile.TemporaryDirectory(prefix="knowledge-assistant-") as directory:
        path = Path(directory) / f"upload{suffix}"
        path.write_bytes(content)
        if suffix == ".pdf":
            loaded = PyMuPDFLoader(str(path), mode="page").load()
        else:
            loaded = TextLoader(str(path), encoding="utf-8").load()
    documents = []
    for document in loaded:
        text = clean_text(document.page_content)
        if text:
            documents.append(Document(page_content=text, metadata=dict(document.metadata)))
    if not documents:
        raise ValueError("The uploaded file contains no extractable text")
    return documents


def split_documents(documents: list[Document], embeddings: BGEEmbeddings, settings: Settings) -> list[tuple[str, int | None, str | None, int]]:
    chunking = load_chunking_config()
    headed_documents = []
    markdown_headers = [(header.marker, header.metadata_key) for header in chunking.markdown_headers]
    header_splitter = MarkdownHeaderTextSplitter(headers_to_split_on=markdown_headers)
    for document in documents:
        source = str(document.metadata.get("source", "")).casefold()
        if source.endswith(".md"):
            parts = header_splitter.split_text(document.page_content)
            for part in parts:
                metadata = {**document.metadata, **part.metadata}
                headed_documents.append(Document(page_content=part.page_content, metadata=metadata))
        else:
            headed_documents.append(document)
    token_splitter = RecursiveCharacterTextSplitter.from_huggingface_tokenizer(
        embeddings.tokenizer,
        chunk_size=settings.chunk_size_tokens,
        chunk_overlap=settings.chunk_overlap_tokens,
        add_start_index=True,
    )
    chunks = token_splitter.split_documents(headed_documents)
    prepared = []
    for chunk in chunks:
        text = clean_text(chunk.page_content)
        if not text:
            continue
        page_value = chunk.metadata.get("page")
        page = int(page_value) + 1 if isinstance(page_value, int) else None
        heading_values = [
            str(chunk.metadata[key]).strip()
            for key in (header.metadata_key for header in chunking.markdown_headers)
            if chunk.metadata.get(key)
        ]
        heading = " > ".join(heading_values) or None
        token_count = len(embeddings.tokenizer.encode(text, add_special_tokens=False))
        prepared.append((text, page, heading, token_count))
    if not prepared:
        raise ValueError("The uploaded file produced no non-empty chunks")
    return prepared


def embed_chunks(chunks: list[tuple[str, int | None, str | None, int]], embeddings: BGEEmbeddings, settings: Settings) -> list[PreparedChunk]:
    results = []
    for start in range(0, len(chunks), settings.embedding_batch_size):
        batch = chunks[start : start + settings.embedding_batch_size]
        vectors = embeddings.embed_documents([chunk[0] for chunk in batch])
        if len(vectors) != len(batch):
            raise RuntimeError("Embedding model returned a different number of vectors than input chunks")
        for offset, (chunk, vector) in enumerate(zip(batch, vectors, strict=True)):
            if len(vector) != settings.embedding_dimension:
                raise ValueError(
                    f"Embedding at ordinal {start + offset} has dimension {len(vector)}; "
                    f"configured database dimension is {settings.embedding_dimension}"
                )
            results.append(PreparedChunk(start + offset, chunk[0], chunk[1], chunk[2], chunk[3], vector))
    return results


def persist_document(
    settings: Settings,
    *,
    title: str,
    doc_type: str,
    original_filename: str,
    content_hash: str,
    tags: list[str],
    document_date: date | None,
    chunks: list[PreparedChunk],
    narrator: str | None = None,
    original: bytes | None = None,
) -> tuple[str, bool]:
    schema = settings.postgres_schema
    metadata = {"tags": tags, "document_date": document_date.isoformat() if document_date else None}
    with postgres_connection(settings) as connection:
        register_vector(connection)
        with connection.transaction():
            existing = connection.execute(
                f'SELECT id FROM "{schema}".documents WHERE content_hash = %s',
                (content_hash,),
            ).fetchone()
            if existing is not None:
                stage_original(connection, settings, existing[0], original)
                return str(existing[0]), True
            inserted = connection.execute(
                f"""INSERT INTO \"{schema}\".documents
                    (title, doc_type, original_filename, content_hash, metadata, graph_sync_status)
                    VALUES (%s, %s, %s, %s, %s, 'pending')
                    ON CONFLICT (content_hash) DO NOTHING
                    RETURNING id""",
                (title, doc_type, original_filename, content_hash, Jsonb(metadata)),
            ).fetchone()
            if inserted is None:
                existing = connection.execute(
                    f'SELECT id FROM "{schema}".documents WHERE content_hash = %s',
                    (content_hash,),
                ).fetchone()
                if existing is None:
                    raise RuntimeError("Duplicate content conflict occurred without a matching document row")
                stage_original(connection, settings, existing[0], original)
                return str(existing[0]), True
            document_id = inserted[0]
            stage_original(connection, settings, document_id, original)
            if doc_type.strip().casefold() in {"notes", "note", "journal", "diary"}:
                connection.execute(f'UPDATE "{schema}".documents SET reminder_scan=%s WHERE id=%s',
                                   ("queued", document_id))
            with connection.cursor() as cursor:
                cursor.executemany(
                    f"""INSERT INTO \"{schema}\".chunks
                        (id, document_id, ordinal, text, page, heading, token_count, embedding)
                        VALUES (gen_random_uuid(), %s, %s, %s, %s, %s, %s, %s)""",
                    [
                        (document_id, chunk.ordinal, chunk.text, chunk.page, chunk.heading, chunk.token_count, chunk.embedding)
                        for chunk in chunks
                    ],
                )
            connection.execute(
                f'INSERT INTO "{schema}".graph_sync_jobs(document_id,narrator) VALUES (%s,%s)',
                (document_id, narrator),
            )
            return str(document_id), False


def find_document_by_hash(settings: Settings, content_hash: str) -> str | None:
    schema = settings.postgres_schema
    with postgres_connection(settings) as connection:
        row = connection.execute(
            f'SELECT id FROM "{schema}".documents WHERE content_hash = %s',
            (content_hash,),
        ).fetchone()
    return str(row[0]) if row is not None else None


def ingest_bytes(
    content: bytes,
    filename: str,
    *,
    title: str,
    doc_type: str,
    tags: list[str],
    document_date: date | None,
    settings: Settings,
    narrator: str | None = None,
) -> tuple[str, bool, int]:
    if len(content) > settings.max_upload_bytes:
        raise ValueError(f"File exceeds MAX_UPLOAD_BYTES ({settings.max_upload_bytes})")
    content_hash = hashlib.sha256(content).hexdigest()
    existing_id = find_document_by_hash(settings, content_hash)
    if existing_id is not None:
        if settings.originals_bucket:
            with postgres_connection(settings) as conn:
                stage_original(conn, settings, existing_id, content)
        return existing_id, True, 0
    normalized_filename = safe_filename(filename)
    source_documents = parse_uploaded_file(content, normalized_filename)
    for document in source_documents:
        document.metadata["source"] = normalized_filename
    embedding_service = BGEEmbeddings(settings)
    chunks = split_documents(source_documents, embedding_service, settings)
    prepared_chunks = embed_chunks(chunks, embedding_service, settings)
    document_id, duplicate = persist_document(
        settings,
        title=title,
        doc_type=doc_type,
        original_filename=normalized_filename,
        content_hash=content_hash,
        tags=tags,
        document_date=document_date,
        chunks=prepared_chunks,
        original=content,
        narrator=narrator,
    )
    return document_id, duplicate, 0 if duplicate else len(prepared_chunks)
