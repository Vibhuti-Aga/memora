#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="$PWD/src"
python_bin="${MEMORA_PYTHON:-$PWD/.venv/bin/python}"
case "${1:-}" in
  api) exec "$python_bin" -m uvicorn knowledge_assistant.api:app --host 127.0.0.1 --port 8000 --no-access-log ;;
  web) cd web; exec node node_modules/next/dist/bin/next start --hostname 127.0.0.1 --port 3000 ;;
  publish|consume|reminders|originals) exec "$python_bin" -m knowledge_assistant.workers "$1" ;;
  *) echo 'Expected api, web, publish, consume, originals or reminders' >&2; exit 2 ;;
esac
