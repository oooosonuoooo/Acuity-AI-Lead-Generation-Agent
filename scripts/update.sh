#!/usr/bin/env bash
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

echo "[Acuity AI] Creating pre-update backup..."
bash "$PROJECT_DIR/scripts/backup.sh"

if [ -d ".git" ] && git remote get-url origin >/dev/null 2>&1; then
  git pull --ff-only
fi

bash "$PROJECT_DIR/install.sh"
bash "$PROJECT_DIR/scripts/restart.sh"
echo "[Acuity AI] Update complete."
