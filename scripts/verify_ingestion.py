"""Upload one real local document through the API and report stored IDs/counts."""
import argparse
from pathlib import Path

from fastapi.testclient import TestClient

from knowledge_assistant.api import app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("--doc-type", required=True)
    parser.add_argument("--title")
    arguments = parser.parse_args()
    path = arguments.path
    if not path.is_file():
        raise FileNotFoundError(path)
    data = {"doc_type": arguments.doc_type}
    if arguments.title is not None:
        data["title"] = arguments.title
    with TestClient(app) as client, path.open("rb") as source:
        response = client.post(
            "/documents",
            files={"file": (path.name, source, "application/octet-stream")},
            data=data,
        )
        if response.status_code not in (200, 201):
            raise RuntimeError(f"Document ingestion returned HTTP {response.status_code}: {response.text}")
        created = response.json()
        listed = client.get("/documents")
        listed.raise_for_status()
        matches = [document for document in listed.json() if document["id"] == created["id"]]
        print(
            {
                "http_status": response.status_code,
                "document_id": created["id"],
                "duplicate": created["duplicate"],
                "chunk_count": created["chunk_count"],
                "graph_sync_status": created["graph_sync_status"],
                "listed_record_found": bool(matches),
            }
        )
        if not matches:
            raise RuntimeError("The uploaded document was not returned by GET /documents")


if __name__ == "__main__":
    main()
