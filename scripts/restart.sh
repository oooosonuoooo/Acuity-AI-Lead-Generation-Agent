#!/usr/bin/env bash
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
bash "$PROJECT_DIR/scripts/stop.sh"
sleep 1
bash "$PROJECT_DIR/scripts/start.sh"
