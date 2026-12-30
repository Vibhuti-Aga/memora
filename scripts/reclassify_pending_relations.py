"""Resolve pending relation reviews when their quote and target name make tense explicit."""
from psycopg.types.json import Jsonb
from neo4j import GraphDatabase

from knowledge_assistant.config import Settings
from knowledge_assistant.database import postgres_connection
from knowledge_assistant.extraction import classify_temporal_status


def main() -> None:
    settings = Settings()
    schema = settings.postgres_schema
    with postgres_connection(settings) as connection:
        pending = connection.execute(
            f'''SELECT id,evidence_chunk_id,source_entity_id,target_entity_id,relation_type,quote,
                       valid_from,valid_to,temporal_status,review_status
                FROM "{schema}".relation_assertions WHERE review_status IN ('pending','accepted') ORDER BY created_at'''
        ).fetchall()
    pending_checked = sum(row[9] == "pending" for row in pending)
    accepted_or_synced = 0
    resolved_pending = 0
    still_ambiguous = 0
    ambiguous_quotes: list[str] = []
    with GraphDatabase.driver(settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password)) as driver:
        with driver.session() as session:
            for row in pending:
                target = session.run(
                    "MATCH (entity:Entity {entity_id:$id}) RETURN entity.canonical_name AS name", id=row[3]
                ).single()
                status = (classify_temporal_status(row[5], "uncertain", target["name"] if target else None)
                          if row[9] == "pending" else row[8])
                if status == "uncertain":
                    still_ambiguous += 1
                    if row[9] == "pending":
                        ambiguous_quotes.append(row[5])
                    continue
                session.run(
                    "UNWIND [$item] AS item MATCH (source:Entity {entity_id:item.source}),(target:Entity {entity_id:item.target}) "
                    "MERGE (source)-[relation:$(item.relation_type) {evidence_chunk_id:item.chunk,quote:item.quote}]->(target) "
                    "SET relation.temporal_status=item.status,relation.valid_from=item.valid_from,relation.valid_to=item.valid_to",
                    {"item": {"source": row[2], "target": row[3], "relation_type": row[4], "chunk": str(row[1]),
                              "quote": row[5], "status": status,
                              "valid_from": row[6].isoformat() if row[6] else None,
                              "valid_to": row[7].isoformat() if row[7] else None}},
                ).consume()
                with postgres_connection(settings) as connection:
                    with connection.transaction():
                        changed = connection.execute(
                            f'''UPDATE "{schema}".relation_assertions
                                SET temporal_status=%s,review_status='accepted',updated_at=now()
                                WHERE id=%s AND review_status='pending' RETURNING id''', (status, str(row[0]))
                        ).fetchone()
                        if changed is not None:
                            resolved_pending += 1
                            fact = {"assertion_id": str(row[0]), "temporal_status": status,
                                    "valid_from": row[6].isoformat() if row[6] else None,
                                    "valid_to": row[7].isoformat() if row[7] else None,
                                    "relation_type": row[4], "quote": row[5]}
                            connection.execute(
                                f'''UPDATE "{schema}".chunks
                                    SET metadata=COALESCE(metadata,'{{}}'::jsonb) || jsonb_build_object(
                                        'temporal_facts',COALESCE(metadata->'temporal_facts','[]'::jsonb) || %s::jsonb)
                                    WHERE id=%s''', (Jsonb([fact]), str(row[1]))
                            )
                accepted_or_synced += 1
    print({"pending_checked": pending_checked, "clear_pending_accepted": resolved_pending,
           "still_ambiguous": still_ambiguous, "ambiguous_quotes": ambiguous_quotes,
           "accepted_edges_synced": accepted_or_synced - resolved_pending})


if __name__ == "__main__":
    main()
