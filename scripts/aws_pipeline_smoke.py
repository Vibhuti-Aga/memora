"""Live synthetic smoke test. Uses real S3, temporary SQS and the configured LLM."""
import secrets
from uuid import uuid4

import boto3
from fastapi.testclient import TestClient

from knowledge_assistant.api import app
from knowledge_assistant.services.auth import scoped_settings
from knowledge_assistant.database import postgres_connection
from knowledge_assistant.workers import consume_one, publish_one
from knowledge_assistant.services.originals import upload_one


def verify():
    name = "probe_" + uuid4().hex
    session = boto3.Session(profile_name="memora", region_name="ap-south-1")
    sqs = session.client("sqs")
    with TestClient(app) as client:
        base = app.state.settings
        if not base.originals_bucket:
            raise RuntimeError("Set ORIGINALS_BUCKET before running this test")
        schema = base.postgres_schema
        response = client.post("/auth/register", json={"username": name, "password": secrets.token_urlsafe()})
        response.raise_for_status()
        headers = {"Authorization": "Bearer " + response.json()["token"]}
        with postgres_connection(base) as conn:
            uid, = conn.execute(f'SELECT id FROM "{schema}".accounts WHERE username=%s', (name,)).fetchone()
        scoped = scoped_settings(base, uid, False, name)
        doc = None
        try:
            text = "Mira Patel works at Cedar Lantern Labs in Pune. Mira Patel joined Cedar Lantern Labs in 2022."
            response = client.post("/documents/text", headers=headers,
                                   json={"title": name, "text": text, "doc_type": "test"})
            response.raise_for_status()
            doc = response.json()["id"]
            if not upload_one(scoped):
                raise RuntimeError("Missing staged original")
            download = client.get(f"/documents/{doc}/original", headers=headers)
            download.raise_for_status()
            if download.content != text.encode():
                raise RuntimeError("S3 original mismatch")
            print("Ingestion and S3 round trip passed", flush=True)
            url = sqs.create_queue(QueueName="memora-" + name,
                                   Attributes={"SqsManagedSseEnabled": "true", "VisibilityTimeout": "1800"})["QueueUrl"]
            try:
                if not publish_one(scoped, sqs, url):
                    raise RuntimeError("Missing outbox job")
                consume_one(base, sqs, url)
                result = client.get("/documents", headers=headers).json()[0]
                if result["graph_sync_status"] != "synced":
                    raise RuntimeError("Graph sync did not finish successfully")
                graph = client.get("/graph", headers=headers)
                graph.raise_for_status()
                if not graph.json()["nodes"]:
                    raise RuntimeError("No graph nodes returned")
                print("SQS delivery and graph read passed")
            finally:
                sqs.delete_queue(QueueUrl=url)
        finally:
            if doc:
                client.delete(f"/documents/{doc}", headers=headers).raise_for_status()
            with postgres_connection(base) as conn:
                conn.execute(f'DROP SCHEMA IF EXISTS "{scoped.checkpoint_schema}" CASCADE')
                conn.execute(f'DROP SCHEMA "{scoped.postgres_schema}" CASCADE')
                conn.execute(f'DELETE FROM "{schema}".accounts WHERE id=%s AND username=%s', (uid, name))
            print("Removed synthetic workspace")


if __name__ == "__main__":
    verify()
