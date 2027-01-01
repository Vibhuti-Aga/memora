from fastapi import APIRouter, HTTPException, Request

from knowledge_assistant.services.health import (
    check_llm_runtime,
    check_neo4j,
    check_postgres,
)

router = APIRouter()


@router.get("/health")
def health(request: Request) -> dict[str, object]:
    settings = request.app.state.settings
    checks = {}
    failures = []
    for name, check in (
        ("postgres", check_postgres),
        ("neo4j", check_neo4j),
        ("llm_runtime", check_llm_runtime),
    ):
        try:
            checks[name] = check(settings)
        except Exception:
            checks[name] = {"status": "error"}
            failures.append(name)
    if failures:
        raise HTTPException(status_code=503, detail={"status": "unhealthy", "checks": checks})
    return {"status": "ok", "checks": checks}
