from __future__ import annotations

import json
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from knowledge_assistant.integrations.llm import structured_chat
from knowledge_assistant.config import PROJECT_ROOT, Settings
from knowledge_assistant.database import postgres_connection
from knowledge_assistant.services.extraction import load_ontology
from knowledge_assistant.integrations.llm_errors import invoke_with_retry


class MemoryOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["add", "update", "retire"]
    content: str = ""
    category: str | None = None
    target_memory_id: UUID | None = None
    source_chunk_ids: list[UUID] = Field(min_length=1)


class MemoryConsolidation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operations: list[MemoryOperation]


class MemoryService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.chat = structured_chat(settings, MemoryConsolidation)

    def narrator_context(self, narrator: str):
        schema = self.settings.postgres_schema
        with postgres_connection(self.settings) as conn:
            rows = conn.execute(f"""SELECT DISTINCT m.content
                FROM "{schema}".memory_items m
                JOIN "{schema}".chunks c ON c.id=ANY(m.source_chunk_ids)
                JOIN "{schema}".documents d ON d.id=c.document_id
                WHERE m.is_active AND d.graph_sync_status='synced'
                AND lower(d.metadata->>'narrator')=lower(%s)
                AND cardinality(m.source_chunk_ids)=1 ORDER BY m.content LIMIT 12""", (narrator,)).fetchall()
        return {"memory": [r[0] for r in rows]}

    def workspace_context(self):
        """Small reference-only memory sample for resolving an unnamed narrator."""
        schema = self.settings.postgres_schema
        with postgres_connection(self.settings) as conn:
            rows = conn.execute(f'''SELECT DISTINCT m.content
                FROM "{schema}".memory_items m
                WHERE m.is_active
                ORDER BY m.content LIMIT 20''').fetchall()
        return {"memory": [r[0] for r in rows]}

    def consolidate(self, document_id: UUID | None = None, *, automatic=False) -> dict[str, int]:
        schema = self.settings.postgres_schema
        with postgres_connection(self.settings) as connection:
            rows = connection.execute(
                f'''SELECT c.id,c.text,d.metadata->>'narrator' FROM "{schema}".chunks c
                    JOIN "{schema}".documents d ON d.id=c.document_id
                    WHERE d.graph_sync_status='synced' AND (%s::uuid IS NULL OR d.id=%s::uuid)
                    ORDER BY d.created_at DESC,c.ordinal LIMIT %s''',
                (str(document_id) if document_id else None, str(document_id) if document_id else None,
                 self.settings.document_list_limit * 10),
            ).fetchall()
            active = connection.execute(
                f'''SELECT id,content,category FROM "{schema}".memory_items
                    WHERE is_active AND (%s::uuid IS NULL OR source_chunk_ids <@ %s::uuid[])
                    ORDER BY updated_at DESC LIMIT 100''',
                (document_id, [row[0] for row in rows]),
            ).fetchall()
        chunks = [{"chunk_id": str(row[0]), "text": row[1], "narrator": row[2]} for row in rows]
        existing = [{"id": str(row[0]), "content": row[1], "category": row[2]} for row in active]
        ontology = load_ontology()
        template = (PROJECT_ROOT / "prompts" / "consolidate_memory.txt").read_text(encoding="utf-8")
        prompt = template.format(categories=json.dumps(ontology.memory_categories),
                                 memory_items=json.dumps(existing, ensure_ascii=False),
                                 chunks=json.dumps(chunks, ensure_ascii=False))
        if automatic:
            prompt += "\nReturn only new additions for this document. No updates or retirements."
        result = invoke_with_retry(
            "Memory consolidation",
            lambda: MemoryConsolidation.model_validate(self.chat.invoke(prompt)),
            self.settings.llm_retry_count,
        )
        allowed_sources = {row[0] for row in rows}
        allowed_categories = set(ontology.memory_categories)
        counts = {"added": 0, "updated": 0, "retired": 0, "rejected": 0}
        with postgres_connection(self.settings) as connection:
            with connection.transaction():
                for operation in result.operations:
                    if operation.action != "add" and (automatic or operation.target_memory_id not in {r[0] for r in active}):
                        counts["rejected"] += 1
                        continue
                    if not set(operation.source_chunk_ids).issubset(allowed_sources):
                        counts["rejected"] += 1
                        continue
                    if operation.action != "retire" and (not operation.content.strip() or operation.category not in allowed_categories):
                        counts["rejected"] += 1
                        continue
                    if operation.action == "add":
                        duplicate = connection.execute(
                            f"""SELECT 1 FROM "{schema}".memory_items
                                WHERE lower(content)=lower(%s) AND source_chunk_ids && %s::uuid[]""",
                            (operation.content.strip(), operation.source_chunk_ids),
                        ).fetchone()
                        if duplicate:
                            continue
                        connection.execute(
                            f'''INSERT INTO "{schema}".memory_items(content,category,source_chunk_ids)
                                VALUES (%s,%s,%s)''',
                            (operation.content.strip(), operation.category, [str(item) for item in operation.source_chunk_ids]),
                        )
                        counts["added"] += 1
                    elif operation.target_memory_id is None:
                        counts["rejected"] += 1
                    elif operation.action == "update":
                        changed = connection.execute(
                            f'''UPDATE "{schema}".memory_items SET content=%s,category=%s,source_chunk_ids=%s,updated_at=now()
                                WHERE id=%s AND is_active=true RETURNING id''',
                            (operation.content.strip(), operation.category, [str(item) for item in operation.source_chunk_ids], str(operation.target_memory_id)),
                        ).fetchone()
                        counts["updated" if changed else "rejected"] += 1
                    else:
                        changed = connection.execute(
                            f'''UPDATE "{schema}".memory_items SET is_active=false,updated_at=now()
                                WHERE id=%s AND is_active=true AND %s=ANY(source_chunk_ids) RETURNING id''',
                            (str(operation.target_memory_id), str(operation.source_chunk_ids[0])),
                        ).fetchone()
                        counts["retired" if changed else "rejected"] += 1
        return counts
