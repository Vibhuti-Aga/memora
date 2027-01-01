from __future__ import annotations

from uuid import UUID, uuid4

from neo4j import GraphDatabase

from knowledge_assistant.config import Settings
from knowledge_assistant.database import postgres_connection
from knowledge_assistant.services.extraction import workspace_ontology, normalize_relation_name


def get_graph(settings: Settings, entity_type: str | None = None, document_id: UUID | None = None) -> dict[str, list[dict]]:
    limit = settings.graph_node_limit
    with GraphDatabase.driver(settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password),
                              connection_timeout=settings.health_timeout_seconds) as driver:
        with driver.session() as session:
            nodes = list(session.run(
                """MATCH (entity:Entity)
                   WHERE coalesce(entity.owner,'legacy')=$owner AND ($entity_type IS NULL OR entity.type=$entity_type)
                   MATCH (chunk:Chunk)-[:MENTIONS]->(entity)
                   WHERE coalesce(chunk.owner,'legacy')=$owner AND ($document_id IS NULL OR chunk.doc_id=$document_id)
                   RETURN entity.entity_id AS entity_id, entity.canonical_name AS name,
                          entity.type AS type, collect(DISTINCT chunk.chunk_id)[0..$limit] AS chunk_ids
                   ORDER BY name LIMIT $limit""",
                owner=settings.owner, entity_type=entity_type, document_id=str(document_id) if document_id else None, limit=limit,
            ))
            node_ids = [record["entity_id"] for record in nodes]
            relations = [normalize_relation_name(name) for name in workspace_ontology(settings).relation_types]
            edges = list(session.run(
                """MATCH (source:Entity)-[relation]->(target:Entity)
                   WHERE source.entity_id IN $ids AND target.entity_id IN $ids
                     AND type(relation) IN $relations
                     AND ($document_id IS NULL OR EXISTS {
                         MATCH (c:Chunk) WHERE c.chunk_id=relation.evidence_chunk_id AND c.doc_id=$document_id
                     })
                   RETURN source.entity_id AS source, target.entity_id AS target,
                          type(relation) AS type, properties(relation) AS properties""",
                ids=node_ids, relations=relations, document_id=str(document_id) if document_id else None,
            )) if node_ids else []
    chunk_ids = list({chunk_id for record in nodes for chunk_id in record["chunk_ids"] if chunk_id})
    sources: dict[str, list[dict]] = {}
    if chunk_ids:
        schema = settings.postgres_schema
        with postgres_connection(settings) as connection:
            rows = connection.execute(
                f"""SELECT c.id,c.text,c.page,c.heading,d.id,d.title,d.original_filename,c.metadata
                    FROM \"{schema}\".chunks c JOIN \"{schema}\".documents d ON d.id=c.document_id
                    WHERE c.id=ANY(%s::uuid[])""", (chunk_ids,)
            ).fetchall()
        sources = {str(row[0]): {"chunk_id": str(row[0]), "text": row[1], "page": row[2],
                    "heading": row[3], "document_id": str(row[4]), "title": row[5],
                    "original_filename": row[6], "metadata": row[7]} for row in rows}
    edge_groups: dict[tuple, dict] = {}
    for record in edges:
        properties = dict(record["properties"])
        key = (
            record["source"], record["target"], record["type"],
            properties.get("temporal_status"), properties.get("valid_from"), properties.get("valid_to"),
        )
        group = edge_groups.setdefault(key, {
            "source": record["source"], "target": record["target"], "type": record["type"],
            "properties": {name: value for name, value in properties.items()
                           if name not in {"quote", "evidence_chunk_id"}},
            "quotes": [], "evidence_chunk_ids": [],
        })
        quote = properties.get("quote")
        chunk_id = properties.get("evidence_chunk_id")
        if quote and quote not in group["quotes"]:
            group["quotes"].append(quote)
        if chunk_id and chunk_id not in group["evidence_chunk_ids"]:
            group["evidence_chunk_ids"].append(chunk_id)

    grouped_edges = []
    for group in edge_groups.values():
        properties = group["properties"]
        properties["quotes"] = group["quotes"]
        properties["evidence_chunk_ids"] = group["evidence_chunk_ids"]
        properties["evidence_count"] = max(len(group["quotes"]), len(group["evidence_chunk_ids"]))
        grouped_edges.append({
            "source": group["source"], "target": group["target"], "type": group["type"],
            "properties": properties,
        })

    return {
        "nodes": [{"id": record["entity_id"], "name": record["name"], "type": record["type"],
                   "sources": [sources[item] for item in record["chunk_ids"] if item and item in sources]} for record in nodes],
        "edges": grouped_edges,
    }


def edit_graph_entity(settings: Settings, entity_id: str, name: str, entity_type: str) -> bool:
    name = " ".join(name.split())
    if not name or len(name) > 500:
        raise ValueError("Entity name must contain 1 to 500 characters.")
    if entity_type not in workspace_ontology(settings).entity_types:
        raise ValueError("Entity type is not configured in ontology.yaml.")
    with GraphDatabase.driver(settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password),
                              connection_timeout=settings.health_timeout_seconds) as driver:
        with driver.session() as session:
            result = session.run(
                "MATCH (e:Entity {entity_id:$id}) WHERE coalesce(e.owner,'legacy')=$owner "
                "SET e.canonical_name=$name,e.type=$type RETURN e.entity_id AS id",
                id=entity_id, owner=settings.owner, name=name, type=entity_type,
            ).single()
    return result is not None


def add_graph_relation(settings: Settings, source_id: str, target_id: str,
                       relation_type: str, quote: str = "") -> str:
    ontology = workspace_ontology(settings)
    canonical = {normalize_relation_name(item): item for item in ontology.relation_types}
    relation_type = canonical.get(normalize_relation_name(relation_type))
    if relation_type is None:
        raise ValueError("Relation type is not configured in ontology.yaml.")
    if source_id == target_id:
        raise ValueError("A relation must connect two different entities.")
    manual_id = str(uuid4())
    with GraphDatabase.driver(settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password),
                              connection_timeout=settings.health_timeout_seconds) as driver:
        with driver.session() as session:
            result = session.run(
                "MATCH (s:Entity {entity_id:$source}),(t:Entity {entity_id:$target}) "
                "WHERE coalesce(s.owner,'legacy')=$owner AND coalesce(t.owner,'legacy')=$owner "
                "CREATE (s)-[r:" + relation_type + " {manual_id:$manual_id,manual:true,quote:$quote,"
                "temporal_status:'not_applicable'}]->(t) RETURN r.manual_id AS id",
                source=source_id, target=target_id, owner=settings.owner, manual_id=manual_id,
                quote=quote.strip()[:5000],
            ).single()
    if result is None:
        raise ValueError("Both relation endpoints must exist in this workspace.")
    return manual_id


def delete_graph_relation(settings: Settings, source_id: str, target_id: str, relation_type: str) -> int:
    relation_type = normalize_relation_name(relation_type)
    allowed = {normalize_relation_name(item) for item in workspace_ontology(settings).relation_types}
    if relation_type not in allowed:
        raise ValueError("Relation type is not configured in ontology.yaml.")
    with GraphDatabase.driver(settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password),
                              connection_timeout=settings.health_timeout_seconds) as driver:
        with driver.session() as session:
            result = session.run(
                "MATCH (s:Entity {entity_id:$source})-[r]->(t:Entity {entity_id:$target}) "
                "WHERE coalesce(s.owner,'legacy')=$owner AND coalesce(t.owner,'legacy')=$owner "
                "AND type(r)=$type WITH collect(r) AS relations "
                "FOREACH (r IN relations | DELETE r) RETURN size(relations) AS deleted",
                source=source_id, target=target_id, owner=settings.owner, type=relation_type,
            ).single()
    return result["deleted"] if result else 0
