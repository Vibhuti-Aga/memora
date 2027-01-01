from __future__ import annotations

import hashlib
import json
import operator
import logging
import re
from knowledge_assistant.services.identity import FIRST_PERSON, narrator_for, resolve_facts
from knowledge_assistant.services.memory import MemoryService
from typing import Annotated, Any, TypedDict
from uuid import UUID

from langchain_neo4j import Neo4jGraph
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from knowledge_assistant.integrations.llm import structured_chat
from knowledge_assistant.config import PROJECT_ROOT, Settings
from knowledge_assistant.database import postgres_connection
from knowledge_assistant.services.extraction import (
    ExtractionResult,
    Ontology,
    RelationFact,
    classify_temporal_status,
    requires_review,
    shares_proposed_change,
    EntityFact,
    workspace_ontology,
    normalize_entity_identity,
    register_entity_type,
    normalize_relation_name,
    workspace_relation,
)
from knowledge_assistant.integrations.llm_errors import invoke_with_retry


NON_ENTITY_CAPITALIZED_WORDS = {
    "after", "also", "although", "but", "following", "however", "meanwhile", "months",
    "one", "then", "there", "when", "while", "january", "february", "march", "april",
    "may", "june", "july", "august", "september", "october", "november", "december",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "the", "she", "his", "her", "our", "they", "this",
}


class SyncState(TypedDict, total=False):
    document_id: str
    document: dict[str, Any]
    chunks: list[dict[str, Any]]
    entities: list[dict[str, str]]
    mentions: list[dict[str, str]]
    relations: list[dict[str, str]]
    assertions: list[dict[str, Any]]
    review_relations: list[dict[str, Any]]
    stats: dict[str, int]
    graph_written: bool
    narrator: str | None
    narrator_fallback: bool
    prompt_context: str
    ontology: Ontology
    existing_entities: list[dict[str, str]]
    extractions: Annotated[list[ExtractionResult], operator.add]
    extraction: ExtractionResult
    verification: "ExtractionVerification"
    entity_aliases: list[dict[str, str]]
    review_failed: int
    reviewed: int


class EntityResolution(BaseModel):
    mention: str
    canonical_name: str
    entity_type: str
    evidence_quote: str
    confidence: float = Field(ge=0, le=1)
    refine_entity_id: str | None = None


class ExtractionVerification(BaseModel):
    missing_entities: list[EntityFact] = Field(default_factory=list)
    entity_resolutions: list[EntityResolution] = Field(default_factory=list)
    missing_relations: list[RelationFact] = Field(default_factory=list)


class DocumentGraphSyncService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.graph = Neo4jGraph(
            url=settings.neo4j_uri,
            username=settings.neo4j_user,
            password=settings.neo4j_password,
            refresh_schema=False,
        )
        self.chat = structured_chat(settings, ExtractionResult)
        verifier_settings = settings.model_copy(update={"llm_provider": settings.verifier_provider})
        if settings.verifier_provider == settings.llm_provider and settings.verifier_model == settings.llm_model:
            raise ValueError("VERIFIER_MODEL must differ from LLM_MODEL")
        self.verifier = structured_chat(verifier_settings, ExtractionVerification, model_name=settings.verifier_model)
        workflow = StateGraph(SyncState)
        for name, handler in [
            ("load_memory", self._prepare),
            ("extract_chunk", self._extract_chunk_node),
            ("critique_extraction", self._review),
            ("verify_extraction", self._verify_extraction),
            ("resolve_and_validate", self._extract_node),
            ("write_graph", self._write_graph_node),
            ("consolidate_memory", self._consolidate),
        ]:
            workflow.add_node(name, handler)
        workflow.add_edge(START, "load_memory")
        workflow.add_conditional_edges("load_memory", self._dispatch_chunks)
        workflow.add_edge("extract_chunk", "critique_extraction")
        workflow.add_edge("critique_extraction", "verify_extraction")
        workflow.add_edge("verify_extraction", "resolve_and_validate")
        workflow.add_edge("resolve_and_validate", "write_graph")
        workflow.add_edge("write_graph", "consolidate_memory")
        workflow.add_edge("consolidate_memory", END)
        self.workflow = workflow.compile()

    def sync_document(self, document_id: UUID | str, narrator: str | None = None) -> dict[str, int]:
        normalized_id = str(document_id)
        if narrator:
            document, chunks = self._load_document(normalized_id)
            existing = document["metadata"].get("narrator")
            narrator = narrator_for(chunks, narrator)
            if existing and not document["metadata"].get("narrator_fallback") and existing.casefold() != narrator.casefold():
                raise ValueError("This document already has a different narrator.")
        self._set_pending(normalized_id, narrator)
        try:
            result = self.workflow.invoke({"document_id": normalized_id, "narrator": narrator})
            stats = result["stats"]
            self._set_status(normalized_id, "synced", None, stats)
            return stats
        except Exception as exc:
            self._set_status(normalized_id, "failed", str(exc), {})
            raise

    def _set_pending(self, document_id: str, narrator: str | None = None) -> None:
        schema = self.settings.postgres_schema
        with postgres_connection(self.settings) as connection:
            with connection.transaction():
                row = connection.execute(
                    f"""UPDATE \"{schema}\".documents
                        SET graph_sync_status = 'pending', graph_sync_error = NULL,
                            metadata = metadata || %s
                        WHERE id = %s AND graph_sync_status <> 'deleting'
                        AND (%s::text IS NULL OR metadata->>'narrator' IS NULL
                             OR metadata->>'narrator_fallback'='true' OR lower(metadata->>'narrator')=lower(%s::text))
                        RETURNING id""",
                    (Jsonb({"narrator": narrator, "narrator_fallback": False} if narrator else {}), document_id, narrator, narrator),
                ).fetchone()
                if row is None:
                    exists = connection.execute(
                        f'SELECT graph_sync_status FROM "{schema}".documents WHERE id = %s',
                        (document_id,),
                    ).fetchone()
                    if exists is None:
                        raise LookupError(f"Document {document_id} does not exist")
                    raise ValueError(f"Document {document_id} is deleting or has a conflicting narrator")

    def _set_status(self, document_id: str, status: str, error: str | None, stats: dict[str, int]) -> None:
        schema = self.settings.postgres_schema
        with postgres_connection(self.settings) as connection:
            row = connection.execute(
                f"""UPDATE \"{schema}\".documents
                    SET graph_sync_status = %s,
                        graph_synced_at = CASE WHEN %s = 'synced' THEN now() ELSE NULL END,
                        graph_sync_error = %s,
                        metadata = COALESCE(metadata, '{{}}'::jsonb) || %s
                    WHERE id = %s
                    RETURNING id""",
                (status, status, error, Jsonb({"graph_extraction": stats}), document_id),
            ).fetchone()
        if row is None:
            raise LookupError(f"Document {document_id} disappeared while setting graph sync status")

    def _load_document(self, document_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        schema = self.settings.postgres_schema
        with postgres_connection(self.settings) as connection:
            document = connection.execute(
                f"SELECT id, title, doc_type, metadata FROM \"{schema}\".documents WHERE id = %s",
                (document_id,),
            ).fetchone()
            if document is None:
                raise LookupError(f"Document {document_id} does not exist")
            rows = connection.execute(
                f"""SELECT id, ordinal, text, page, heading
                    FROM \"{schema}\".chunks WHERE document_id = %s ORDER BY ordinal""",
                (document_id,),
            ).fetchall()
        chunks = [
            {
                "chunk_id": str(row[0]),
                "ordinal": row[1],
                "text": row[2],
                "page": row[3],
                "heading": row[4],
            }
            for row in rows
        ]
        if not chunks:
            raise ValueError(f"Document {document_id} has no chunks to extract")
        return {"doc_id": str(document[0]), "title": document[1], "doc_type": document[2],
                "metadata": dict(document[3] or {})}, chunks

    def _extract(self, text: str, ontology: Ontology,
                 existing_entities: list[dict[str, str]] | None = None) -> ExtractionResult:
        prompt_path = PROJECT_ROOT / "prompts" / "extract_graph.txt"
        with open(prompt_path, encoding="utf-8") as prompt_file:
            prompt_template = prompt_file.read()
        existing_entity_types = {
            entity_type: ontology.entity_type_descriptions.get(entity_type, "")
            for entity_type in ontology.entity_types
        }
        existing_relations = {
            relation: ontology.relation_descriptions.get(relation, "")
            for relation in ontology.relation_types
        }
        rules = (PROJECT_ROOT / "prompts/graph_rules.txt").read_text(encoding="utf-8")
        prompt = rules + "\n" + prompt_template.format(
            entity_type_descriptions=json.dumps(existing_entity_types, ensure_ascii=False),
            relation_types=json.dumps(existing_relations, ensure_ascii=False),
            existing_entities=json.dumps(existing_entities or [], ensure_ascii=False),
            chunk_text=text,
        )
        return invoke_with_retry(
            "Structured graph extraction",
            lambda: ExtractionResult.model_validate(self.chat.invoke(prompt)),
            self.settings.llm_retry_count,
        )

    def _prepare(self, state):
        document, chunks = self._load_document(state["document_id"])
        metadata = document["metadata"]
        saved = None if metadata.get("narrator_fallback") else metadata.get("narrator")
        narrator = narrator_for(chunks, state.get("narrator") or saved)
        if narrator is None and not metadata.get("narrator_fallback"):
            narrator = self.settings.display_name
        if narrator is None:
            schema = self.settings.postgres_schema
            with postgres_connection(self.settings) as connection:
                prior = connection.execute(
                    f'''SELECT d.metadata->>'narrator',c.text
                        FROM "{schema}".documents d JOIN "{schema}".chunks c ON c.document_id=d.id
                        WHERE d.id<>%s AND d.graph_sync_status='synced'
                        AND d.metadata->>'narrator_fallback' IS DISTINCT FROM 'true'
                        ORDER BY d.created_at DESC LIMIT 100''',
                    (document["doc_id"],),
                ).fetchall()
            saved_narrators = {name.strip() for name, _ in prior if name and name.strip()}
            if len(saved_narrators) == 1:
                narrator = next(iter(saved_narrators))
            elif not saved_narrators:
                narrator = narrator_for([{"text": text} for _, text in prior])
        fallback = narrator is None and bool(self.settings.username)
        if fallback:
            narrator = self.settings.username
        memory_service = MemoryService(self.settings)
        hints = {"memory": []} if narrator else memory_service.workspace_context()
        if narrator:
            hints["narrator_memory"] = memory_service.narrator_context(narrator).get("memory", [])
            hints["relationships"] = self.graph.query(
                "MATCH (p:Entity)-[r]->(t:Entity) WHERE coalesce(p.owner,'legacy')=$owner AND p.type='Person' "
                "AND toLower(p.canonical_name)=toLower($name) "
                "RETURN type(r) AS relation,t.entity_id AS target_id,t.canonical_name AS target,r.temporal_status AS status LIMIT 12",
                {"name": narrator, "owner": self.settings.owner})
        memory_budget = self.settings.memory_brief_char_budget
        bounded_memory = []
        for item in [*hints.get("memory", []), *hints.get("narrator_memory", [])]:
            remaining = memory_budget - sum(len(value) for value in bounded_memory)
            if remaining <= 0:
                break
            clipped = item[:remaining]
            if clipped:
                bounded_memory.append(clipped)
        hints["memory"] = bounded_memory
        hints.pop("narrator_memory", None)
        existing_entities = self.graph.query(
            "MATCH (e:Entity) WHERE coalesce(e.owner,'legacy')=$owner "
            "RETURN DISTINCT e.entity_id AS entity_id,e.canonical_name AS canonical_name,e.type AS type, e.previous_name IS NOT NULL AS refined "
            "ORDER BY canonical_name LIMIT 150",
            {"owner": self.settings.owner},
        )
        entity_budget = 6000
        bounded_entities = []
        for entity in existing_entities:
            if len(json.dumps([*bounded_entities, entity], ensure_ascii=False)) > entity_budget:
                break
            bounded_entities.append(entity)
        # Supply bounded graph evidence for third-person subjects as well as the narrator.
        text = " ".join(c["text"] for c in chunks).casefold()
        subjects = [e["canonical_name"] for e in bounded_entities
                    if e["canonical_name"].casefold() in text][:20]
        if subjects:
            hints["prior_facts"] = self.graph.query(
                "MATCH (p:Entity)-[r]->(t:Entity) WHERE coalesce(p.owner,'legacy')=$owner "
                "AND coalesce(t.owner,'legacy')=$owner AND p.canonical_name IN $subjects "
                "RETURN p.canonical_name AS subject,type(r) AS predicate,t.canonical_name AS object, "
                "r.temporal_status AS status, toString(r.valid_from) AS since,toString(r.valid_to) AS until LIMIT 16",
                {"subjects": subjects, "owner": self.settings.owner})
        header = json.dumps({"narrator": narrator, "reference_date": metadata.get("document_date"),
                             "timezone": metadata.get("timezone"), "background_only": hints}, ensure_ascii=False)
        return {"document": document, "chunks": chunks, "narrator": narrator, "narrator_fallback": fallback,
                "prompt_context": header, "ontology": workspace_ontology(self.settings),
                "existing_entities": bounded_entities}

    def _verify_extraction(self, state: SyncState) -> dict[str, Any]:
        extraction = resolve_facts(state["extraction"], state["chunks"], state["narrator"])
        prompt_template = (PROJECT_ROOT / "prompts" / "verify_graph_extraction.txt").read_text(encoding="utf-8")
        prompt_template = (PROJECT_ROOT / "prompts/graph_rules.txt").read_text(encoding="utf-8") + "\n" + prompt_template
        candidates = state.get("existing_entities", [])
        by_id = {e["entity_id"]: e for e in candidates if e.get("entity_id")}
        aliases: dict[tuple[str, str], str] = {}
        alias_types: dict[tuple[str, str], str] = {}
        alias_evidence: list[dict[str, str]] = []
        missing_relations: list[RelationFact] = []
        missing_entities = []
        seen_relations = {
            (r.source.casefold(), r.relation_type.casefold(), r.target.casefold(), r.quote)
            for r in extraction.relations
        }
        try:
            for chunk in state["chunks"]:
                chunk_id, text = chunk["chunk_id"], chunk["text"]
                if not text.strip():
                    continue
                chunk_facts = ExtractionResult(
                    entities=[e for e in extraction.entities if e.evidence_chunk_id == chunk_id],
                    relations=[r for r in extraction.relations if r.evidence_chunk_id == chunk_id],
                )
                prompt = prompt_template.format(
                    reference_context=state["prompt_context"],
                    existing_entities=json.dumps(candidates, ensure_ascii=False),
                    relation_types=json.dumps(state["ontology"].relation_descriptions, ensure_ascii=False),
                    extraction=json.dumps(chunk_facts.model_dump(mode="json"), ensure_ascii=False),
                    chunk_id=chunk_id,
                    chunk_text=text,
                )
                review = invoke_with_retry(
                    "Independent graph extraction verification",
                    lambda: ExtractionVerification.model_validate(self.verifier.invoke(prompt)),
                    attempts=1,
                    fail_fast_on_quota=True,
                )
                known = {(e.canonical_name.casefold(), e.type.casefold()) for e in chunk_facts.entities}
                for entity in review.missing_entities:
                    key = entity.canonical_name.casefold()
                    if (entity.evidence_chunk_id == chunk_id and key.strip() and key in text.casefold()
                            and not any(n == key for n, _ in known)):
                        missing_entities.append(entity)
                        known.add((key, entity.type.casefold()))
                known.update((e["canonical_name"].casefold(), e["type"].casefold()) for e in candidates)
                if state.get("narrator"):
                    known.add((state["narrator"].casefold(), "person"))
                for resolution in review.entity_resolutions:
                    mention = resolution.mention.strip()
                    canonical = resolution.canonical_name.strip()
                    quote = resolution.evidence_quote
                    pair = (canonical.casefold(), resolution.entity_type.casefold())
                    if (resolution.confidence < 0.8 or not mention or not canonical
                            or quote not in text or mention.casefold() not in quote.casefold()
                            or (not resolution.refine_entity_id and pair not in known)):
                        continue
                    if resolution.refine_entity_id:
                        candidate = by_id.get(resolution.refine_entity_id)
                        if (not candidate or resolution.confidence < 0.9
                                or candidate["type"].casefold() != pair[1]
                                or pair[0] not in quote.casefold()
                                or any(e["canonical_name"].casefold() == pair[0] and e != candidate
                                       for e in candidates)):
                            continue
                        prior = candidate["canonical_name"]
                        aliases[(chunk_id, prior.casefold())] = canonical
                        alias_evidence.append({"chunk_id": chunk_id, "mention": prior, "canonical_name": canonical,
                                               "entity_id": candidate["entity_id"], "type": candidate["type"],
                                               "quote": quote})
                        if not any(e.canonical_name.casefold() == pair[0] for e in chunk_facts.entities):
                            missing_entities.append(EntityFact(canonical_name=canonical, type=candidate["type"],
                                                               evidence_chunk_id=chunk_id))
                        known.add(pair)
                    aliases[(chunk_id, mention.casefold())] = canonical
                    alias_types[(chunk_id, canonical.casefold())] = resolution.entity_type
                    alias_evidence.append({"chunk_id": chunk_id, "mention": mention,
                                           "canonical_name": canonical})
                for relation in review.missing_relations:
                    key = (relation.source.casefold(), relation.relation_type.casefold(),
                           relation.target.casefold(), relation.quote)
                    if relation.evidence_chunk_id != chunk_id or relation.quote not in text or key in seen_relations:
                        continue
                    unknown = [endpoint for endpoint in (relation.source, relation.target)
                               if not any(name == endpoint.casefold() for name, _ in known)]
                    if all(endpoint.strip() and endpoint.casefold() in relation.quote.casefold()
                           for endpoint in unknown):
                        missing_relations.append(relation)
                        seen_relations.add(key)
        except Exception as exc:
            logging.warning("Independent graph verification failed for %s (%s)", state["document_id"], type(exc).__name__)
            return {"extraction": extraction, "verification_failed": 1}

        if missing_entities:
            extraction = extraction.model_copy(update={"entities": extraction.entities + missing_entities})
        if aliases:
            updated_entities = []
            for entity in extraction.entities:
                canonical = aliases.get((entity.evidence_chunk_id, entity.canonical_name.casefold()), entity.canonical_name)
                entity_type = alias_types.get((entity.evidence_chunk_id, canonical.casefold()), entity.type)
                updated_entities.append(entity.model_copy(update={"canonical_name": canonical, "type": entity_type}))
            for relation in extraction.relations:
                relation.source = aliases.get((relation.evidence_chunk_id, relation.source.casefold()), relation.source)
                relation.target = aliases.get((relation.evidence_chunk_id, relation.target.casefold()), relation.target)
            extraction = extraction.model_copy(update={"entities": updated_entities})
        if missing_relations:
            entities = list(extraction.entities)
            for relation in missing_relations:
                if state.get("narrator") and state["narrator"].casefold() in {
                    relation.source.casefold(), relation.target.casefold()
                } and not any(e.canonical_name.casefold() == state["narrator"].casefold()
                              and e.evidence_chunk_id == relation.evidence_chunk_id for e in entities):
                    entities.append(EntityFact(canonical_name=state["narrator"], type="Person",
                                               evidence_chunk_id=relation.evidence_chunk_id))
            extraction = extraction.model_copy(update={"entities": entities})
            extraction = extraction.model_copy(update={"relations": extraction.relations + missing_relations})
        return {"extraction": extraction, "entity_aliases": alias_evidence,
                "verified_relations_added": len(missing_relations),
                "entity_resolutions_applied": len(aliases)}

    def _dispatch_chunks(self, state: SyncState):
        return [Send("extract_chunk", {
            "chunk": chunk,
            "prompt_context": state["prompt_context"],
            "ontology": state["ontology"],
            "existing_entities": state["existing_entities"],
        }) for chunk in state["chunks"]]

    def _extract_chunk_node(self, state: SyncState):
        chunk = state["chunk"]
        chunk_prompt = (
            state["prompt_context"] + "\n"
            f"CHUNK_ID: {chunk['chunk_id']}\n{chunk['text']}"
        )
        extracted = self._extract(chunk_prompt, state["ontology"], state.get("existing_entities", []))
        return {"extractions": [extracted]}

    def _review(self, state):
        chunk_extractions = state.get("extractions", [])
        first = ExtractionResult(
            entities=[entity for item in chunk_extractions for entity in item.entities],
            relations=[relation for item in chunk_extractions for relation in item.relations],
        )
        first = resolve_facts(first, state["chunks"], state["narrator"])
        names = {e.canonical_name.casefold() for e in first.entities}
        linked = {v.casefold() for r in first.relations for v in (r.source, r.target)}
        text = " ".join(c["text"] for c in state["chunks"])
        unrecognized_text = text
        for name in sorted(names, key=len, reverse=True):
            unrecognized_text = re.sub(re.escape(name), " ", unrecognized_text, flags=re.I)
        missing = {
            word for word in re.findall(r"\b[A-Z][a-z]{2,}\b", unrecognized_text)
            if word.casefold() not in NON_ENTITY_CAPITALIZED_WORDS
        }
        disconnected = names - linked
        if not missing and not disconnected:
            return {"extraction": first}
        feedback = {"check_names": sorted(missing)[:30], "isolated": sorted(disconnected)[:30],
                    "already_found": [(r.source, r.relation_type, r.target) for r in first.relations]}
        try:
            ontology = state["ontology"]
            extra_entities = []
            extra_relations = []
            for chunk in state["chunks"]:
                chunk_text = chunk["text"].casefold()
                relevant_hints = [name for name in (missing | disconnected)
                                  if name.casefold() in chunk_text]
                if not relevant_hints:
                    continue
                chunk_prompt = (
                    state["prompt_context"] + "\n"
                    f"CHUNK_ID: {chunk['chunk_id']}\n{chunk['text']}\n"
                    "Review only for omitted facts. Return missing facts and their entities only. "
                    "Do not repeat an already-found source-relation-target fact just because a different "
                    "or longer quote can support it. Return separate facts only for distinct relations "
                    "or distinct temporal periods. "
                    "Never force a link. Review hints are not evidence: " + json.dumps(feedback)
                )
                extra = self._extract(chunk_prompt, ontology, state.get("existing_entities", []))
                extra_entities.extend(extra.entities)
                extra_relations.extend(extra.relations)
        except RuntimeError:
            logging.warning("Supplemental extraction failed for %s", state["document_id"])
            return {"extraction": first, "review_failed": 1}
        return {"reviewed": 1, "extraction": ExtractionResult(
            entities=first.entities + extra_entities, relations=first.relations + extra_relations)}

    def _consolidate(self, state):
        stats = dict(state["stats"])
        schema = self.settings.postgres_schema
        with postgres_connection(self.settings) as conn:
            conn.execute(f"""UPDATE "{schema}".documents SET metadata=metadata || %s
                             WHERE id=%s""", (Jsonb({"narrator": state["narrator"], "narrator_fallback": state["narrator_fallback"]}), state["document_id"]))
        self._set_status(state["document_id"], "synced", None, stats)
        try:
            counts = MemoryService(self.settings).consolidate(UUID(state["document_id"]), automatic=True)
            stats.update({f"memory_{key}": value for key, value in counts.items()})
        except Exception as exc:
            logging.warning("Memory consolidation failed for %s (%s)", state["document_id"], type(exc).__name__)
            stats["memory_failed"] = 1
        return {"stats": stats}

    def _extract_node(self, state: SyncState) -> dict[str, Any]:
        document, chunks = state["document"], state["chunks"]
        narrator = state["narrator"]
        ontology = workspace_ontology(self.settings)
        entity_types = {entity_type.casefold(): entity_type for entity_type in ontology.entity_types}
        entity_nodes: dict[str, dict[str, str]] = {}
        mentions: set[tuple[str, str]] = set()
        relations: list[dict[str, str]] = []
        assertions: list[dict[str, Any]] = []
        review_relations: list[dict[str, Any]] = []
        stats = {
            "chunks_processed": 0,
            "entities_extracted": 0,
            "entities_kept": 0,
            "relations_extracted": 0,
            "relations_kept": 0,
            "relations_queued_for_review": 0,
            "relation_types_added": 0,
            "entity_types_added": 0,
            "entity_type_conflicts_resolved": 0,
            "dropped_invalid_entities": 0,
            "dropped_unbound_relations": 0,
            "dropped_invalid_relation_types": 0,
            "dropped_nonverbatim_quotes": 0,
            "verification_failed": state.get("verification_failed", 0),
            "verified_relations_added": state.get("verified_relations_added", 0),
            "entity_resolutions_applied": state.get("entity_resolutions_applied", 0),
        }
        extraction = resolve_facts(state["extraction"], state["chunks"], state["narrator"])
        refinements = [a for a in state.get("entity_aliases", []) if a.get("entity_id")]
        bindings = {}
        for item in refinements:
            eid, name = item["entity_id"], item["canonical_name"]
            if any(other["entity_id"] == eid and other["canonical_name"].casefold() != name.casefold()
                   for other in refinements):
                continue
            for label in (item["mention"], name):
                bindings[item["chunk_id"], label.casefold()] = (eid, name, item["type"])
        # A previously refined node keeps its original ID when its display name changes.
        renamed = {(e["canonical_name"].casefold(), e["type"].casefold()): e["entity_id"]
                   for e in state.get("existing_entities", []) if e.get("entity_id") and e.get("refined")}
        if narrator:
            entities = list(extraction.entities)
            for chunk in chunks:
                if (FIRST_PERSON.search(chunk["text"])
                        and not any(e.canonical_name.casefold() == narrator.casefold()
                                    and e.evidence_chunk_id == chunk["chunk_id"] for e in entities)):
                    entities.append(EntityFact(canonical_name=narrator, type="Person",
                                               evidence_chunk_id=chunk["chunk_id"]))
            extraction = extraction.model_copy(update={"entities": entities})
        stats["reviewed"] = state.get("reviewed", 0)
        stats["review_failed"] = state.get("review_failed", 0)
        stats["narrator_resolved"] = int(bool(narrator))
        stats["dropped_nonverbatim_quotes"] = sum(
            not any(c["chunk_id"] == r.evidence_chunk_id and r.quote in c["text"] for c in chunks)
            for r in state["extraction"].relations)
        stats["chunks_processed"] = len(chunks)
        stats["entities_extracted"] = len(extraction.entities)
        stats["relations_extracted"] = len(extraction.relations)
        chunks_by_id = {chunk["chunk_id"]: chunk for chunk in chunks}
        current_chunk_names: dict[str, dict[str, set[str]]] = {}
        for entity in extraction.entities:
            chunk = chunks_by_id.get(entity.evidence_chunk_id)
            canonical_type = entity_types.get(entity.type.casefold())
            if canonical_type is None:
                try:
                    canonical_type, added = register_entity_type(
                        entity.type,
                        entity.type_description or f"Entity type for {entity.type.strip()}.",
                    )
                    entity_types[canonical_type.casefold()] = canonical_type
                    stats["entity_types_added"] += int(added)
                except ValueError:
                    canonical_type = "Entity"
            canonical_name = " ".join(entity.canonical_name.split())
            if not chunk:
                # A model cannot attach facts to chunks outside the document being synced.
                continue
            normalized_name, normalized_type = normalize_entity_identity(canonical_name, canonical_type)
            namespace = "" if self.settings.owner == "legacy" else self.settings.owner + "\0"
            entity_id = hashlib.sha256(f"{namespace}{normalized_type}\0{normalized_name}".encode("utf-8")).hexdigest()
            entity_id = renamed.get((normalized_name, normalized_type), entity_id)
            binding = bindings.get((chunk["chunk_id"], normalized_name))
            if binding and binding[2].casefold() == normalized_type:
                entity_id, canonical_name, canonical_type = binding
            entity_nodes[entity_id] = {
                "entity_id": entity_id,
                "canonical_name": canonical_name,
                "type": canonical_type,
            }
            current_chunk_names.setdefault(chunk["chunk_id"], {}).setdefault(canonical_name.casefold(), set()).add(entity_id)
            mentions.add((chunk["chunk_id"], entity_id))
        seen = set()
        changes = [r for r in extraction.relations
                   if r.operation in {"UPDATE", "CORRECT", "INVALIDATE", "CONFLICT"}
                   and r.quote.strip() and r.quote in chunks_by_id.get(r.evidence_chunk_id, {}).get("text", "")]
        for relation in sorted(extraction.relations, key=lambda r: r not in changes):
            chunk = chunks_by_id.get(relation.evidence_chunk_id)
            if chunk is None or relation.quote not in chunk["text"]:
                continue
            if relation.operation == "NO_OP" or not relation.quote.strip():
                continue
            names_in_chunk = current_chunk_names.get(chunk["chunk_id"], {})
            source_name = " ".join(relation.source.split())
            target_name = " ".join(relation.target.split())
            try:
                proposed_type = normalize_relation_name(relation.relation_type)
            except ValueError:
                proposed_type = "RELATED_TO"
            existing = {
                normalize_relation_name(value): value
                for value in ontology.relation_types
            }
            if proposed_type in existing:
                relation_type = existing[proposed_type]
            else:
                relation_type, added = workspace_relation(self.settings, proposed_type, relation.relation_description)
                stats["relation_types_added"] += int(added)
            def choose_extracted_endpoint(name: str) -> str | None:
                binding = bindings.get((chunk["chunk_id"], name.casefold()))
                if binding:
                    eid, resolved, resolved_type = binding
                    entity_nodes[eid] = {"entity_id": eid, "canonical_name": resolved, "type": resolved_type}
                    mentions.add((chunk["chunk_id"], eid))
                    return eid
                candidates = names_in_chunk.get(name.casefold(), set())
                if not candidates:
                    return None
                type_rank = {value.casefold(): index for index, value in enumerate(ontology.entity_types)}
                return min(candidates, key=lambda candidate: (
                    type_rank.get(entity_nodes[candidate]["type"].casefold(), len(type_rank)), candidate
                ))

            source_id = choose_extracted_endpoint(source_name)
            target_id = choose_extracted_endpoint(target_name)
            def ensure_endpoint(name: str, entity_id: str | None) -> str:
                if entity_id is not None:
                    return entity_id
                matches = self.graph.query(
                    "MATCH (e:Entity) WHERE coalesce(e.owner,'legacy')=$owner "
                    "AND toLower(e.canonical_name)=toLower($name) "
                    "RETURN e.entity_id AS entity_id,e.type AS type ORDER BY entity_id LIMIT 2",
                    {"owner": self.settings.owner, "name": name},
                )
                if matches:
                    entity_id = matches[0]["entity_id"]
                    entity_nodes[entity_id] = {"entity_id": entity_id, "canonical_name": name,
                                               "type": matches[0]["type"]}
                else:
                    endpoint_type = "Person" if narrator and name.casefold() == narrator.casefold() else "Entity"
                    normalized_name, normalized_type = normalize_entity_identity(name, endpoint_type)
                    namespace = "" if self.settings.owner == "legacy" else self.settings.owner + "\0"
                    entity_id = hashlib.sha256(
                        f"{namespace}{normalized_type}\0{normalized_name}".encode("utf-8")
                    ).hexdigest()
                    entity_nodes[entity_id] = {"entity_id": entity_id, "canonical_name": name,
                                               "type": endpoint_type}
                mentions.add((chunk["chunk_id"], entity_id))
                names_in_chunk.setdefault(name.casefold(), set()).add(entity_id)
                return entity_id

            source_id = ensure_endpoint(source_name, source_id)
            target_id = ensure_endpoint(target_name, target_id)
            if source_id == target_id and source_name.casefold() != target_name.casefold():
                continue
            assertion = {
                    "source_entity_id": source_id,
                    "target_entity_id": target_id,
                    "relation_type": relation_type,
                    "evidence_chunk_id": chunk["chunk_id"],
                    "quote": relation.quote,
                    "operation": relation.operation,
                    "confidence": relation.confidence,
                    "assertion_type": relation.assertion_type,
                    "temporal_status": classify_temporal_status(relation.quote, relation.temporal_status, relation.target),
                    "valid_from": relation.valid_from.isoformat() if relation.valid_from else None,
                    "valid_to": relation.valid_to.isoformat() if relation.valid_to else None,
                }
            key = (chunk["chunk_id"], assertion["source_entity_id"], relation_type,
                   assertion["target_entity_id"], relation.quote)
            if key in seen:
                continue
            seen.add(key)
            needs_review = (requires_review(relation) or assertion["temporal_status"] == "uncertain"
                            or shares_proposed_change(relation, changes))
            assertions.append({**assertion, "review_status": "pending" if needs_review else "accepted"})
            if needs_review:
                review_relations.append(assertion)
            else:
                relations.append(assertion)
                stats["relations_kept"] += 1
        stats["entities_kept"] = len(entity_nodes)
        return {
            "document": document,
            "chunks": chunks,
            "entities": list(entity_nodes.values()),
            "mentions": [{"chunk_id": chunk_id, "entity_id": entity_id} for chunk_id, entity_id in sorted(mentions)],
            "relations": relations,
            "assertions": assertions,
            "review_relations": review_relations,
            "stats": stats,
        }

    def _ensure_constraints(self) -> None:
        self.graph.query(
            "CREATE CONSTRAINT knowledge_document_id IF NOT EXISTS "
            "FOR (d:Document) REQUIRE d.doc_id IS UNIQUE"
        )
        self.graph.query(
            "CREATE CONSTRAINT knowledge_chunk_id IF NOT EXISTS "
            "FOR (c:Chunk) REQUIRE c.chunk_id IS UNIQUE"
        )
        self.graph.query(
            "CREATE CONSTRAINT knowledge_entity_id IF NOT EXISTS "
            "FOR (e:Entity) REQUIRE e.entity_id IS UNIQUE"
        )

    def _write_graph_node(self, state: SyncState) -> dict[str, bool]:
        self._ensure_constraints()
        document = state["document"]
        graph_chunks = [
            {
                "chunk_id": chunk["chunk_id"],
                "vector_id": chunk["chunk_id"],
                "doc_id": document["doc_id"],
            }
            for chunk in state["chunks"]
        ]
        self.graph.query(
            "MERGE (d:Document {doc_id: $doc_id}) "
            "SET d.owner=$owner, d.title = $title, d.doc_type = $doc_type, d.document_date = $document_date "
            "WITH d "
            "UNWIND $chunks AS item "
            "MERGE (c:Chunk {chunk_id: item.chunk_id}) "
            "SET c.owner=$owner, c.vector_id = item.vector_id, c.doc_id = item.doc_id "
            "MERGE (d)-[:HAS_CHUNK]->(c)",
            {"owner": self.settings.owner, "doc_id": document["doc_id"], "title": document["title"], "doc_type": document["doc_type"],
             "document_date": document.get("metadata", {}).get("document_date"), "chunks": graph_chunks},
        )
        for item in state.get("entity_aliases", []):
            if not item.get("entity_id") or not any(
                    e["entity_id"] == item["entity_id"] and e["canonical_name"] == item["canonical_name"]
                    for e in state["entities"]):
                continue
            updated = self.graph.query(
                "MATCH (e:Entity {entity_id:$id}) WHERE coalesce(e.owner,'legacy')=$owner "
                "AND e.canonical_name IN [$old,$name] AND e.type=$type "
                "AND NOT EXISTS { MATCH (other:Entity) WHERE coalesce(other.owner,'legacy')=$owner "
                "AND other<>e AND toLower(other.canonical_name)=toLower($name) } "
                "SET e.previous_name=$old,e.canonical_name=$name,e.name_evidence_chunk_id=$cid,"
                "e.name_evidence_quote=$quote RETURN e.entity_id AS id",
                {"id": item["entity_id"], "owner": self.settings.owner, "old": item["mention"],
                 "name": item["canonical_name"], "type": item["type"], "cid": item["chunk_id"],
                 "quote": item["quote"]})
            if not updated:
                raise ValueError("The proposed entity name is ambiguous or changed during sync.")
        if state["entities"]:
            self.graph.query(
                "UNWIND $entities AS item "
                "MERGE (e:Entity {entity_id: item.entity_id}) "
                "SET e.owner=$owner, e.canonical_name = CASE WHEN e.previous_name IS NULL THEN item.canonical_name ELSE e.canonical_name END, e.type = item.type",
                {"owner": self.settings.owner, "entities": state["entities"]},
            )
        if state["mentions"]:
            self.graph.query(
                "UNWIND $mentions AS item "
                "MATCH (c:Chunk {chunk_id: item.chunk_id}) "
                "MATCH (e:Entity {entity_id: item.entity_id}) "
                "MERGE (c)-[:MENTIONS]->(e)",
                {"mentions": state["mentions"]},
            )
        schema = self.settings.postgres_schema
        with postgres_connection(self.settings) as connection:
            with connection.transaction():
                if (document["doc_type"].strip().casefold() == "notes"
                        and not document.get("metadata", {}).get("document_date")
                        and any(item["temporal_status"] == "current" for item in state.get("assertions", []))):
                    dated = connection.execute(
                        f'''UPDATE "{schema}".documents
                            SET metadata=jsonb_set(COALESCE(metadata,'{{}}'::jsonb),'{{document_date}}',
                                to_jsonb(CURRENT_DATE::text),true)
                            WHERE id=%s AND NULLIF(metadata->>'document_date','') IS NULL
                            RETURNING metadata->>'document_date' ''',
                        (document["doc_id"],),
                    ).fetchone()
                    if dated is not None:
                        self.graph.query(
                            "MATCH (d:Document {doc_id:$doc_id}) SET d.document_date=$document_date",
                            {"doc_id": document["doc_id"], "document_date": dated[0]},
                        )
                for assertion in state.get("assertions", []):
                    row = connection.execute(
                        f'''INSERT INTO "{schema}".relation_assertions
                            (document_id,evidence_chunk_id,source_entity_id,target_entity_id,relation_type,quote,
                             temporal_status,valid_from,valid_to,review_status)
                            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                            ON CONFLICT (document_id,evidence_chunk_id,source_entity_id,target_entity_id,relation_type,quote)
                            DO UPDATE SET temporal_status=EXCLUDED.temporal_status,valid_from=EXCLUDED.valid_from,
                                valid_to=EXCLUDED.valid_to,review_status=EXCLUDED.review_status,updated_at=now()
                            WHERE relation_assertions.review_status='pending'
                            RETURNING id''',
                        (document["doc_id"], assertion["evidence_chunk_id"], assertion["source_entity_id"],
                         assertion["target_entity_id"], assertion["relation_type"], assertion["quote"],
                         assertion["temporal_status"], assertion["valid_from"], assertion["valid_to"], assertion["review_status"]),
                    ).fetchone()
                    if row is not None and assertion["review_status"] == "pending":
                        connection.execute(
                            f"""UPDATE "{schema}".chunks SET metadata = metadata || jsonb_build_object(
                                'proposed_facts', COALESCE(metadata->'proposed_facts', '{{}}'::jsonb) || %s::jsonb)
                                WHERE id=%s""",
                            (Jsonb({str(row[0]): assertion}), assertion["evidence_chunk_id"]))
                    if row is not None and assertion["review_status"] == "accepted":
                        connection.execute(
                            f'''UPDATE "{schema}".chunks
                                SET metadata=COALESCE(metadata,'{{}}'::jsonb) || jsonb_build_object(
                                    'temporal_facts',COALESCE(metadata->'temporal_facts','[]'::jsonb) || %s::jsonb)
                                WHERE id=%s''',
                            (Jsonb([{ "assertion_id": str(row[0]), **assertion }]), assertion["evidence_chunk_id"]),
                        )
        if state["relations"]:
            self.graph.query(
                "UNWIND $relations AS item "
                "MATCH (source:Entity {entity_id: item.source_entity_id}) "
                "MATCH (target:Entity {entity_id: item.target_entity_id}) "
                "MERGE (source)-[relation:$(item.relation_type) "
                "{evidence_chunk_id: item.evidence_chunk_id, quote: item.quote}]->(target) "
                "SET relation.temporal_status=item.temporal_status, relation.valid_from=item.valid_from, "
                "relation.valid_to=item.valid_to, relation.operation=item.operation, "
                "relation.confidence=item.confidence, relation.assertion_type=item.assertion_type",
                {"relations": state["relations"]},
            )
        return {"graph_written": True}

    def delete_graph_document(self, document_id: UUID | str) -> None:
        self.graph.query(
            "MATCH (d:Document {doc_id: $doc_id}) "
            "WHERE coalesce(d.owner,'legacy')=$owner "
            "OPTIONAL MATCH (d)-[:HAS_CHUNK]->(c:Chunk) "
            "WITH d, collect(c) AS chunks, collect(c.chunk_id) AS chunk_ids "
            "OPTIONAL MATCH ()-[evidence_relation]->() "
            "WHERE evidence_relation.evidence_chunk_id IN chunk_ids "
            "DELETE evidence_relation "
            "WITH d, chunks "
            "FOREACH (chunk IN chunks | DETACH DELETE chunk) "
            "DETACH DELETE d",
            {"doc_id": str(document_id), "owner": self.settings.owner},
        )
        self.graph.query(
            "MATCH (entity:Entity) "
            "WHERE coalesce(entity.owner,'legacy')=$owner AND NOT (entity)--() "
            "DELETE entity", {"owner": self.settings.owner}
        )


def delete_document_from_postgres(settings: Settings, document_id: UUID | str) -> bool:
    schema = settings.postgres_schema
    with postgres_connection(settings) as connection:
        with connection.transaction():
            changed = connection.execute(
                f"""UPDATE \"{schema}\".documents
                    SET graph_sync_status = 'deleting', graph_sync_error = NULL
                    WHERE id = %s
                    RETURNING id""",
                (str(document_id),),
            ).fetchone()
            if changed is None:
                return False
    return True


def finish_document_deletion(settings: Settings, document_id: UUID | str) -> None:
    from knowledge_assistant.services.originals import remove_original
    schema = settings.postgres_schema
    with postgres_connection(settings) as connection:
        with connection.transaction():
            remove_original(connection, schema, document_id)
            connection.execute(f"""UPDATE "{schema}".memory_items SET is_active=false,updated_at=now()
                WHERE is_active AND source_chunk_ids && ARRAY(
                    SELECT id FROM "{schema}".chunks WHERE document_id=%s)""", (str(document_id),))
            connection.execute(f'DELETE FROM "{schema}".documents WHERE id = %s', (str(document_id),))


def record_deletion_error(settings: Settings, document_id: UUID | str, error: str) -> None:
    schema = settings.postgres_schema
    with postgres_connection(settings) as connection:
        connection.execute(
            f"UPDATE \"{schema}\".documents SET graph_sync_error = %s WHERE id = %s AND graph_sync_status = 'deleting'",
            (error, str(document_id)),
        )
