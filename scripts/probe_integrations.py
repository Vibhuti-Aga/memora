"""Inspect real installed integration APIs without downloading models or starting services."""
from importlib import import_module, metadata
from inspect import signature


PROBES = {
    "chat structured output": ("langchain_ollama", "ChatOllama", "with_structured_output"),
    "Hugging Face embeddings": ("langchain_huggingface", "HuggingFaceEmbeddings", "embed_query"),
    "cross encoder reranker": ("langchain_classic.retrievers.document_compressors.cross_encoder_rerank", "CrossEncoderReranker", "compress_documents"),
    "contextual compression retriever": ("langchain_classic.retrievers.contextual_compression", "ContextualCompressionRetriever", "invoke"),
    "text document loading": ("langchain_community.document_loaders", "TextLoader", "load"),
    "PDF document loading": ("langchain_community.document_loaders", "PyMuPDFLoader", "load"),
    "token text splitting": ("langchain_text_splitters", "RecursiveCharacterTextSplitter", "split_documents"),
    "embedding-tokenizer splitter factory": ("langchain_text_splitters", "RecursiveCharacterTextSplitter", "from_huggingface_tokenizer"),
    "Postgres vector store": ("langchain_postgres", "PGVectorStore", "create_sync"),
    "RRF ensemble": ("langchain_classic.retrievers", "EnsembleRetriever", "invoke"),
    "Neo4j graph": ("langchain_neo4j", "Neo4jGraph", "query"),
    "Neo4j graph writes": ("langchain_neo4j", "Neo4jGraph", "add_graph_documents"),
    "LLM graph transformer": ("langchain_experimental.graph_transformers", "LLMGraphTransformer", "convert_to_graph_documents"),
    "LangGraph state graph": ("langgraph.graph", "StateGraph", "compile"),
    "Postgres checkpoint saver": ("langgraph.checkpoint.postgres", "PostgresSaver", "setup"),
    "pyvis graph rendering": ("pyvis.network", "Network", "add_edge"),
}


def main() -> int:
    failed = []
    for label, (module_name, class_name, method_name) in PROBES.items():
        try:
            module = import_module(module_name)
            cls = getattr(module, class_name)
            method = getattr(cls, method_name)
            top_package = module_name.split(".")[0].replace("_", "-")
            try:
                version = metadata.version(top_package)
            except metadata.PackageNotFoundError:
                version = "distribution name differs"
            print(f"PASS {label}: {module_name}.{class_name}{signature(cls)}; {method_name}{signature(method)} (version {version})")
        except (ImportError, AttributeError, ValueError) as exc:
            failed.append(label)
            print(f"UNAVAILABLE {label}: {type(exc).__name__}: {exc}")
    print(f"Summary: {len(PROBES) - len(failed)} available, {len(failed)} unavailable")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
