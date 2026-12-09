# Administrator Operations Guide

## Daily Automated Execution
- Scheduled daily at **09:00 AM Asia/Kolkata** (7 days/week) via `acuity-scheduler`.
- Selects one Greater Kolkata locality per day starting with **Sodepur** and advancing through all 72 registered localities before starting Cycle 2.
- If the phone was asleep or offline at 09:00 IST, the scheduler automatically detects the missed run within the 18-hour catch-up window (or resumes any paused/interrupted run from its SQLite checkpoint).

## Enabling LAN Access
1. Edit `.env` and set `ACUITY_ALLOW_LAN=true`.
2. Restart services: `acuity-restart`.
3. Run `acuity-status` to view `http://<PHONE_LAN_IP>:8080`.

## Rotating Dashboard Password
```bash
/data/data/com.termux/files/home/Acuity-AI-Lead-Generation-Agent/.venv/bin/python -m app.main set-password --username admin --password "StrongNewPassword"
```

## Importing Past Excel Reports
Upload any authorized prior `.xlsx` workbook via **11. Excel Reports → Import Historical Excel Reports** (or `python -m app.main import-excel <file.xlsx>`) so historical leads are excluded from future duplicate counts.
