"""Exercise configured Ollama structured output with a schema-constrained reply."""
import os
from pathlib import Path
from pydantic import BaseModel
from langchain_ollama import ChatOllama


class ProbeResult(BaseModel):
    available: bool
    model_name: str


def main() -> None:
    model_name = os.environ["LLM_MODEL"]
    base_url = os.environ["OLLAMA_BASE_URL"]
    context_length = int(os.environ["LLM_CONTEXT_LENGTH"])
    chat = ChatOllama(model=model_name, base_url=base_url, num_ctx=context_length, temperature=0)
    structured = chat.with_structured_output(ProbeResult)
    prompt = Path("prompts/probe_model.txt").read_text(encoding="utf-8").format(model_name=model_name)
    result = structured.invoke(prompt)
    validated = ProbeResult.model_validate(result)
    if validated.model_name != model_name:
        raise ValueError(f"Structured output model_name mismatch: expected {model_name!r}, got {validated.model_name!r}")
    print(validated.model_dump_json())


if __name__ == "__main__":
    main()
