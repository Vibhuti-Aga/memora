"""Print labelled-query similarity distributions and a threshold suggestion; never edits config."""
import argparse
import json
from pathlib import Path
from uuid import UUID

import numpy as np
from pgvector import Vector
from pgvector.psycopg import register_vector

from knowledge_assistant.config import Settings
from knowledge_assistant.database import postgres_connection
from knowledge_assistant.ingestion import BGEEmbeddings


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("labelled_queries", type=Path, help="JSONL with query and relevant_chunk_ids fields")
    arguments = parser.parse_args()
    settings = Settings()
    embeddings = BGEEmbeddings(settings)
    records = [json.loads(line) for line in arguments.labelled_queries.read_text(encoding="utf-8").splitlines() if line.strip()]
    all_scores: list[float] = []
    per_query: list[dict[str, object]] = []
    schema = settings.postgres_schema
    with postgres_connection(settings) as connection:
        register_vector(connection)
        for index, record in enumerate(records, start=1):
            query = str(record["query"])
            relevant_ids = [UUID(value) for value in record["relevant_chunk_ids"]]
            query_vector = Vector(embeddings.embed_query(query))
            rows = connection.execute(
                f'SELECT id, embedding FROM "{schema}".chunks WHERE id = ANY(%s::uuid[])',
                (relevant_ids,),
            ).fetchall()
            scores = [
                float(np.dot(query_vector.to_list(), row[1].to_list() if isinstance(row[1], Vector) else list(row[1])))
                for row in rows
            ]
            all_scores.extend(scores)
            per_query.append({"query_index": index, "labelled_relevant": len(relevant_ids), "found": len(scores),
                              "min": min(scores) if scores else None, "max": max(scores) if scores else None})
    if not all_scores:
        raise ValueError("No labelled relevant chunk IDs were found in Postgres")
    values = np.asarray(all_scores)
    print({
        "query_count": len(records),
        "labelled_relevant_chunks_found": len(all_scores),
        "similarity_percentiles": {str(percentile): float(np.percentile(values, percentile)) for percentile in (5, 10, 25, 50, 75, 90, 95)},
        "suggested_chunk_threshold_p10": float(np.percentile(values, 10)),
        "per_query": per_query,
        "config_written": False,
    })


if __name__ == "__main__":
    main()
