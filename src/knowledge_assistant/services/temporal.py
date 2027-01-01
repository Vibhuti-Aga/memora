from datetime import date
from uuid import UUID

from langchain_neo4j import Neo4jGraph
from psycopg.types.json import Jsonb

from knowledge_assistant.config import Settings
from knowledge_assistant.database import postgres_connection
from knowledge_assistant.services.extraction import workspace_ontology, normalize_relation_name


def pending_relation_reviews(settings: Settings) -> list[dict]:
    schema = settings.postgres_schema
    with postgres_connection(settings) as connection:
        rows = connection.execute(
            f'''SELECT id,document_id,evidence_chunk_id,source_entity_id,target_entity_id,relation_type,
                       quote,temporal_status,valid_from,valid_to,created_at,
                       (SELECT c.metadata->'proposed_facts'->(a.id::text)
                        FROM "{schema}".chunks c WHERE c.id=a.evidence_chunk_id)
                FROM "{schema}".relation_assertions a WHERE review_status='pending' ORDER BY created_at'''
        ).fetchall()
    temporal = [{"kind": "temporal", "id": str(r[0]), "document_id": str(r[1]), "chunk_id": str(r[2]),
                "source_entity_id": r[3], "target_entity_id": r[4], "relation_type": r[5],
                "quote": r[6], "temporal_status": r[7], "valid_from": r[8],
                "valid_to": r[9], "created_at": r[10], "proposal": r[11]} for r in rows]
    return temporal


def review_relation(settings: Settings, assertion_id: UUID, status: str,
                    valid_from: date | None, valid_to: date | None) -> bool:
    if status not in {"current", "historical", "future", "rejected"}:
        raise ValueError("status must be current, historical, future, or rejected")
    if valid_from and valid_to and valid_from > valid_to:
        raise ValueError("valid_from must be on or before valid_to")
    if status in {"current", "future"} and valid_to:
        raise ValueError("Current and future relations cannot have valid_to")
    if status == "rejected":
        review_status, temporal_status = "rejected", "uncertain"
    else:
        review_status, temporal_status = "accepted", status
    schema = settings.postgres_schema
    with postgres_connection(settings) as connection:
        with connection.transaction():
            row = connection.execute(
                f'''UPDATE "{schema}".relation_assertions
                    SET review_status=%s,temporal_status=%s,valid_from=%s,valid_to=%s,updated_at=now()
                    WHERE id=%s AND review_status='pending'
                    RETURNING evidence_chunk_id,source_entity_id,target_entity_id,relation_type,quote''',
                (review_status, temporal_status, valid_from, valid_to, str(assertion_id)),
            ).fetchone()
            if row is None:
                return False
            if status != "rejected":
                facts = [{"assertion_id": str(assertion_id), "temporal_status": temporal_status,
                          "valid_from": valid_from.isoformat() if valid_from else None,
                          "valid_to": valid_to.isoformat() if valid_to else None,
                          "relation_type": row[3], "quote": row[4]}]
                connection.execute(
                    f'''UPDATE "{schema}".chunks SET metadata=COALESCE(metadata,'{{}}'::jsonb) ||
                        jsonb_build_object('temporal_facts',COALESCE(metadata->'temporal_facts','[]'::jsonb) || %s::jsonb)
                        WHERE id=%s''', (Jsonb(facts), str(row[0]))
                )
    if status != "rejected":
        relation_type = normalize_relation_name(row[3])
        if relation_type not in {normalize_relation_name(item) for item in workspace_ontology(settings).relation_types}:
            raise ValueError("Relation type is no longer configured in ontology.yaml")
        graph = Neo4jGraph(url=settings.neo4j_uri, username=settings.neo4j_user,
                           password=settings.neo4j_password, refresh_schema=False)
        graph.query(
            "MATCH (source:Entity {entity_id:$source_id}),(target:Entity {entity_id:$target_id}) "
            "WHERE coalesce(source.owner,'legacy')=$owner AND coalesce(target.owner,'legacy')=$owner "
            "MERGE (source)-[relation:$(relation_type) {evidence_chunk_id:$chunk_id,quote:$quote}]->(target) "
            "SET relation.temporal_status=$temporal_status,relation.valid_from=$valid_from,relation.valid_to=$valid_to",
            {"owner": settings.owner, "source_id": row[1], "target_id": row[2], "relation_type": relation_type,
             "chunk_id": str(row[0]), "quote": row[4], "temporal_status": temporal_status,
             "valid_from": valid_from.isoformat() if valid_from else None,
             "valid_to": valid_to.isoformat() if valid_to else None},
        )
    return True
