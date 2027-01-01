from pathlib import Path

from pydantic import Field, SecretStr, PrivateAttr
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    originals_bucket: str = Field(default="", alias="ORIGINALS_BUCKET")
    calendar_client_id: str = Field(default="", alias="CALENDAR_CLIENT_ID")
    calendar_client_secret: SecretStr = Field(default=SecretStr(""), alias="CALENDAR_CLIENT_SECRET")
    calendar_token_key: SecretStr = Field(default=SecretStr(""), alias="CALENDAR_TOKEN_KEY")
    calendar_redirect_uri: str = Field(default="http://127.0.0.1:8000/oauth2callback", alias="CALENDAR_REDIRECT_URI")
    _display_name: str | None = PrivateAttr(default=None)

    @property
    def display_name(self) -> str | None:
        return self._display_name

    _username: str | None = PrivateAttr(default=None)
    _owner: str = PrivateAttr(default="legacy")

    @property
    def username(self) -> str | None:
        return self._username

    @property
    def owner(self) -> str:
        return self._owner

    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8", extra="forbid")

    app_env: str = Field(alias="APP_ENV", min_length=1)
    api_host: str = Field(alias="API_HOST", min_length=1)
    api_port: int = Field(alias="API_PORT")
    streamlit_host: str = Field(alias="STREAMLIT_HOST", min_length=1)
    streamlit_port: int = Field(alias="STREAMLIT_PORT")
    api_request_timeout_seconds: float = Field(alias="API_REQUEST_TIMEOUT_SECONDS", gt=0)
    health_timeout_seconds: float = Field(alias="HEALTH_TIMEOUT_SECONDS", gt=0)
    postgres_host: str = Field(alias="POSTGRES_HOST", min_length=1)
    postgres_port: int = Field(alias="POSTGRES_PORT")
    postgres_db: str = Field(alias="POSTGRES_DB", min_length=1)
    postgres_user: str = Field(alias="POSTGRES_USER", min_length=1)
    postgres_password: str = Field(alias="POSTGRES_PASSWORD", min_length=1)
    postgres_schema: str = Field(alias="POSTGRES_SCHEMA", min_length=1, pattern=r"^[a-z_][a-z0-9_]*$")
    text_search_config: str = Field(alias="TEXT_SEARCH_CONFIG", min_length=1, pattern=r"^[a-z_][a-z0-9_]*$")
    checkpoint_schema: str = Field(alias="CHECKPOINT_SCHEMA", min_length=1, pattern=r"^[a-z_][a-z0-9_]*$")
    database_url: str = Field(alias="DATABASE_URL", min_length=1)
    neo4j_uri: str = Field(alias="NEO4J_URI", min_length=1)
    neo4j_user: str = Field(alias="NEO4J_USER", min_length=1)
    neo4j_password: str = Field(alias="NEO4J_PASSWORD", min_length=1)
    llm_provider: str = Field(alias="LLM_PROVIDER", pattern=r"^(ollama|google|groq)$")
    ollama_base_url: str = Field(alias="OLLAMA_BASE_URL", min_length=1)
    llm_model: str = Field(alias="LLM_MODEL", min_length=1)
    verifier_provider: str = Field(default="groq", alias="VERIFIER_PROVIDER", pattern=r"^(ollama|google|groq)$")
    verifier_model: str = Field(default="qwen/qwen3.8-27b", alias="VERIFIER_MODEL", min_length=1)
    google_api_key: SecretStr | None = Field(default=None, alias="GOOGLE_API_KEY")
    generation_api_key: SecretStr | None = Field(default=None, alias="GENERATION_API_KEY")
    groq_api_key: SecretStr | None = Field(default=None, alias="GROQ_API_KEY")
    whisper_api_key: SecretStr | None = Field(default=None, alias="WHISPER_API_KEY")
    whisper_model: str = Field(default="whisper-large-v3", alias="WHISPER_MODEL", min_length=1)
    llm_context_length: int = Field(alias="LLM_CONTEXT_LENGTH")
    llm_temperature: float = Field(alias="LLM_TEMPERATURE", ge=0, le=2)
    llm_timeout_seconds: float = Field(alias="LLM_TIMEOUT_SECONDS", gt=0)
    embedding_model: str = Field(alias="EMBEDDING_MODEL", min_length=1)
    embedding_dimension: int = Field(alias="EMBEDDING_DIMENSION")
    bge_query_prefix: str = Field(alias="BGE_QUERY_PREFIX", min_length=1)
    reranker_model: str = Field(alias="RERANKER_MODEL", min_length=1)
    similarity_chunk_threshold: float = Field(alias="SIMILARITY_CHUNK_THRESHOLD")
    similarity_aggregate_threshold: float = Field(alias="SIMILARITY_AGGREGATE_THRESHOLD")
    minimum_chunk_count: int = Field(alias="MINIMUM_CHUNK_COUNT")
    similarity_aggregate_method: str = Field(alias="SIMILARITY_AGGREGATE_METHOD", min_length=1)
    similarity_aggregate_top_k: int = Field(alias="SIMILARITY_AGGREGATE_TOP_K")
    llm_retry_count: int = Field(alias="LLM_RETRY_COUNT", gt=0)
    groq_min_request_interval_seconds: float = Field(default=12.2, alias="GROQ_MIN_REQUEST_INTERVAL_SECONDS", ge=0)
    langgraph_recursion_limit: int = Field(alias="LANGGRAPH_RECURSION_LIMIT")
    critique_max_iterations: int = Field(alias="CRITIQUE_MAX_ITERATIONS", gt=0)
    memory_brief_char_budget: int = Field(alias="MEMORY_BRIEF_CHAR_BUDGET")
    graph_node_limit: int = Field(alias="GRAPH_NODE_LIMIT")
    graph_traversal_depth: int = Field(alias="GRAPH_TRAVERSAL_DEPTH", ge=0)
    semantic_candidate_limit: int = Field(alias="SEMANTIC_CANDIDATE_LIMIT", gt=0)
    lexical_candidate_limit: int = Field(alias="LEXICAL_CANDIDATE_LIMIT", gt=0)
    graph_candidate_limit: int = Field(alias="GRAPH_CANDIDATE_LIMIT", gt=0)
    rrf_constant: int = Field(alias="RRF_CONSTANT", gt=0)
    rerank_candidate_limit: int = Field(alias="RERANK_CANDIDATE_LIMIT", gt=0)
    rerank_top_n: int = Field(alias="RERANK_TOP_N", gt=0)
    chunk_size_tokens: int = Field(alias="CHUNK_SIZE_TOKENS", gt=0)
    chunk_overlap_tokens: int = Field(alias="CHUNK_OVERLAP_TOKENS", ge=0)
    embedding_batch_size: int = Field(alias="EMBEDDING_BATCH_SIZE", gt=0)
    max_upload_bytes: int = Field(alias="MAX_UPLOAD_BYTES", gt=0)
    document_list_limit: int = Field(alias="DOCUMENT_LIST_LIMIT", gt=0)
