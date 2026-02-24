#!/bin/sh
set -eu

MODE="${APP_MODE:-run}"
CONFIG="${CONFIG_PATH:-/app/config.yaml}"
LEVEL="${LOG_LEVEL:-INFO}"
UI_PORT="${UI_PORT:-8501}"
API_PORT="${API_PORT:-8080}"

if [ "$MODE" = "run" ] || [ "$MODE" = "schedule" ]; then
  if [ ! -f "$CONFIG" ]; then
    echo "Config file not found at $CONFIG"
    echo "Set CONFIG_PATH and mount a valid config.yaml into the container."
    exit 1
  fi
fi

if [ "$MODE" = "ui" ] && [ ! -f "$CONFIG" ]; then
  echo "Config file not found at $CONFIG"
  echo "Set CONFIG_PATH and mount a valid config.yaml into the container."
  exit 1
fi

case "$MODE" in
  run)
    exec python /app/run_pipeline.py --config "$CONFIG" --log-level "$LEVEL" "$@"
    ;;
  schedule)
    exec python /app/schedule_pipeline.py --config "$CONFIG" --log-level "$LEVEL" "$@"
    ;;
  ui)
    exec streamlit run /app/ui_app.py --server.address 0.0.0.0 --server.port "$UI_PORT" "$@"
    ;;
  api)
    exec python -m uvicorn data_center_bird_dog.api:app --host 0.0.0.0 --port "$API_PORT" "$@"
    ;;
  *)
    echo "Invalid APP_MODE='$MODE'. Use 'run', 'schedule', 'ui', or 'api'."
    exit 1
    ;;
esac
