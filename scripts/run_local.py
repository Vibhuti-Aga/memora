"""Launch FastAPI and Streamlit together for local development."""
from __future__ import annotations

import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen

from knowledge_assistant.config import Settings


def main() -> int:
    settings = Settings()
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(root / "src")}
    api_host = settings.api_host
    api_connect_host = "127.0.0.1" if api_host in {"0.0.0.0", "::"} else api_host
    api_base = f"http://{api_connect_host}:{settings.api_port}"
    with socket.socket() as probe:
        if probe.connect_ex((settings.streamlit_host, settings.streamlit_port)) == 0:
            raise RuntimeError(
                f"STREAMLIT_PORT {settings.streamlit_port} is already in use. Stop the existing Streamlit process, then retry."
            )
    api_process = None
    owns_api = False
    try:
        try:
            with urlopen(f"{api_base}/openapi.json", timeout=1):
                print(f"Using existing FastAPI at {api_base}")
        except (URLError, TimeoutError):
            api_process = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "knowledge_assistant.api:app",
                 "--host", api_host, "--port", str(settings.api_port), "--no-access-log"], cwd=root, env=env
            )
            owns_api = True
            for _ in range(60):
                if api_process.poll() is not None:
                    raise RuntimeError(f"FastAPI exited with status {api_process.returncode}")
                try:
                    with urlopen(f"{api_base}/openapi.json", timeout=1):
                        break
                except (URLError, TimeoutError):
                    time.sleep(0.5)
            else:
                raise TimeoutError(f"FastAPI did not become ready at {api_base}")
        print(f"FastAPI: {api_base}")
        print(f"Streamlit: http://{settings.streamlit_host}:{settings.streamlit_port}")
        ui_process = subprocess.Popen(
            [sys.executable, "-m", "streamlit", "run", "src/knowledge_assistant/streamlit_app.py",
             "--server.address", settings.streamlit_host, "--server.port", str(settings.streamlit_port)],
            cwd=root, env=env,
        )
        return ui_process.wait()
    except KeyboardInterrupt:
        return 130
    finally:
        if owns_api and api_process is not None and api_process.poll() is None:
            api_process.terminate()
            try:
                api_process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                api_process.kill()
                api_process.wait()


if __name__ == "__main__":
    raise SystemExit(main())
