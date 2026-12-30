import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class ConfigTests(unittest.TestCase):
    def test_settings_fail_fast_names_missing_variables(self) -> None:
        env = {key: value for key, value in os.environ.items() if not key.startswith(("APP_", "API_", "POSTGRES_", "CHECKPOINT_", "DATABASE_", "NEO4J_", "OLLAMA_", "LLM_", "EMBEDDING_", "BGE_", "RERANKER_", "SIMILARITY_", "MINIMUM_", "LANGGRAPH_", "MEMORY_", "GRAPH_"))}
        project_root = Path(__file__).resolve().parents[1]
        env["PYTHONPATH"] = str(project_root / "src")
        with tempfile.TemporaryDirectory() as isolated_cwd:
            result = subprocess.run(
                [sys.executable, "-c", "from knowledge_assistant.config import Settings; Settings(_env_file=None)"],
                cwd=isolated_cwd,
                env=env,
                capture_output=True,
                text=True,
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("APP_ENV", result.stderr)
        self.assertIn("POSTGRES_HOST", result.stderr)


if __name__ == "__main__":
    unittest.main()
