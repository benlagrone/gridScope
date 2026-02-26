#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [[ -d "$ROOT_DIR/venv" ]]; then
  # shellcheck disable=SC1091
  source "$ROOT_DIR/venv/bin/activate"
fi

UI_DEFAULT_CONFIG="${UI_DEFAULT_CONFIG:-config.real.tx.yaml}"
UI_TARGET_CAPACITY_MW="${UI_TARGET_CAPACITY_MW:-25}"
UI_UTILITY_CAPACITY_PATH="${UI_UTILITY_CAPACITY_PATH:-real_outputs/utility_capacity_enrichment.csv}"
UI_PORT="${UI_PORT:-8501}"

export UI_DEFAULT_CONFIG
export UI_TARGET_CAPACITY_MW
export UI_UTILITY_CAPACITY_PATH

exec streamlit run ui_app.py \
  --server.address 0.0.0.0 \
  --server.port "$UI_PORT"
