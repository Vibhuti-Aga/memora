from urllib.error import URLError
from urllib.request import Request, urlopen

from knowledge_assistant.config import Settings
from knowledge_assistant.database import postgres_connection


def check_postgres(settings: Settings) -> dict[str, str]:
    with postgres_connection(settings) as conn:
        conn.execute("SELECT 1")
    return {"status": "ok"}


def check_neo4j(settings: Settings) -> dict[str, str]:
    from neo4j import GraphDatabase

    with GraphDatabase.driver(
        settings.neo4j_uri,
        auth=(settings.neo4j_user, settings.neo4j_password),
        connection_timeout=settings.health_timeout_seconds,
    ) as driver:
        driver.verify_connectivity()
    return {"status": "ok"}


def check_llm_runtime(settings: Settings) -> dict[str, str]:
    if settings.llm_provider == "groq":
        from openai import OpenAI
        from knowledge_assistant.integrations.llm import GROQ_BASE_URL, groq_key

        with OpenAI(base_url=GROQ_BASE_URL, api_key=groq_key(settings),
                    timeout=settings.health_timeout_seconds, max_retries=0) as client:
            if not any(model.id == settings.llm_model for model in client.models.list()):
                raise RuntimeError("Configured model unavailable on Groq")
        return {"status": "ok", "provider": "groq", "model": settings.llm_model}
    if settings.llm_provider == "google":
        if settings.google_api_key is None or not settings.google_api_key.get_secret_value():
            raise RuntimeError("GOOGLE_API_KEY is required when LLM_PROVIDER=google")
        try:
            model_name = settings.llm_model.removeprefix("models/")
            request = Request(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}",
                headers={"x-goog-api-key": settings.google_api_key.get_secret_value()},
            )
            with urlopen(request, timeout=settings.health_timeout_seconds) as response:
                if response.status != 200:
                    raise RuntimeError(f"Google returned HTTP {response.status}")
        except Exception as exc:
            raise RuntimeError(f"Google GenAI health check failed: {type(exc).__name__}: {exc}") from exc
        return {"status": "ok", "provider": "google", "model": settings.llm_model}
    url = settings.ollama_base_url.rstrip("/") + "/api/tags"
    try:
        with urlopen(url, timeout=settings.health_timeout_seconds) as response:
            if response.status != 200:
                raise RuntimeError(f"Ollama returned HTTP {response.status}")
    except (URLError, TimeoutError) as exc:
        raise RuntimeError(f"Ollama health check failed: {exc}") from exc
    return {"status": "ok", "provider": "ollama", "model": settings.llm_model}
