import json
import threading
import time
from knowledge_assistant.config import Settings

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
_GROQ_PACE_LOCK = threading.Lock()
_GROQ_LAST_REQUEST_AT = 0.0


def _pace_groq(settings: Settings) -> None:
    global _GROQ_LAST_REQUEST_AT
    with _GROQ_PACE_LOCK:
        wait = settings.groq_min_request_interval_seconds - (time.monotonic() - _GROQ_LAST_REQUEST_AT)
        if wait > 0:
            time.sleep(wait)
        _GROQ_LAST_REQUEST_AT = time.monotonic()


def groq_key(settings: Settings) -> str:
    if not settings.groq_api_key or not settings.groq_api_key.get_secret_value():
        raise ValueError("GROQ_API_KEY is required when LLM_PROVIDER=groq")
    return settings.groq_api_key.get_secret_value()


def structured_chat(settings: Settings, schema: type, *, model_name: str | None = None):
    model_name = model_name or settings.llm_model
    if settings.llm_provider == "groq":
        from langchain_openai import ChatOpenAI

        model = ChatOpenAI(
            model=model_name, base_url=GROQ_BASE_URL, api_key=groq_key(settings),
            temperature=settings.llm_temperature, timeout=settings.llm_timeout_seconds,
            max_retries=0, use_responses_api=False,
            # Graph extraction needs room for JSON facts; keep GPT-OSS reasoning
            # concise so its internal reasoning does not consume the output budget.
            reasoning_effort="low", max_completion_tokens=4096,
        )
        from langchain_core.runnables import RunnableLambda

        instructions = "Extract the requested facts. Return empty arrays when no facts are supported."

        def prepare_messages(prompt):
            _pace_groq(settings)
            return [("system", instructions), ("human", prompt)]

        return RunnableLambda(prepare_messages) | model.with_structured_output(
            schema, method="json_schema", strict=True
        )
    if settings.llm_provider == "google":
        if not settings.google_api_key or not settings.google_api_key.get_secret_value():
            raise ValueError("GOOGLE_API_KEY is required when LLM_PROVIDER=google")
        from langchain_google_genai import ChatGoogleGenerativeAI

        model = ChatGoogleGenerativeAI(
            model=model_name, google_api_key=settings.google_api_key.get_secret_value(),
            temperature=settings.llm_temperature, max_retries=0, timeout=settings.llm_timeout_seconds,
        )
    else:
        from langchain_ollama import ChatOllama

        model = ChatOllama(model=model_name, base_url=settings.ollama_base_url,
                           num_ctx=settings.llm_context_length, temperature=settings.llm_temperature)
    return model.with_structured_output(schema)
