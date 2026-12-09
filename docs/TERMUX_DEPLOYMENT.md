# Termux & Debian PRoot Deployment Guide

## Verified Host Environment
- **Device**: Android 13 (`aarch64` / `arm64-v8a`)
- **Runtime**: Termux + `proot-distro` Debian 13 (Trixie)
- **Python**: Debian `/usr/bin/python3` (3.13.5) with virtual environment `.venv` (`--system-site-packages`) using precompiled ARM64 Debian packages (zero Rust/C build overhead)
- **Process Supervision**: `runit` (`runsvdir`, `sv`, `svlogd`) managing `acuity-web` and `acuity-scheduler`
- **AI Engine**: `/usr/local/bin/agy` (installed inside Debian PRoot)

## Installation
```bash
cd /data/data/com.termux/files/home/Acuity-AI-Lead-Generation-Agent
chmod +x install.sh scripts/*.sh
./install.sh
```

`install.sh` is idempotent: re-running it preserves existing `.env`, SQLite records, credentials, and historical Excel files.

## Management Commands
Installed in `/usr/local/bin/` (and wrapped for Termux host in `/data/data/com.termux/files/usr/bin/`):
- `acuity-start` — Start `runsvdir`, web dashboard (`:8080`), and 09:00 IST scheduler
- `acuity-stop` — Stop supervised services cleanly
- `acuity-restart` — Restart services
- `acuity-status` — Inspect `sv status`, loopback URL, and LAN URL
- `acuity-run-now [--locality Sodepur]` — Trigger an immediate research run
- `acuity-logs` — Tail rotated web and scheduler logs (`svlogd`)
- `acuity-backup` — Create integrity-verified SQLite + config archive
- `acuity-update` — Backup, fast-forward git pull (if configured), re-run `install.sh`, restart
- `acuity-doctor` — Full diagnostic JSON check

## Termux:Boot & Android Battery Settings
Run `./scripts/setup_boot.sh` to create `~/.termux/boot/start-acuity-ai.sh`.
For reliable background operation on Android:
1. Install the **Termux:Boot** app from the same source as Termux (F-Droid / GitHub) and open it once.
2. In Android **Settings → Apps → Termux → Battery**, select **Unrestricted** (disable battery optimization).
3. In Android **Settings → Apps → Termux:Boot → Battery**, select **Unrestricted**.
4. Note: Android OEM aggressive power savers can still force-stop background processes; the scheduler automatically detects missed 09:00 IST runs upon restart and catches up cleanly.
