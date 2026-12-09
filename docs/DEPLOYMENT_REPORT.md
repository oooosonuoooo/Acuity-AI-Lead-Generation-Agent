# Deployment Report — Acuity AI Lead Generation Agent

## Deployment Summary
- **Company**: Acuity Software Services Pvt. Ltd.
- **Project Directory**: `/data/data/com.termux/files/home/Acuity-AI-Lead-Generation-Agent`
- **Host Platform**: Android 13 (`aarch64`) running Termux + Debian 13 (Trixie) `proot-distro`
- **LAN Address**: `http://192.168.0.204:8080` (`ACUITY_ALLOW_LAN=true`, `ACUITY_HOST=0.0.0.0`, `ACUITY_PORT=8080`)
- **AI Engine**: Google Antigravity CLI (`/usr/local/bin/agy`, version `1.5.27`, authenticated)
- **Database**: `data/acuity_leads.db` (SQLite 3.46.1, `WAL` mode, 29 domain tables + `schema_migrations`, `PRAGMA integrity_check = ok`)

## Supervised Services (`runit`)
- `acuity-web`: Waitress WSGI server hosting the 16-view Flask dashboard on `0.0.0.0:8080`, logs rotated via `svlogd` to `logs/web/`
- `acuity-scheduler`: APScheduler daemon (`09:00 Asia/Kolkata` daily cron + 60s heartbeat + missed-run recovery), logs rotated via `svlogd` to `logs/scheduler/`
- Management wrappers installed in `/usr/local/bin/` and `/data/data/com.termux/files/usr/bin/`: `acuity-start`, `acuity-stop`, `acuity-restart`, `acuity-status`, `acuity-run-now`, `acuity-logs`, `acuity-backup`, `acuity-update`, `acuity-doctor`.

## Termux:Boot Integration
- Boot script created at `/data/data/com.termux/files/home/.termux/boot/start-acuity-ai.sh`.
- Requires the Termux:Boot Android application and unrestricted Android battery settings for Termux / Termux:Boot to auto-launch after device restart.

## Gmail OAuth Status
- **Status**: `CREDENTIALS_MISSING` (`config/gmail_credentials.json` not yet provisioned).
- Daily Excel reports are generated and stored locally in `reports/daily/` and `reports/master/`; email delivery remains queued safely until an administrator places Google Cloud Desktop OAuth credentials at `config/gmail_credentials.json` and runs `./scripts/setup_gmail.sh`.
