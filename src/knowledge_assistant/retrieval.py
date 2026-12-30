from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from typing import Any
from uuid import UUID

from neo4j import GraphDatabase
from pgvector import Vector
from pgvector.psycopg import register_vector
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sentence_transformers import CrossEncoder

from knowledge_assistant.config import Settings
from knowledge_assistant.database import postgres_connection
from knowledge_assistant.extraction import workspace_ontology, normalize_relation_name
from knowledge_assistant.ingestion import BGEEmbeddings


class RetrievalFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doc_types: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    date_from: date | None = None
    date_to: date | None = None
    document_ids: list[UUID] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_date_range(self) -> "RetrievalFilters":
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from must be on or before date_to")
        return self


class RetrievedChunk(BaseModel):
    chunk_id: UUID
    document_id: UUID
    title: str
    doc_type: str
    original_filename: str
    page: int | None
    heading: str | None
    text: str
    metadata: dict[str, Any]
    provenance: list[str]
    semantic_score: float | None
    query_similarity_score: float | None
    lexical_score: float | None
    rrf_score: float
    rerank_score: float


class RetrievalResponse(BaseModel):
    query: str
    results: list[RetrievedChunk]
    branch_counts: dict[str, int]


@dataclass
class Candidate:
    chunk_id: UUID
    document_id: UUID
    title: str
    doc_type: str
    original_filename: str
    page: int | None
    heading: str | None
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)
    provenance: list[str] = field(default_factory=list)
    semantic_score: float | None = None
    query_similarity_score: float | None = None
    lexical_score: float | None = None
    rrf_score: float = 0.0
    rerank_score: float = 0.0


class RetrievalService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.embeddings = BGEEmbeddings(settings)
        self.reranker, self._reranker_lock = _reranker_model(settings.reranker_model)
        self.schema = settings.postgres_schema

    def _filter_sql(self, filters: RetrievalFilters) -> tuple[str, list[Any]]:
        clauses = ["d.graph_sync_status = 'synced'"]
        params: list[Any] = []
        if filters.doc_types:
            clauses.append("d.doc_type = ANY(%s::text[])")
            params.append(filters.doc_types)
        if filters.tags:
            clauses.append("COALESCE(d.metadata->'tags', '[]'::jsonb) ?| %s::text[]")
            params.append(filters.tags)
        if filters.date_from:
            clauses.append("NULLIF(d.metadata->>'document_date', '')::date >= %s::date")
            params.append(filters.date_from)
        if filters.date_to:
            clauses.append("NULLIF(d.metadata->>'document_date', '')::date <= %s::date")
            params.append(filters.date_to)
        if filters.document_ids:
            clauses.append("d.id = ANY(%s::uuid[])")
            params.append([str(value) for value in filters.document_ids])
        return " AND ".join(clauses), params

    def _row_to_candidate(self, row: tuple[Any, ...]) -> Candidate:
        return Candidate(
            chunk_id=row[0],
            document_id=row[1],
            title=row[2],
            doc_type=row[3],
            original_filename=row[4],
            page=row[5],
            heading=row[6],
            text=row[7],
            metadata=row[8] if len(row) > 8 and row[8] else {},
        )

    def _semantic_search(self, query_vector: list[float], filters: RetrievalFilters) -> list[Candidate]:
        where, params = self._filter_sql(filters)
        statement = f"""SELECT c.id, d.id, d.title, d.doc_type, d.original_filename,
                            c.page, c.heading, c.text, c.metadata || jsonb_build_object('narrator',d.metadata->>'narrator'),
                            1 - (c.embedding <=> %s) AS semantic_score
                     FROM \"{self.schema}\".chunks AS c
                     JOIN \"{self.schema}\".documents AS d ON d.id = c.document_id
                     WHERE {where}
                     ORDER BY c.embedding <=> %s
                     LIMIT %s"""
        with postgres_connection(self.settings) as connection:
            register_vector(connection)
            rows = connection.execute(
                statement,
                [Vector(query_vector), *params, Vector(query_vector), self.settings.semantic_candidate_limit],
            ).fetchall()
        candidates = []
        for row in rows:
            candidate = self._row_to_candidate(row[:9])
            candidate.semantic_score = float(row[9])
            candidates.append(candidate)
        return candidates

    def _lexical_search(self, query: str, filters: RetrievalFilters) -> list[Candidate]:
        where, params = self._filter_sql(filters)
        statement = f"""SELECT c.id, d.id, d.title, d.doc_type, d.original_filename,
                            c.page, c.heading, c.text, c.metadata || jsonb_build_object('narrator',d.metadata->>'narrator'),
                            ts_rank_cd(c.tsv, plainto_tsquery(%s, %s)) AS lexical_score
                     FROM \"{self.schema}\".chunks AS c
                     JOIN \"{self.schema}\".documents AS d ON d.id = c.document_id
                     WHERE {where} AND c.tsv @@ plainto_tsquery(%s, %s)
                     ORDER BY lexical_score DESC
                     LIMIT %s"""
        with postgres_connection(self.settings) as connection:
            rows = connection.execute(
                statement,
                [self.settings.text_search_config, query, *params,
                 self.settings.text_search_config, query, self.settings.lexical_candidate_limit],
            ).fetchall()
        candidates = []
        for row in rows:
            candidate = self._row_to_candidate(row[:9])
            candidate.lexical_score = float(row[9])
            candidates.append(candidate)
        return candidates

    def _graph_chunk_ids(self, query: str) -> list[str]:
        terms = sorted({term.casefold() for term in re.findall(r"[\w'-]+", query) if len(term) >= 3})
        relation_types = [normalize_relation_name(value) for value in workspace_ontology(self.settings).relation_types]
        with GraphDatabase.driver(
            self.settings.neo4j_uri,
            auth=(self.settings.neo4j_user, self.settings.neo4j_password),
            connection_timeout=self.settings.health_timeout_seconds,
        ) as driver:
            with driver.session() as session:
                result = session.run(
                    f"""MATCH (seed:Entity)
                        WHERE coalesce(seed.owner,'legacy')=$owner AND (toLower($user_query) CONTAINS toLower(seed.canonical_name)
                           OR any(term IN $terms WHERE toLower(seed.canonical_name) CONTAINS term))
                        MATCH path=(seed)-[rels*0..{self.settings.graph_traversal_depth}]-(neighbor:Entity)
                        WHERE all(n IN nodes(path) WHERE coalesce(n.owner,'legacy')=$owner)
                          AND all(rel IN rels WHERE type(rel) IN $relation_types)
                        MATCH (chunk:Chunk)-[:MENTIONS]->(neighbor)
                        WHERE coalesce(chunk.owner,'legacy')=$owner
                        RETURN DISTINCT chunk.chunk_id AS chunk_id
                        LIMIT $limit""",
                    owner=self.settings.owner, user_query=query,
                    terms=terms,
                    relation_types=relation_types,
                    limit=self.settings.graph_candidate_limit,
                )
                return [record["chunk_id"] for record in result]

    def _fetch_graph_candidates(self, chunk_ids: list[str], filters: RetrievalFilters) -> list[Candidate]:
        if not chunk_ids:
            return []
        where, params = self._filter_sql(filters)
        statement = f"""SELECT c.id, d.id, d.title, d.doc_type, d.original_filename,
                            c.page, c.heading, c.text, c.metadata || jsonb_build_object('narrator',d.metadata->>'narrator')
                     FROM \"{self.schema}\".chunks AS c
                     JOIN \"{self.schema}\".documents AS d ON d.id = c.document_id
                     WHERE c.id = ANY(%s::uuid[]) AND {where}
                     LIMIT %s"""
        with postgres_connection(self.settings) as connection:
            rows = connection.execute(
                statement,
                [chunk_ids, *params, self.settings.graph_candidate_limit],
            ).fetchall()
        return [self._row_to_candidate(row) for row in rows]

    def _attach_query_similarities(self, candidates: list[Candidate], query_vector: list[float]) -> None:
        similarities = {
            candidate.chunk_id: candidate.semantic_score
            for candidate in candidates
            if candidate.semantic_score is not None
        }
        missing = [candidate for candidate in candidates if candidate.chunk_id not in similarities]
        if missing:
            with postgres_connection(self.settings) as connection:
                register_vector(connection)
                rows = connection.execute(
                    f'SELECT id,embedding FROM "{self.schema}".chunks WHERE id=ANY(%s::uuid[])',
                    ([candidate.chunk_id for candidate in missing],),
                ).fetchall()
            for chunk_id, vector in rows:
                values = vector.to_list() if isinstance(vector, Vector) else list(vector)
                similarities[chunk_id] = float(sum(a * b for a, b in zip(query_vector, values, strict=True)))
        for candidate in candidates:
            candidate.query_similarity_score = similarities.get(candidate.chunk_id)

    def _fuse(self, branches: dict[str, list[Candidate]]) -> dict[UUID, Candidate]:
        fused: dict[UUID, Candidate] = {}
        for branch_name, candidates in branches.items():
            for rank, incoming in enumerate(candidates, start=1):
                candidate = fused.get(incoming.chunk_id)
                if candidate is None:
                    candidate = incoming
                    fused[incoming.chunk_id] = candidate
                else:
                    if candidate.semantic_score is None:
                        candidate.semantic_score = incoming.semantic_score
                    if candidate.lexical_score is None:
                        candidate.lexical_score = incoming.lexical_score
                candidate.provenance.append(branch_name)
                candidate.rrf_score += 1 / (self.settings.rrf_constant + rank)
        return fused

    def _memory_candidates(self, query, filters):
        terms = sorted(set(re.findall(r"\w{3,}", query.casefold())))[:40]
        if not terms:
            return []
        where, params = self._filter_sql(filters)
        with postgres_connection(self.settings) as connection:
            rows = connection.execute(f"""
                SELECT DISTINCT c.id FROM "{self.schema}".memory_items m
                JOIN "{self.schema}".chunks c ON c.id=ANY(m.source_chunk_ids)
                JOIN "{self.schema}".documents d ON d.id=c.document_id
                WHERE m.is_active AND {where}
                AND to_tsvector(%s, m.content) @@ to_tsquery(%s, %s)
                LIMIT %s""", (*params, self.settings.text_search_config, self.settings.text_search_config,
                              " | ".join(terms), self.settings.graph_candidate_limit)).fetchall()
        return self._fetch_graph_candidates([str(r[0]) for r in rows], filters)

    def _attach_memories(self, results):
        if not results:
            return
        ids = [c.chunk_id for c in results]
        with postgres_connection(self.settings) as connection:
            rows = connection.execute(f"""
                SELECT source_chunk_ids,content FROM "{self.schema}".memory_items
                WHERE is_active AND source_chunk_ids <@ %s::uuid[]
                ORDER BY updated_at DESC LIMIT 100""", (ids,)).fetchall()
        budget = self.settings.memory_brief_char_budget
        for sources, content in rows:
            if len(content) <= budget and sources:
                chunk = next(c for c in results if c.chunk_id == sources[0])
                chunk.metadata.setdefault("memory_hints", []).append(content)
                budget -= len(content)

    def retrieve(self, query: str, filters: RetrievalFilters | None = None) -> RetrievalResponse:
        normalized_query = " ".join(query.split())
        if not normalized_query:
            raise ValueError("query must contain at least one non-whitespace character")
        selected_filters = filters or RetrievalFilters()
        query_vector = self.embeddings.embed_query(normalized_query)
        semantic = self._semantic_search(query_vector, selected_filters)
        lexical = self._lexical_search(normalized_query, selected_filters)
        graph = self._fetch_graph_candidates(self._graph_chunk_ids(normalized_query), selected_filters)
        branches = {"semantic": semantic, "lexical": lexical, "graph": graph,
                    "memory": self._memory_candidates(normalized_query, selected_filters)}
        fused = self._fuse(branches)
        self._attach_query_similarities(list(fused.values()), query_vector)
        ordered = sorted(fused.values(), key=lambda item: item.rrf_score, reverse=True)
        rerank_pool = ordered[: self.settings.rerank_candidate_limit]
        with self._reranker_lock:
            scores = self.reranker.predict(
                [(normalized_query, (candidate.metadata.get("narrator") or "") + " " + candidate.text)
                 for candidate in rerank_pool],
                batch_size=self.settings.embedding_batch_size,
                show_progress_bar=False,
            )
        for candidate, score in zip(rerank_pool, scores, strict=True):
            candidate.rerank_score = float(score)
        reranked = sorted(rerank_pool, key=lambda item: item.rerank_score, reverse=True)
        results = [
            RetrievedChunk(
                chunk_id=candidate.chunk_id,
                document_id=candidate.document_id,
                title=candidate.title,
                doc_type=candidate.doc_type,
                original_filename=candidate.original_filename,
                page=candidate.page,
                heading=candidate.heading,
                text=candidate.text,
                metadata=candidate.metadata,
                provenance=candidate.provenance,
                semantic_score=candidate.semantic_score,
                query_similarity_score=candidate.query_similarity_score,
                lexical_score=candidate.lexical_score,
                rrf_score=candidate.rrf_score,
                rerank_score=candidate.rerank_score,
            )
            for candidate in reranked[: self.settings.rerank_top_n]
        ]
        self._attach_memories(results)
        return RetrievalResponse(
            query=normalized_query,
            results=results,
            branch_counts={name: len(candidates) for name, candidates in branches.items()},
        )


@lru_cache(maxsize=4)
def _reranker_model(model_name: str) -> tuple[CrossEncoder, threading.RLock]:
    model = CrossEncoder(model_name, device="cpu", local_files_only=True, max_length=512)
    return model, threading.RLock()
