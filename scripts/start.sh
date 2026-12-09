#!/usr/bin/env bash
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SERVICES_DIR="$PROJECT_DIR/services"
PID_FILE="$PROJECT_DIR/data/runsvdir.pid"

if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
  echo "[Acuity AI] runsvdir already running (PID $(cat "$PID_FILE"))"
else
  setsid runsvdir -P "$SERVICES_DIR" </dev/null > "$PROJECT_DIR/logs/runsvdir.log" 2>&1 &
  echo $! > "$PID_FILE"
  sleep 2
fi

sv start "$SERVICES_DIR/acuity-web" >/dev/null 2>&1 || true
sv start "$SERVICES_DIR/acuity-scheduler" >/dev/null 2>&1 || true
sleep 1
bash "$PROJECT_DIR/scripts/status.sh"
