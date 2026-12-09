# Troubleshooting Guide

| Symptom | Cause | Resolution |
| --- | --- | --- |
| `AntigravityAuthError` | `agy` CLI session expired or logged out | Run interactive `agy` in Termux PRoot and complete sign-in, then resume the paused run in `/jobs`. |
| `AntigravityQuotaExhaustedError` | Free-tier weekly or 5-hour quota depleted | Wait for quota reset shown by `agy usage`; progress is checkpointed in SQLite. Click **Resume** in `/jobs`. |
| Email delivery shows `AUTH_REQUIRED` | Gmail OAuth client JSON or token missing | Place Desktop OAuth client JSON at `config/gmail_credentials.json`, run `./scripts/setup_gmail.sh`, then click **Retry Send** in `/email`. |
| Dashboard unreachable from laptop | `ACUITY_ALLOW_LAN=false` or different Wi-Fi | Set `ACUITY_ALLOW_LAN=true` in `.env`, run `acuity-restart`, verify phone LAN IP with `acuity-status`. |
| Scheduled 09:00 run delayed | Android Doze suspended Termux | Disable battery optimization for Termux & Termux:Boot; catch-up runs automatically when Termux wakes. |
| Duplicate run lock error | Another run is active or crashed holding lock | Wait for active job to finish or inspect `acuity-status` and `acuity-logs`. |
