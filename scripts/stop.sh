#!/usr/bin/env bash
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SERVICES_DIR="$PROJECT_DIR/services"
PID_FILE="$PROJECT_DIR/data/runsvdir.pid"

sv stop "$SERVICES_DIR/acuity-web" >/dev/null 2>&1 || true
sv stop "$SERVICES_DIR/acuity-scheduler" >/dev/null 2>&1 || true

if [ -f "$PID_FILE" ]; then
  RPID="$(cat "$PID_FILE")"
  if kill -0 "$RPID" 2>/dev/null; then
    kill "$RPID" 2>/dev/null || true
    sleep 1
  fi
  rm -f "$PID_FILE"
fi
echo "[Acuity AI] Services stopped."
