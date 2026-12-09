#!/usr/bin/env bash
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BOOT_DIR="/data/data/com.termux/files/home/.termux/boot"
DISTRO_NAME="$(ls -1 /data/data/com.termux/files/usr/var/lib/proot-distro/installed-rootfs/ 2>/dev/null | head -n 1 || echo debian)"

mkdir -p "$BOOT_DIR"
cat > "$BOOT_DIR/start-acuity-ai.sh" <<EOF
#!/data/data/com.termux/files/usr/bin/sh
termux-wake-lock >/dev/null 2>&1 || true
proot-distro login "$DISTRO_NAME" -- "$PROJECT_DIR/scripts/start.sh" >> "$PROJECT_DIR/logs/boot.log" 2>&1 &
EOF
chmod +x "$BOOT_DIR/start-acuity-ai.sh"

echo "[Acuity AI] Created Termux:Boot script at: $BOOT_DIR/start-acuity-ai.sh"
echo "[Acuity AI] Note: Ensure the Termux:Boot Android app is installed and exempted from Android battery optimization."
