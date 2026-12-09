#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

echo "[Acuity AI] Starting idempotent installation in $PROJECT_DIR"

# 1. Verify / install system packages if apt-get is available and needed
NEED_APT=0
for mod in flask waitress openpyxl pydantic yaml requests bs4 apscheduler pytest googleapiclient; do
  if ! /usr/bin/python3 -c "import $mod" >/dev/null 2>&1; then
    NEED_APT=1
    break
  fi
done
if ! command -v runsvdir >/dev/null 2>&1 || ! command -v sqlite3 >/dev/null 2>&1; then
  NEED_APT=1
fi

if [ "$NEED_APT" -eq 1 ] && command -v apt-get >/dev/null 2>&1; then
  echo "[Acuity AI] Installing required Debian ARM64 packages..."
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    python3 python3-venv python3-pip python3-flask python3-waitress \
    python3-openpyxl python3-pydantic python3-yaml python3-requests \
    python3-bs4 python3-apscheduler python3-pytest python3-google-auth \
    python3-google-auth-oauthlib python3-googleapi python3-tz \
    sqlite3 runit tzdata ca-certificates
fi

# 2. Create or preserve virtual environment inheriting prebuilt Debian ARM64 binaries
if [ ! -x "$PROJECT_DIR/.venv/bin/python" ]; then
  echo "[Acuity AI] Creating virtual environment (.venv)..."
  /usr/bin/python3 -m venv --system-site-packages "$PROJECT_DIR/.venv"
fi

# 3. Ensure directories exist with safe permissions
mkdir -p "$PROJECT_DIR/data/research_sandbox" \
         "$PROJECT_DIR/reports/daily" \
         "$PROJECT_DIR/reports/master" \
         "$PROJECT_DIR/logs/web" \
         "$PROJECT_DIR/logs/scheduler" \
         "$PROJECT_DIR/backups" \
         "$PROJECT_DIR/services/acuity-web/log" \
         "$PROJECT_DIR/services/acuity-scheduler/log"

# 4. Initialize .env idempotently without overwriting existing credentials
if [ ! -f "$PROJECT_DIR/.env" ]; then
  echo "[Acuity AI] Creating .env from .env.example..."
  cp "$PROJECT_DIR/.env.example" "$PROJECT_DIR/.env"
  chmod 600 "$PROJECT_DIR/.env"
fi

if [ ! -f "$PROJECT_DIR/config/settings.yaml" ]; then
  cp "$PROJECT_DIR/config/settings.example.yaml" "$PROJECT_DIR/config/settings.yaml"
  chmod 600 "$PROJECT_DIR/config/settings.yaml"
fi

# Populate missing session secret cleanly without altering existing secret
if ! grep -qE '^ACUITY_SESSION_SECRET=.+' "$PROJECT_DIR/.env"; then
  NEW_SECRET=$("$PROJECT_DIR/.venv/bin/python" -c "import secrets; print(secrets.token_hex(32))")
  sed -i "s|^ACUITY_SESSION_SECRET=.*|ACUITY_SESSION_SECRET=${NEW_SECRET}|" "$PROJECT_DIR/.env"
fi

# 5. Apply SQLite migrations and seed localities + service catalogue idempotently
echo "[Acuity AI] Initializing SQLite database..."
"$PROJECT_DIR/.venv/bin/python" -m app.main init-db

# Ensure an admin password hash exists if neither .env nor SQLite has one
HAS_PW=$("$PROJECT_DIR/.venv/bin/python" -c "
from app.config import load_config
from app.database.repositories import DatabaseManager, AcuityRepository
c = load_config()
r = AcuityRepository(DatabaseManager(c.database_path))
print('1' if (c.admin_password_hash or r.get_setting('admin_password_hash')) else '0')
")
if [ "$HAS_PW" = "0" ]; then
  GEN_PW=$("$PROJECT_DIR/.venv/bin/python" -c "import secrets; print(secrets.token_urlsafe(14))")
  "$PROJECT_DIR/.venv/bin/python" -m app.main set-password --username admin --password "$GEN_PW"
  echo "[Acuity AI] Generated initial dashboard admin password for user 'admin': $GEN_PW"
  echo "[Acuity AI] Change it anytime via: $PROJECT_DIR/.venv/bin/python -m app.main set-password --username admin --password NEW_PASS"
fi

# 6. Configure Runit services & management commands
bash "$PROJECT_DIR/scripts/setup_scheduler.sh"

# 7. Make all scripts executable
chmod +x "$PROJECT_DIR/install.sh" "$PROJECT_DIR"/scripts/*.sh

echo "[Acuity AI] Installation completed cleanly."
