import unittest
from unittest.mock import patch

from knowledge_assistant.config import Settings
from knowledge_assistant.services.generation import ChatService


class GenerationKeyTests(unittest.TestCase):
    @patch("knowledge_assistant.services.generation.structured_chat")
    def test_generation_override_does_not_change_shared_settings(self, factory):
        service = ChatService.__new__(ChatService)
        for key, expected in [("secondary", "secondary"), ("", "primary")]:
            service.settings = Settings(LLM_PROVIDER="groq", GROQ_API_KEY="primary", GENERATION_API_KEY=key)
            service._make_chat_model()
            self.assertEqual(factory.call_args.args[0].groq_api_key.get_secret_value(), expected)
            self.assertEqual(service.settings.groq_api_key.get_secret_value(), "primary")
