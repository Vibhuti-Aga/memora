"""Check document/chunk persistence without printing document text or secrets."""
import argparse
from uuid import UUID

from knowledge_assistant.config import Settings
from knowledge_assistant.database import postgres_connection


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("document_id", type=UUID)
    arguments = parser.parse_args()
    settings = Settings()
    schema = settings.postgres_schema
    with postgres_connection(settings) as connection:
        document = connection.execute(
            f'SELECT graph_sync_status FROM "{schema}".documents WHERE id = %s',
            (arguments.document_id,),
        ).fetchone()
        chunks = connection.execute(
            f"""SELECT count(*), min(vector_dims(embedding)), max(vector_dims(embedding))
                FROM \"{schema}\".chunks WHERE document_id = %s""",
            (arguments.document_id,),
        ).fetchone()
    if document is None:
        raise LookupError(f"No document found for id {arguments.document_id}")
    print(
        {
            "document_id": str(arguments.document_id),
            "graph_sync_status": document[0],
            "chunk_count": chunks[0],
            "embedding_dimensions": [chunks[1], chunks[2]],
        }
    )


if __name__ == "__main__":
    main()
