"""Run the configured graph, semantic, lexical and reranking paths without printing chunk text."""
import argparse

from knowledge_assistant.config import Settings
from knowledge_assistant.retrieval import RetrievalService


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("query")
    arguments = parser.parse_args()
    response = RetrievalService(Settings()).retrieve(arguments.query)
    print({
        "branch_counts": response.branch_counts,
        "result_count": len(response.results),
        "results": [
            {
                "chunk_id": str(result.chunk_id),
                "document_id": str(result.document_id),
                "title": result.title,
                "page": result.page,
                "heading": result.heading,
                "provenance": result.provenance,
                "semantic_score": result.semantic_score,
                "lexical_score": result.lexical_score,
                "rrf_score": result.rrf_score,
                "rerank_score": result.rerank_score,
                "text_length": len(result.text),
            }
            for result in response.results
        ],
    })


if __name__ == "__main__":
    main()
