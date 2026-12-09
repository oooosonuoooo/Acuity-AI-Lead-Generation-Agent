#!/usr/bin/env bash
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SERVICES_DIR="$PROJECT_DIR/services"
PID_FILE="$PROJECT_DIR/data/runsvdir.pid"

if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
  echo "Supervisor: RUNNING (PID $(cat "$PID_FILE"))"
elif RPID=$(pgrep -f "runsvdir -P $SERVICES_DIR" 2>/dev/null | head -n 1) && [ -n "$RPID" ]; then
  echo "Supervisor: RUNNING (PID $RPID)"
else
  echo "Supervisor: STOPPED"
fi

sv status "$SERVICES_DIR/acuity-web" 2>/dev/null || echo "acuity-web: down"
sv status "$SERVICES_DIR/acuity-scheduler" 2>/dev/null || echo "acuity-scheduler: down"

"$PROJECT_DIR/.venv/bin/python" -c "
from app.config import load_config
from app.main import _detect_lan_ip
c = load_config()
ip = _detect_lan_ip()
print(f'Dashboard URL (loopback): http://{c.web_host}:{c.web_port}')
print(f'Dashboard LAN URL: http://{ip}:{c.web_port} (allow_lan={c.allow_lan})')
"
