from knowledge_assistant.config import Settings
from knowledge_assistant.ingestion import BGEEmbeddings


def main() -> None:
    settings = Settings()
    embeddings = BGEEmbeddings(settings)
    print(f"model={settings.embedding_model}")
    print(f"dimension={embeddings.dimension}")
    print(f"max_sequence_length={embeddings.max_sequence_length}")
    print(f"configured_chunk_tokens={settings.chunk_size_tokens}")
    print(f"query_prefix_length={len(settings.bge_query_prefix)}")


if __name__ == "__main__":
    main()
