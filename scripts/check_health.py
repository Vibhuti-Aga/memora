"""Report service health without printing credentials or exception details."""
from fastapi.testclient import TestClient

from knowledge_assistant.api import app


def main() -> None:
    with TestClient(app) as client:
        response = client.get("/health")
        body = response.json()
        checks = body.get("checks", body.get("detail", {}).get("checks", {}))
        print({"http_status": response.status_code, "checks": {name: check["status"] for name, check in checks.items()}})


if __name__ == "__main__":
    main()
