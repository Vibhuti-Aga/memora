"""HTTP contract checks without databases or provider calls."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from knowledge_assistant.routes import auth, documents, memory
from knowledge_assistant.routes.dependencies import get_settings
from knowledge_assistant.services import documents as document_service


class RouteTests(TestCase):
    def setUp(self):
        app = FastAPI()
        app.state.settings = SimpleNamespace(max_upload_bytes=128)
        for module in (auth, documents, memory):
            app.include_router(module.router)
        app.dependency_overrides[get_settings] = lambda: app.state.settings
        self.client = TestClient(app)

    @patch.dict("os.environ", MEMORA_DISABLE_REGISTRATION="1")
    def test_closed_registration(self):
        result = self.client.post("/auth/register", json={"username": "demo", "password": "fixture123"})
        self.assertEqual(result.status_code, 403)
        self.assertEqual(result.json()["detail"], "Registration is closed.")

    @patch.object(document_service, "ingest_bytes")
    def test_upload_and_paste_use_same_service(self, ingest):
        uid = str(uuid4())
        ingest.return_value = (uid, False, 1)
        first = self.client.post(
            "/documents", files={"file": ("a.txt", b"hello")}, data={"doc_type": "notes"}
        )
        self.assertEqual(first.status_code, 201)
        self.assertEqual(first.json()["id"], uid)
        ingest.return_value = (uid, True, 1)
        second = self.client.post("/documents/text", json={"title": "a", "text": "hello"})
        self.assertEqual(second.status_code, 200)
        self.assertTrue(second.json()["duplicate"])
        self.assertEqual(ingest.call_args_list[0], ingest.call_args_list[1])

    @patch("knowledge_assistant.repositories.memory.update_memory")
    def test_memory_patch_validation_and_missing_item(self, update):
        path = f"/memory/{uuid4()}"
        self.assertEqual(self.client.patch(path, json={"content": " "}).status_code, 422)
        update.assert_not_called()
        update.return_value = None
        self.assertEqual(self.client.patch(path, json={"content": " hello "}).status_code, 404)
        self.assertEqual(update.call_args.kwargs["content"], "hello")
