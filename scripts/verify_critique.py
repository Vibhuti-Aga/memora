"""Exercise the configured retrieval and context critique loop without printing source text."""
import argparse

from knowledge_assistant.config import Settings
from knowledge_assistant.critique import CritiqueService


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("query")
    arguments = parser.parse_args()
    result = CritiqueService(Settings()).run(arguments.query)
    print({
        "iteration_count": len(result.critique_trace),
        "insufficient_context": result.insufficient_context,
        "result_chunk_count": len(result.chunks),
        "critique_trace": result.critique_trace,
    })


if __name__ == "__main__":
    main()
