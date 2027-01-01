from __future__ import annotations

import json
from datetime import date
from typing import Any, TypedDict
from uuid import UUID

import numpy as np
from langgraph.graph import END, START, StateGraph
from neo4j import GraphDatabase
from pydantic import BaseModel, ConfigDict, Field

from knowledge_assistant.config import PROJECT_ROOT, Settings
from knowledge_assistant.database import postgres_connection
from knowledge_assistant.integrations.llm import structured_chat
from knowledge_assistant.integrations.llm_errors import invoke_with_retry
from knowledge_assistant.schemas.retrieval import RetrievalFilters, RetrievalResponse
from knowledge_assistant.services.retrieval import RetrievalService


class SuggestedFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doc_types: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    date_from: date | None = None
    date_to: date | None = None
    entities: list[str] = Field(default_factory=list)


class ContextCritique(BaseModel):
    model_config = ConfigDict(extra="forbid")

    supporting_indices: list[int] = Field(default_factory=list)
    sufficient: bool
    missing_information: list[str] = Field(default_factory=list)
    suggested_filters: SuggestedFilters = Field(default_factory=SuggestedFilters)
    reformulated_query: str | None = None


class CritiqueState(TypedDict, total=False):
    original_query: str
    partial_chunks: list[Any]
    previous_ids: set[UUID]
    query: str
    filters: RetrievalFilters
    retrieval: RetrievalResponse
    survivors: list[Any]
    similarity_stats: dict[str, float | int]
    gate_passed: bool
    critique: ContextCritique
    iteration: int
    trace: list[dict[str, Any]]
    insufficient_context: bool


class CritiqueResult(BaseModel):
    query: str
    filters: RetrievalFilters
    chunks: list[Any]
    critique_trace: list[dict[str, Any]]
    insufficient_context: bool


class CritiqueService:
    def __init__(self, settings: Settings, retrieval: RetrievalService | None = None):
        self.settings = settings
        self.retrieval = retrieval or RetrievalService(settings)
        self.chat = self._make_chat_model()
        self.workflow = self._compile_workflow()

    def _compile_workflow(self):
        graph = StateGraph(CritiqueState)
        graph.add_node("retrieve", self._retrieve)
        graph.add_node("gate", self._gate)
        graph.add_node("critique", self._critique)
        graph.add_edge(START, "retrieve")
        graph.add_edge("retrieve", "gate")
        graph.add_edge("gate", "critique")
        graph.add_conditional_edges("critique", self._route, {"retrieve": "retrieve", "done": END})
        return graph.compile()

    def _make_chat_model(self):
        return structured_chat(self.settings, ContextCritique)

    def _retrieve(self, state: CritiqueState) -> dict[str, Any]:
        result = self.retrieval.retrieve(state["query"], state.get("filters", RetrievalFilters()))
        return {"retrieval": result}

    def _gate(self, state: CritiqueState) -> dict[str, Any]:
        chunks = state["retrieval"].results
        similarities = {
            chunk.chunk_id: chunk.query_similarity_score
            for chunk in chunks
            if chunk.query_similarity_score is not None
        }
        survivors, stats, passed = self._apply_similarity_gate(chunks, similarities)
        return {"survivors": survivors, "similarity_stats": stats, "gate_passed": passed}

    def _apply_similarity_gate(self, chunks: list[Any], similarities: dict[UUID, float]):
        survivors = [chunk for chunk in chunks if similarities.get(chunk.chunk_id, -1.0) >= self.settings.similarity_chunk_threshold]
        sorted_scores = sorted((similarities[chunk.chunk_id] for chunk in survivors), reverse=True)
        top_scores = sorted_scores[: self.settings.similarity_aggregate_top_k]
        if self.settings.similarity_aggregate_method == "mean_top_k":
            aggregate = float(np.mean(top_scores)) if top_scores else 0.0
        else:
            raise ValueError(f"Unsupported SIMILARITY_AGGREGATE_METHOD: {self.settings.similarity_aggregate_method}")
        stats: dict[str, float | int] = {
            "candidate_count": len(chunks),
            "survivor_count": len(survivors),
            "minimum_similarity": min(similarities.values()) if similarities else 0.0,
            "maximum_similarity": max(similarities.values()) if similarities else 0.0,
            "aggregate_similarity": aggregate,
        }
        passed = len(survivors) >= self.settings.minimum_chunk_count and aggregate >= self.settings.similarity_aggregate_threshold
        return survivors, stats, passed

    def _available_filter_values(self) -> tuple[set[str], set[str], set[date], set[str]]:
        schema = self.settings.postgres_schema
        with postgres_connection(self.settings) as connection:
            doc_types = {
                row[0] for row in connection.execute(
                    f'SELECT DISTINCT doc_type FROM "{schema}".documents WHERE graph_sync_status=\'synced\''
                ).fetchall()
            }
            tags = {
                row[0] for row in connection.execute(
                    f"""SELECT DISTINCT jsonb_array_elements_text(COALESCE(metadata->'tags','[]'::jsonb))
                        FROM \"{schema}\".documents WHERE graph_sync_status='synced'"""
                ).fetchall()
            }
            dates = {
                row[0] for row in connection.execute(
                    f"""SELECT DISTINCT NULLIF(metadata->>'document_date','')::date
                        FROM \"{schema}\".documents WHERE graph_sync_status='synced'
                          AND NULLIF(metadata->>'document_date','') IS NOT NULL"""
                ).fetchall()
            }
        with GraphDatabase.driver(
            self.settings.neo4j_uri,
            auth=(self.settings.neo4j_user, self.settings.neo4j_password),
            connection_timeout=self.settings.health_timeout_seconds,
        ) as driver:
            with driver.session() as session:
                entities = {record["name"] for record in session.run("MATCH (e:Entity) WHERE coalesce(e.owner,'legacy')=$owner RETURN DISTINCT e.canonical_name AS name", owner=self.settings.owner)}
        return doc_types, tags, dates, entities

    def _validated_filters(self, current: RetrievalFilters, suggested: SuggestedFilters) -> tuple[RetrievalFilters, list[str]]:
        doc_types, tags, dates, entities = self._available_filter_values()
        accepted_types = [item for item in suggested.doc_types if item in doc_types]
        accepted_tags = [item for item in suggested.tags if item in tags]
        accepted_entities = [item for item in suggested.entities if item in entities]
        valid_from = suggested.date_from if suggested.date_from in dates else None
        valid_to = suggested.date_to if suggested.date_to in dates else None
        applied: dict[str, list[str]] = {"doc_types": [], "tags": [], "entities": []}
        next_types = sorted(set(current.doc_types) & set(accepted_types)) if current.doc_types and accepted_types else current.doc_types or accepted_types
        next_tags = sorted(set(current.tags) & set(accepted_tags)) if current.tags and accepted_tags else current.tags or accepted_tags
        next_from = max(value for value in (current.date_from, valid_from) if value) if current.date_from or valid_from else None
        next_to = min(value for value in (current.date_to, valid_to) if value) if current.date_to or valid_to else None
        if next_from and next_to and next_from > next_to:
            next_from, next_to = current.date_from, current.date_to
        applied["doc_types"] = list(next_types)
        applied["tags"] = list(next_tags)
        applied["entities"] = accepted_entities
        return RetrievalFilters(
            doc_types=list(next_types),
            tags=list(next_tags),
            date_from=next_from,
            date_to=next_to,
            document_ids=current.document_ids,
        ), applied

    def _critique(self, state: CritiqueState) -> dict[str, Any]:
        iteration = state.get("iteration", 0) + 1
        survivors = state["survivors"]
        candidates = survivors if state["gate_passed"] else state["retrieval"].results
        context = [
            {
                "number": index,
                "chunk_id": str(chunk.chunk_id),
                "title": chunk.title,
                "page": chunk.page,
                "heading": chunk.heading,
                "text": chunk.text,
                "narrator": chunk.metadata.get("narrator"),
                "memory_hints": chunk.metadata.get("memory_hints", []),
            }
            for index, chunk in enumerate(candidates)
        ]
        template = (PROJECT_ROOT / "prompts" / "critique.txt").read_text(encoding="utf-8")
        prompt = template.format(query=state["original_query"], context=json.dumps(context, ensure_ascii=False))
        result = invoke_with_retry(
            "Context critique",
            lambda: ContextCritique.model_validate(self.chat.invoke(prompt)),
            self.settings.llm_retry_count,
            fail_fast_on_quota=True,
        )
        if not state["gate_passed"]:
            result.sufficient = False
        filters = state.get("filters", RetrievalFilters())
        if result.suggested_filters.model_dump(exclude_defaults=True):
            filters, applied = self._validated_filters(filters, result.suggested_filters)
        else:
            applied = {"doc_types": [], "tags": [], "entities": []}
        partial = {chunk.chunk_id: chunk for chunk in state.get("partial_chunks", [])}
        supported = set(result.supporting_indices)
        for index, chunk in enumerate(candidates):
            if index in supported:
                partial[chunk.chunk_id] = chunk
        trace = list(state.get("trace", []))
        trace.append({
            "partial_source_count": len(partial),
            "iteration": iteration,
            "similarity": state["similarity_stats"],
            "gate_passed": state["gate_passed"],
            "sufficient": result.sufficient,
            "missing_information": result.missing_information,
            "applied_filters": applied,
        })
        at_cap = iteration >= self.settings.critique_max_iterations
        updates: dict[str, Any] = {
            "previous_ids": {chunk.chunk_id for chunk in candidates},
            "partial_chunks": list(partial.values())[: self.settings.rerank_top_n],
            "critique": result,
            "iteration": iteration,
            "trace": trace,
            "filters": filters,
            "insufficient_context": at_cap and (not state["gate_passed"] or not result.sufficient),
        }
        if result.reformulated_query:
            updates["query"] = result.reformulated_query
        elif applied["entities"]:
            updates["query"] = state["query"] + " " + " ".join(applied["entities"])
        if (
            not result.sufficient
            and updates["previous_ids"] == state.get("previous_ids")
            and updates.get("query", state["query"]) == state["query"]
            and filters == state["filters"]
        ):
            updates["insufficient_context"] = True
            trace[-1]["stop_reason"] = "repeated_evidence"
        return updates

    def _route(self, state: CritiqueState) -> str:
        if state.get("insufficient_context"):
            return "done"
        if state["gate_passed"] and state["critique"].sufficient:
            return "done"
        if state["iteration"] >= self.settings.critique_max_iterations:
            return "done"
        return "retrieve"

    def run(self, query: str, filters: RetrievalFilters | None = None) -> CritiqueResult:
        result = self.workflow.invoke(
            {"original_query": query, "query": query, "filters": filters or RetrievalFilters(), "iteration": 0, "trace": []},
            config={"recursion_limit": self.settings.langgraph_recursion_limit},
        )
        return CritiqueResult(
            query=result["query"],
            filters=result["filters"],
            chunks=result["partial_chunks"] if result["insufficient_context"] else result["survivors"],
            critique_trace=result["trace"],
            insufficient_context=result["insufficient_context"],
        )
