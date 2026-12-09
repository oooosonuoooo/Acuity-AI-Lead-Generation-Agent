#!/usr/bin/env bash
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

mkdir -p "$PROJECT_DIR/services/acuity-web/log" \
         "$PROJECT_DIR/services/acuity-scheduler/log" \
         "$PROJECT_DIR/logs/web" \
         "$PROJECT_DIR/logs/scheduler"

cat > "$PROJECT_DIR/services/acuity-web/run" <<EOF
#!/bin/sh
cd "$PROJECT_DIR" || exit 1
export PYTHONUNBUFFERED=1
exec 2>&1
exec "$PROJECT_DIR/.venv/bin/python" -u -m app.main web
EOF

cat > "$PROJECT_DIR/services/acuity-web/log/run" <<EOF
#!/bin/sh
exec svlogd -tt "$PROJECT_DIR/logs/web"
EOF

cat > "$PROJECT_DIR/services/acuity-scheduler/run" <<EOF
#!/bin/sh
cd "$PROJECT_DIR" || exit 1
export PYTHONUNBUFFERED=1
exec 2>&1
exec "$PROJECT_DIR/.venv/bin/python" -u -m app.main scheduler
EOF

cat > "$PROJECT_DIR/services/acuity-scheduler/log/run" <<EOF
#!/bin/sh
exec svlogd -tt "$PROJECT_DIR/logs/scheduler"
EOF

chmod +x "$PROJECT_DIR/services/acuity-web/run" \
         "$PROJECT_DIR/services/acuity-web/log/run" \
         "$PROJECT_DIR/services/acuity-scheduler/run" \
         "$PROJECT_DIR/services/acuity-scheduler/log/run"

install_cmd() {
  local name="$1"
  local target_script="$2"
  cat > "/usr/local/bin/$name" <<EOF
#!/usr/bin/env bash
exec "$PROJECT_DIR/scripts/$target_script" "\$@"
EOF
  chmod +x "/usr/local/bin/$name"
}

install_cmd "acuity-start" "start.sh"
install_cmd "acuity-stop" "stop.sh"
install_cmd "acuity-restart" "restart.sh"
install_cmd "acuity-status" "status.sh"
install_cmd "acuity-run-now" "run_now.sh"
install_cmd "acuity-logs" "logs.sh"
install_cmd "acuity-backup" "backup.sh"
install_cmd "acuity-update" "update.sh"
install_cmd "acuity-doctor" "doctor.sh"

# Also install Termux-host wrappers if Termux usr/bin exists and is writable
TERMUX_BIN="/data/data/com.termux/files/usr/bin"
DISTRO_NAME="$(ls -1 /data/data/com.termux/files/usr/var/lib/proot-distro/installed-rootfs/ 2>/dev/null | head -n 1 || echo debian)"
if [ -d "$TERMUX_BIN" ] && [ -w "$TERMUX_BIN" ]; then
  for pair in \
    "acuity-start:start.sh" \
    "acuity-stop:stop.sh" \
    "acuity-restart:restart.sh" \
    "acuity-status:status.sh" \
    "acuity-run-now:run_now.sh" \
    "acuity-logs:logs.sh" \
    "acuity-backup:backup.sh" \
    "acuity-update:update.sh" \
    "acuity-doctor:doctor.sh"
  do
    cmd="${pair%%:*}"
    scr="${pair##*:}"
    cat > "$TERMUX_BIN/$cmd" <<EOF
#!/data/data/com.termux/files/usr/bin/sh
if [ -x "/usr/local/bin/$cmd" ]; then
  exec "/usr/local/bin/$cmd" "\$@"
fi
exec proot-distro login "$DISTRO_NAME" -- "$PROJECT_DIR/scripts/$scr" "\$@"
EOF
    chmod +x "$TERMUX_BIN/$cmd"
  done
fi

echo "[Acuity AI] Configured runit services and acuity-* CLI commands."
