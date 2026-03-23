#!/bin/sh
set -eu

PORT="${PORT:-8090}"

exec ./.venv/bin/python -m uvicorn gridscope_external_api.app:app --host 0.0.0.0 --port "$PORT"
