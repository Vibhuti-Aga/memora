from unittest import TestCase
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from knowledge_assistant.config import Settings
from knowledge_assistant.routes.dependencies import get_settings
from knowledge_assistant.routes.voice import router


class VoiceTests(TestCase):
    def setUp(self):
        self.app = FastAPI()
        self.app.include_router(router)
        self.client = TestClient(self.app)
        self.settings = Settings(WHISPER_API_KEY="test-voice", MAX_UPLOAD_BYTES=16)
        self.app.state.settings = self.settings

    def send(self, name="clip.wav", data=b"fixture"):
        return self.client.post("/voice/transcribe", files={"file": (name, data)})

    @patch("knowledge_assistant.services.voice.OpenAI")
    def test_auth_and_validation(self, model):
        self.assertEqual(self.send().status_code, 401)
        self.app.dependency_overrides[get_settings] = lambda: self.settings
        self.assertEqual(self.send("clip.txt").status_code, 415)
        self.assertEqual(self.send(data=b"").status_code, 422)
        self.assertEqual(self.send(data=b"x"*17).status_code, 413)
        model.assert_not_called()

    @patch("knowledge_assistant.services.voice.OpenAI")
    def test_transcript(self, model):
        self.app.dependency_overrides[get_settings] = lambda: self.settings
        create = model.return_value.__enter__.return_value.audio.transcriptions.create
        create.return_value.text = "  Voice note  "
        self.assertEqual(self.send().json(), {"text": "Voice note"})
        self.assertEqual(model.call_args.kwargs["api_key"], "test-voice")
        self.assertEqual(create.call_args.kwargs["model"], self.settings.whisper_model)
        create.return_value.text = ""
        self.assertEqual(self.send().status_code, 422)
