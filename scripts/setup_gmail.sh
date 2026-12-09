#!/usr/bin/env bash
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"
echo "[Acuity AI] Starting one-time Gmail API OAuth authorization..."
echo "Ensure your Google Cloud OAuth Desktop client JSON is saved at: $PROJECT_DIR/config/gmail_credentials.json"
exec "$PROJECT_DIR/.venv/bin/python" -m app.main auth-gmail
