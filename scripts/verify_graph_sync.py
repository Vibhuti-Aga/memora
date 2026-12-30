"""Run graph extraction/sync for a persisted document and print only aggregate stats."""
import argparse
from uuid import UUID

from fastapi.testclient import TestClient

from knowledge_assistant.api import app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("document_id", type=UUID)
    arguments = parser.parse_args()
    with TestClient(app) as client:
        response = client.post(f"/documents/{arguments.document_id}/retry-sync")
        if response.status_code != 200:
            raise RuntimeError(f"Graph sync returned HTTP {response.status_code}: {response.text}")
        print(response.json())


if __name__ == "__main__":
    main()
