"""Exercise the graph extraction schema against one stored chunk without writing Neo4j."""
import argparse
from uuid import UUID

from knowledge_assistant.config import Settings
from knowledge_assistant.database import postgres_connection
from knowledge_assistant.extraction import load_ontology
from knowledge_assistant.graph_sync import DocumentGraphSyncService


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("document_id", type=UUID)
    arguments = parser.parse_args()
    settings = Settings()
    schema = settings.postgres_schema
    with postgres_connection(settings) as connection:
        row = connection.execute(
            f'SELECT ordinal, text FROM "{schema}".chunks WHERE document_id = %s ORDER BY ordinal LIMIT 1',
            (arguments.document_id,),
        ).fetchone()
    if row is None:
        raise LookupError(f"Document {arguments.document_id} has no chunks")
    result = DocumentGraphSyncService(settings)._extract(row[1], load_ontology())
    print(
        {
            "model": settings.llm_model,
            "context_length": settings.llm_context_length,
            "chunk_ordinal": row[0],
            "entities": len(result.entities),
            "relations": len(result.relations),
            "quotes_are_verbatim": all(relation.quote in row[1] for relation in result.relations),
        }
    )


if __name__ == "__main__":
    main()
