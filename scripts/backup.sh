#!/usr/bin/env bash
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

RETENTION="${ACUITY_BACKUP_RETENTION_COUNT:-14}"
BACKUP_DIR="$PROJECT_DIR/backups"
mkdir -p "$BACKUP_DIR"

DB_BACKUP_PATH=$("$PROJECT_DIR/.venv/bin/python" -c "
from app.config import load_config
from app.database.repositories import DatabaseManager
c = load_config()
db = DatabaseManager(c.database_path)
dest = db.backup_to(c.backups_dir, label='scheduled')
ok, msg = DatabaseManager(dest).integrity_check()
if not ok:
    raise SystemExit(f'Backup integrity check failed: {msg}')
print(dest)
")

TS=$(date +%Y%m%d_%H%M%S)
ARCHIVE="$BACKUP_DIR/acuity_backup_${TS}.tar.gz"
tar -czf "$ARCHIVE" \
  -C "$PROJECT_DIR" \
  "$(basename "$BACKUP_DIR")/$(basename "$DB_BACKUP_PATH")" \
  "config/localities.json" \
  "config/services.yaml" \
  $( [ -f "$PROJECT_DIR/config/settings.yaml" ] && echo "config/settings.yaml" || true ) \
  $( [ -f "$PROJECT_DIR/.env" ] && echo ".env" || true )

chmod 600 "$ARCHIVE"
echo "[Acuity AI] Verified DB backup: $DB_BACKUP_PATH"
echo "[Acuity AI] Full config+DB archive: $ARCHIVE"

# Retain newest N backups
ls -1t "$BACKUP_DIR"/acuity_leads_*.db 2>/dev/null | tail -n +$((RETENTION + 1)) | xargs -r rm -f
ls -1t "$BACKUP_DIR"/acuity_backup_*.tar.gz 2>/dev/null | tail -n +$((RETENTION + 1)) | xargs -r rm -f
