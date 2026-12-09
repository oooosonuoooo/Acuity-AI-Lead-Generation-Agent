# Acuity AI — Autonomous Restaurant Business Intelligence & Lead Generation Agent

Built for **Acuity Software Services Pvt. Ltd.** (`sales@acuitysoftwareservices.com`)

Acuity AI is a production-ready, mobile-optimized business intelligence and B2B restaurant lead generation platform engineered to run autonomously on an **Android phone via Termux + Debian PRoot-Distro**, powered exclusively by the installed **Google Antigravity CLI (`agy`)** as its sole AI engine.

---

## Key Features
- **Autonomous Daily Scheduling (`09:00 AM Asia/Kolkata`)**: Runs daily (including weekends) via `APScheduler` supervised by `runit` (`runsvdir`), with POSIX single-instance locking, heartbeat monitoring, missed-run catch-up recovery, and Termux wake-lock management.
- **72-Locality Greater Kolkata Coverage Rotation**: Starts with **Sodepur** and cycles through all 54 core + 18 extended Greater Kolkata localities before beginning Cycle 2 revisits.
- **Hybrid Real-Internet Research Engine**: Combines permitted OpenStreetMap Nominatim/Overpass POI lookups, Google Antigravity CLI headless web grounding (`agy -p --output-format json --json-schema`), and robots-aware deterministic HTTP website audits.
- **Strict Evidence & Contact Attribution**: Every record tracks traceable source URLs, verification status (`VERIFIED_OFFICIAL`, `CORROBORATED`, `SINGLE_PUBLIC_SOURCE`, `CONFLICTING_INFORMATION`, `HISTORICAL`, `UNAVAILABLE`, `UNVERIFIED`), and separates verified direct owner lines from general restaurant numbers.
- **Deterministic 100-Point Lead Scoring**: Calculates exact rubric weights (`15 + 20 + 10 + 20 + 15 + 10 + 10`) in Python (`HOT` 80–100, `WARM` 60–79, `POTENTIAL` 40–59, `LOW PRIORITY` 0–39).
- **Historical Deduplication**: Prevents duplicate leads across runs via normalized names, brand aliases, addresses, domains, phones, and map/listing URLs, while flagging ambiguous matches for manual review.
- **11-Sheet Branded Excel Reporting**: Generates atomic `.xlsx` daily and cumulative master workbooks (`OpenPyXL`) with embedded charts, text-enforced phone cells, `CWE-1236` formula injection protection, and automated reopen validation.
- **Authorized Gmail API OAuth Delivery**: Sends validated daily reports exclusively to allowlisted company recipients (`sales@acuitysoftwareservices.com`) with SHA-256 checksums and duplicate-send prevention.
- **LAN-Accessible Web Dashboard (`:8080`)**: Responsive 16-section enterprise portal built with Flask, Waitress, Jinja2, and locally hosted CSS/JS (dark/light themes, local SVG analytics charts, lead follow-up, draft editing, contact suppression, and service catalogue controls).

---

## System Architecture

```mermaid
flowchart LR
    Scheduler["09:00 IST Scheduler"] --> Pipeline["ResearchPipeline"]
    Dashboard["LAN Dashboard (:8080)"] --> Pipeline
    Pipeline --> OSM["OSM Overpass"]
    Pipeline --> Agy["AntigravityClient (agy -p)"]
    Pipeline --> Auditor["HTTP DigitalAuditor"]
    Pipeline --> Scorer["Deterministic Scorer & Deduper"]
    Scorer --> SQLite[("SQLite WAL (29 Tables)")]
    SQLite --> Excel["11-Sheet .xlsx Generator + Validator"]
    Excel --> Gmail["Gmail OAuth State Machine"]
```

For deep dives, see [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

---

## Technology Stack & Licensing Notice
- **Runtime**: Python 3.13 (`Flask`, `Waitress`, `OpenPyXL`, `Pydantic v2`, `PyYAML`, `Requests`, `BeautifulSoup4`, `APScheduler`, `pytest`), `SQLite 3` (WAL mode), `runit`.
- **Proprietary External Services**: **Google Antigravity CLI (`agy`)** and **Google Gmail API** are proprietary Google services/tools (not open-source software) accessed via your existing authenticated credentials within available free-tier allowances.

---

## Requirements & Supported Platforms
- **Primary Target**: Android 13+ on ARM64 (`aarch64`) running Termux + Debian `proot-distro` (no root, no Docker, no external VPS required).
- **Pre-installed Authenticated Tools**:
  - `agy` CLI (`/usr/local/bin/agy`) signed in via Google Antigravity authentication.
  - `gh` CLI (optional, for GitHub repository management).
  - `Termux:Boot` Android add-on (optional, for automatic startup after phone reboot).

---

## Installation & First-Run Setup

```bash
cd /data/data/com.termux/files/home/Acuity-AI-Lead-Generation-Agent
chmod +x install.sh scripts/*.sh
./install.sh
```

`install.sh` is **idempotent**:
1. Installs any missing Debian ARM64 Python packages and `runit`.
2. Creates `.venv` (`--system-site-packages`) and persistent directories (`data/`, `reports/`, `logs/`, `backups/`).
3. Initializes `.env` from `.env.example` (if missing) with `chmod 600` and generates a random `ACUITY_SESSION_SECRET`.
4. Runs SQLite migration `001_initial` and seeds all 72 Greater Kolkata localities and the Acuity service catalogue (`config/services.yaml`).
5. Generates an initial strong password hash for dashboard user `admin` (if unset).
6. Installs supervised `runit` services and `acuity-*` commands.

To rotate the dashboard password at any time:
```bash
.venv/bin/python -m app.main set-password --username admin --password "YourStrongPassword"
```

---

## Management Commands

| Command | Purpose |
| --- | --- |
| `acuity-start` | Start `runsvdir`, web dashboard (`:8080`), and daily scheduler |
| `acuity-stop` | Stop supervised services |
| `acuity-restart` | Restart web and scheduler services |
| `acuity-status` | Show `sv status`, loopback URL, and LAN IP dashboard URL |
| `acuity-run-now [--locality NAME]` | Run a research pipeline synchronously from terminal |
| `acuity-logs` | Tail rotated web and scheduler logs |
| `acuity-backup` | Create integrity-verified SQLite + config backup archive |
| `acuity-update` | Create backup, pull updates, re-run `install.sh`, restart services |
| `acuity-doctor` | Inspect Antigravity, internet, DB integrity, Gmail OAuth, and storage |

---

## Enabling LAN Access
During setup, `ACUITY_ALLOW_LAN=false` binds to loopback (`127.0.0.1:8080`). Once credentials are verified:
1. Set `ACUITY_ALLOW_LAN=true` in `.env`.
2. Run `acuity-restart` and `acuity-status`.
3. Open `http://<PHONE_LAN_IP>:8080` from devices on your trusted local Wi-Fi network.
> **Security Notice**: Plain LAN HTTP is unencrypted. Configure `ACUITY_TLS_CERT_FILE` and `ACUITY_TLS_KEY_FILE` for local HTTPS if operating on shared Wi-Fi.

---

## Documentation Index
- [Architecture Overview](docs/ARCHITECTURE.md)
- [Termux Deployment Guide](docs/TERMUX_DEPLOYMENT.md)
- [Antigravity CLI Integration](docs/ANTIGRAVITY_INTEGRATION.md)
- [Gmail OAuth Setup](docs/GMAIL_SETUP.md)
- [Database Schema (29 Tables)](docs/DATABASE_SCHEMA.md)
- [Research, Verification & Scoring Methodology](docs/RESEARCH_METHODOLOGY.md)
- [Web & CLI API Reference](docs/API_REFERENCE.md)
- [Excel 11-Sheet Format](docs/EXCEL_REPORT_FORMAT.md)
- [Security & Privacy](docs/SECURITY_AND_PRIVACY.md)
- [Sales Team Guide](docs/SALES_TEAM_GUIDE.md)
- [Admin Operations Guide](docs/ADMIN_GUIDE.md)
- [Backup & Restore](docs/BACKUP_AND_RESTORE.md)
- [Free-Tier Limitations](docs/FREE_TIER_LIMITATIONS.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Test Report](docs/TEST_REPORT.md)
- [Deployment Report](docs/DEPLOYMENT_REPORT.md)
