#!/usr/bin/env bash
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
echo "=== Web Logs ==="
tail -n 40 "$PROJECT_DIR/logs/web/current" 2>/dev/null || echo "No web logs yet"
echo "=== Scheduler Logs ==="
tail -n 40 "$PROJECT_DIR/logs/scheduler/current" 2>/dev/null || echo "No scheduler logs yet"
