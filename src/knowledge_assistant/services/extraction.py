from __future__ import annotations

import re
import os
import tempfile
import threading
from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from knowledge_assistant.config import PROJECT_ROOT

ONTOLOGY_PATH = PROJECT_ROOT / "config" / "ontology.yaml"
_ONTOLOGY_LOCK = threading.RLock()


class EntityFact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    canonical_name: str = Field(min_length=1, max_length=500)
    type: str = Field(min_length=1, max_length=100)
    type_description: str | None = Field(default=None, max_length=500)
    evidence_chunk_id: str = Field(min_length=1, max_length=100)


class RelationFact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str = Field(min_length=1, max_length=500)
    target: str = Field(min_length=1, max_length=500)
    relation_type: str = Field(min_length=1, max_length=100)
    relation_description: str = Field(min_length=1, max_length=500)
    quote: str = Field(min_length=1, max_length=5000)
    evidence_chunk_id: str = Field(min_length=1, max_length=100)
    temporal_status: Literal["current", "historical", "future", "uncertain", "not_applicable"]
    confidence: float | None = Field(default=None, ge=0, le=1)
    assertion_type: Literal["fact", "reported", "opinion", "intention", "negation", "conditional",
                            "hypothetical", "inference", "cancelled"] = "fact"
    operation: Literal["ADD", "CONFIRM", "UPDATE", "CORRECT", "INVALIDATE", "CONFLICT", "NO_OP"] = "ADD"
    valid_from: date | None = None
    valid_to: date | None = None


class ExtractionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entities: list[EntityFact]
    relations: list[RelationFact]


class Ontology(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_types: list[str]
    entity_type_descriptions: dict[str, str] = Field(default_factory=dict)
    relation_types: list[str]
    relation_descriptions: dict[str, str]
    memory_categories: list[str]


def normalize_relation_name(value: str) -> str:
    candidate = re.sub(r"[^A-Za-z0-9]+", "_", value.strip()).strip("_").upper()
    candidate = re.sub(r"_+", "_", candidate)
    if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,79}", candidate):
        raise ValueError(f"Invalid relation type name: {value!r}")
    return candidate


def normalize_entity_type(value: str) -> str:
    parts = re.findall(r"[A-Za-z0-9]+", value.strip())
    if not parts:
        raise ValueError(f"Invalid entity type name: {value!r}")
    normalized = "".join(part[:1].upper() + part[1:] for part in parts)
    if len(normalized) > 100:
        raise ValueError(f"Invalid entity type name: {value!r}")
    return normalized


def normalize_entity_identity(canonical_name: str, entity_type: str) -> tuple[str, str]:
    normalized_name = " ".join(canonical_name.split()).casefold()
    normalized_type = entity_type.strip().casefold()
    if not normalized_name or not normalized_type:
        raise ValueError("Entity identity requires a non-empty name and type")
    return normalized_name, normalized_type


def classify_temporal_status(quote: str, fallback: str, target: str | None = None) -> str:
    """Resolve clear tense markers locally; reserve review for genuinely unclear wording."""
    text = " ".join(quote.casefold().split())
    if target:
        target_text = " ".join(target.casefold().split())
        clauses = re.split(r"\s*[,;.]+\s*", text)
        focused = next((clause for clause in clauses if target_text in clause), None)
        if focused:
            text = focused
    if re.search(r"\b(might|may|could|possibly|not decided|undecided|not planning)\b", text):
        return "uncertain"
    cues = {
        "future": r"\b(after this|in the future|will|shall|plans? to|planning to|going to|intends? to)\b",
        "historical": r"\b(earlier|previously|formerly|used to|had (?:done|worked|studied|been)|was|were|did|studied|completed|ended|left|decided)\b",
        "current": r"\b(currently|now|still|is|are|am|works|working)\b",
    }
    matched = [status for status, pattern in cues.items() if re.search(pattern, text)]
    if len(matched) == 1:
        return matched[0]
    return fallback


def load_ontology() -> Ontology:
    raw = yaml.safe_load(ONTOLOGY_PATH.read_text(encoding="utf-8"))
    return Ontology.model_validate(raw)


def register_relation_type(name: str, description: str) -> tuple[str, bool]:
    normalized = normalize_relation_name(name)
    if not description.strip():
        raise ValueError("A new relation type requires a description")
    with _ONTOLOGY_LOCK:
        raw = yaml.safe_load(ONTOLOGY_PATH.read_text(encoding="utf-8"))
        ontology = Ontology.model_validate(raw)
        canonical_names = {normalize_relation_name(existing): existing for existing in ontology.relation_types}
        existing = canonical_names.get(normalized)
        if existing is not None:
            return existing, False
        ontology.relation_types.append(normalized)
        ontology.relation_descriptions[normalized] = " ".join(description.split())
        temporary_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=ONTOLOGY_PATH.parent,
                prefix=f"{ONTOLOGY_PATH.name}.",
                delete=False,
            ) as temporary_file:
                temporary_path = temporary_file.name
                yaml.safe_dump(ontology.model_dump(), temporary_file, sort_keys=False, allow_unicode=True)
            os.replace(temporary_path, ONTOLOGY_PATH)
            temporary_path = None
        finally:
            if temporary_path is not None and os.path.exists(temporary_path):
                os.unlink(temporary_path)
    return normalized, True


def register_entity_type(name: str, description: str) -> tuple[str, bool]:
    normalized = normalize_entity_type(name)
    if not description.strip():
        raise ValueError("A new entity type requires a description")
    with _ONTOLOGY_LOCK:
        raw = yaml.safe_load(ONTOLOGY_PATH.read_text(encoding="utf-8"))
        ontology = Ontology.model_validate(raw)
        canonical_names = {normalize_entity_type(existing).casefold(): existing for existing in ontology.entity_types}
        existing = canonical_names.get(normalized.casefold())
        if existing is not None:
            return existing, False
        ontology.entity_types.append(normalized)
        ontology.entity_type_descriptions[normalized] = " ".join(description.split())
        temporary_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=ONTOLOGY_PATH.parent,
                prefix=f"{ONTOLOGY_PATH.name}.", delete=False,
            ) as temporary_file:
                temporary_path = temporary_file.name
                yaml.safe_dump(ontology.model_dump(), temporary_file, sort_keys=False, allow_unicode=True)
            os.replace(temporary_path, ONTOLOGY_PATH)
            temporary_path = None
        finally:
            if temporary_path is not None and os.path.exists(temporary_path):
                os.unlink(temporary_path)
    return normalized, True


def workspace_ontology(settings) -> Ontology:
    from knowledge_assistant.database import postgres_connection

    ontology = load_ontology()
    with postgres_connection(settings) as conn:
        rows = conn.execute(f'SELECT name,description FROM "{settings.postgres_schema}".relation_catalog').fetchall()
    for name, description in rows:
        if name not in ontology.relation_types:
            ontology.relation_types.append(name)
            ontology.relation_descriptions[name] = description
    return ontology


def workspace_relation(settings, name, description):
    from knowledge_assistant.database import postgres_connection

    normalized, _ = register_relation_type(name, description)
    with postgres_connection(settings) as conn:
        added = conn.execute(f'INSERT INTO "{settings.postgres_schema}".relation_catalog (name,description) '
                             'VALUES (%s,%s) ON CONFLICT DO NOTHING', (normalized, description.strip())).rowcount
    return normalized, bool(added)


def requires_review(fact: RelationFact) -> bool:
    """Keep proposed changes and qualified claims out of the live graph pending review."""
    return (fact.operation in {"UPDATE", "CORRECT", "INVALIDATE", "CONFLICT"}
            or fact.assertion_type not in {"fact", "intention"}
            or (fact.assertion_type == "intention" and fact.temporal_status != "future")
            or fact.temporal_status == "uncertain"
            or bool(re.search(r"\b(?:not|never|no longer|isn['’]t|wasn['’]t|cancelled|canceled)\b",
                              fact.quote, re.I)))


def shares_proposed_change(fact: RelationFact, changes: list[RelationFact]) -> bool:
    """Hold alternative triples for the same transition while it is under review."""
    for change in changes:
        if change.evidence_chunk_id != fact.evidence_chunk_id:
            continue
        if fact.quote not in change.quote and change.quote not in fact.quote:
            continue
        if (fact.target.casefold() == change.target.casefold()
                or fact.source.casefold() == change.source.casefold()
                or fact.target.casefold() in change.quote.casefold()):
            return True
    return False
