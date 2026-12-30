import hashlib
import secrets
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from knowledge_assistant.api import app
from knowledge_assistant.auth import scoped_settings
from knowledge_assistant.database import postgres_connection
from knowledge_assistant.extraction import EntityFact, ExtractionResult, RelationFact
from knowledge_assistant.graph_sync import DocumentGraphSyncService
from knowledge_assistant.ingestion import PreparedChunk, persist_document
from knowledge_assistant.retrieval import RetrievalService


class AccountTests(unittest.TestCase):
    def test_api_and_storage_isolation(self):
        with patch("knowledge_assistant.api.graph_worker_loop"), TestClient(app) as client:
            base = app.state.settings
            schema = base.postgres_schema
            users, documents = [], []
            password = secrets.token_urlsafe(6)
            try:
                for path in ("/documents", "/graph", "/memory", "/graph/reviews", "/auth/me"):
                    self.assertEqual(client.get(path).status_code, 401)
                short = {"username": "test_" + uuid4().hex, "password": password[:7]}
                self.assertEqual(client.post("/auth/register", json=short).status_code, 422)
                invalid = {"username": "test_" + uuid4().hex, "password": password, "claim_code": "unused"}
                self.assertEqual(client.post("/auth/register", json=invalid).status_code, 422)
                for _ in range(2):
                    name = "test_" + uuid4().hex
                    body = {"username": name, "password": password}
                    response = client.post("/auth/register", json=body)
                    self.assertEqual(response.status_code, 201, response.status_code)
                    headers = {"Authorization": "Bearer " + response.json()["token"]}
                    with postgres_connection(base) as conn:
                        uid, legacy = conn.execute(f'SELECT id,legacy FROM "{schema}".accounts WHERE username=%s',
                                                   (name,)).fetchone()
                    self.assertFalse(legacy)
                    settings = scoped_settings(base, uid, legacy)
                    users.append((headers, settings, uid))
                    self.assertEqual(client.get("/documents", headers=headers).json(), [])
                    self.assertEqual(client.get("/graph", headers=headers).json()["nodes"], [])
                    self.assertEqual(client.get("/memory", headers=headers).json(), [])
                (a, first, _), (b, second, _) = users
                self.assertNotEqual(first.checkpoint_schema, second.checkpoint_schema)
                self.assertEqual(client.post("/auth/login", json={**body, "password": "wrong"}).status_code, 401)
                self.assertEqual(client.post("/auth/login", json=body).status_code, 200)
                self.assertEqual(client.post("/auth/register", json=body).status_code, 409)
                from knowledge_assistant.graph_jobs import _workspace_settings
                workers = {w.owner: w for w in _workspace_settings(base)}
                text = "I work for ExampleOrg."
                for settings in (first, second):
                    doc, duplicate = persist_document(settings, title="Personal note", doc_type="test",
                        original_filename="note.txt", tags=[], document_date=None,
                        content_hash=hashlib.sha256(text.encode()).hexdigest(),
                        chunks=[PreparedChunk(0, text, None, None, 4, [0.1]*settings.embedding_dimension)])
                    self.assertFalse(duplicate)
                    worker = workers[settings.owner]
                    headers = a if settings is first else b
                    self.assertEqual(worker.username, client.get("/auth/me", headers=headers).json()["username"])
                    service = DocumentGraphSyncService(worker)
                    service.verifier = unittest.mock.Mock(invoke=lambda prompt: {})
                    documents.append((service, doc))
                    cid = service._load_document(doc)[1][0]["chunk_id"]
                    service._extract = lambda *args: ExtractionResult(
                        entities=[EntityFact(canonical_name="ExampleOrg", type="Organization", evidence_chunk_id=cid)],
                        relations=[RelationFact(source="@narrator", target="ExampleOrg", relation_type="WORKS_FOR",
                            relation_description="employer", quote=text, evidence_chunk_id=cid, temporal_status="current")])
                    with patch("knowledge_assistant.graph_sync.MemoryService.consolidate", return_value={}):
                        service.sync_document(doc)
                        metadata = service._load_document(doc)[0]["metadata"]
                        self.assertEqual(metadata["narrator"], worker.username)
                        self.assertTrue(metadata["narrator_fallback"])
                        self.assertEqual(service._prepare({"document_id": doc})["narrator"], worker.username)
                        self.assertEqual(service._prepare({"document_id": doc, "narrator": "Sample Person"})["narrator"],
                                         "Sample Person")
                    if settings is first:
                        with postgres_connection(settings) as conn:
                            mid = conn.execute(f"""INSERT INTO "{settings.postgres_schema}".memory_items
                                (content,category,source_chunk_ids) VALUES ('Private note','personal_fact',ARRAY[%s]::uuid[])
                                RETURNING id""", (cid,)).fetchone()[0]
                        self.assertEqual(client.delete(f"/memory/{mid}", headers=b).status_code, 404)
                        self.assertEqual(client.get("/memory", headers=b).json(), [])
                        self.assertEqual(len(client.get("/memory", headers=a).json()), 1)
                        self.assertEqual(client.delete(f"/documents/{doc}", headers=b).status_code, 404)
                        self.assertEqual(client.post(f"/documents/{doc}/retry-sync", headers=b).status_code, 404)
                        self.assertEqual(client.get("/graph", headers=b).json()["nodes"], [])
                    retrieval = RetrievalService.__new__(RetrievalService)
                    retrieval.settings = settings
                    self.assertEqual(retrieval._graph_chunk_ids("ExampleOrg"), [cid])
                self.assertEqual(client.patch("/auth/me", headers=a, json={"display_name": " "}).status_code, 422)
                self.assertEqual(client.patch("/auth/me", headers=a, json={"display_name": " Angelina "}).status_code, 200)
                self.assertEqual(client.get("/auth/me", headers=a).json()["display_name"], "Angelina")
                self.assertIsNone(client.get("/auth/me", headers=b).json()["display_name"])
                worker = next(w for w in _workspace_settings(base) if w.owner == first.owner)
                self.assertEqual(worker.display_name, "Angelina")
                service = DocumentGraphSyncService(worker)
                with patch.object(service, "_load_document", return_value=(
                        {"metadata": {}}, [{"chunk_id": "new", "text": "I love dancing."}])):
                    self.assertEqual(service._prepare({"document_id": "new"})["narrator"], "Angelina")
                graphs = [client.get("/graph", headers=h).json() for h in (a, b)]
                for graph in graphs:
                    self.assertEqual(len(graph["nodes"]), 2)
                    self.assertEqual(len(graph["edges"]), 1)
                self.assertTrue({n["id"] for n in graphs[0]["nodes"]}.isdisjoint(n["id"] for n in graphs[1]["nodes"]))
                thread_id = str(uuid4())
                with patch("knowledge_assistant.generation.CritiqueService") as critique, patch(
                        "knowledge_assistant.generation.structured_chat") as chat:
                    from knowledge_assistant.generation import ChatService, GeneratedAnswer
                    from types import SimpleNamespace
                    critique.return_value.run.return_value = SimpleNamespace(
                        chunks=[], critique_trace=[], insufficient_context=True)
                    chat.return_value.invoke.return_value = GeneratedAnswer(answer="Unknown")
                    for settings in (first, second):
                        ChatService(settings).chat_once(settings.owner, None, thread_id)
                        with postgres_connection(settings) as conn:
                            rows = conn.execute(f'SELECT checkpoint FROM "{settings.checkpoint_schema}".checkpoints '
                                                'WHERE thread_id=%s', (thread_id,)).fetchall()
                            self.assertTrue(rows)
                            self.assertIn(settings.owner, str(rows))
                            other = first if settings is second else second
                            self.assertNotIn(other.owner, str(rows))
                self.assertEqual(client.post("/auth/logout", headers=a).status_code, 204)
                self.assertEqual(client.get("/documents", headers=a).status_code, 401)
                self.assertEqual(client.get("/documents", headers=b).status_code, 200)
                with postgres_connection(base) as conn:
                    conn.execute(f'UPDATE "{schema}".sessions SET expires_at=now() WHERE account_id=%s', (users[1][2],))
                self.assertEqual(client.get("/documents", headers=b).status_code, 401)
            finally:
                for service, doc in documents:
                    service.delete_graph_document(doc)
                for _, settings, uid in users:
                    self.assertEqual(settings.postgres_schema, "u_" + uid.hex)
                    with postgres_connection(base) as conn:
                        conn.execute(f'DROP SCHEMA IF EXISTS "{settings.checkpoint_schema}" CASCADE')
                        conn.execute(f'DROP SCHEMA "{settings.postgres_schema}" CASCADE')
                        conn.execute(f'DELETE FROM "{schema}".accounts WHERE id=%s', (uid,))
