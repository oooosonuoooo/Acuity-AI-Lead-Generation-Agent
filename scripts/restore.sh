#!/usr/bin/env bash
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [ $# -lt 1 ]; then
  echo "Usage: $0 <path-to-acuity_leads_backup.db>" >&2
  exit 1
fi
BACKUP_FILE="$1"
if [ ! -f "$BACKUP_FILE" ]; then
  echo "Backup file not found: $BACKUP_FILE" >&2
  exit 1
fi

echo "[Acuity AI] Verifying backup SQLite integrity..."
"$PROJECT_DIR/.venv/bin/python" -c "
from pathlib import Path
from app.database.repositories import DatabaseManager
ok, msg = DatabaseManager(Path('$BACKUP_FILE')).integrity_check()
if not ok:
    raise SystemExit(f'Corrupt backup file: {msg}')
print('Backup integrity:', msg)
"

bash "$PROJECT_DIR/scripts/stop.sh" || true
if [ -f "$PROJECT_DIR/data/acuity_leads.db" ]; then
  "$PROJECT_DIR/.venv/bin/python" -c "
from app.config import load_config
from app.database.repositories import DatabaseManager
c = load_config()
DatabaseManager(c.database_path).backup_to(c.backups_dir, label='pre_restore')
"
fi

cp "$BACKUP_FILE" "$PROJECT_DIR/data/acuity_leads.db"
rm -f "$PROJECT_DIR/data/acuity_leads.db-wal" "$PROJECT_DIR/data/acuity_leads.db-shm"
"$PROJECT_DIR/.venv/bin/python" -m app.main init-db
bash "$PROJECT_DIR/scripts/start.sh"
echo "[Acuity AI] Restore completed."
