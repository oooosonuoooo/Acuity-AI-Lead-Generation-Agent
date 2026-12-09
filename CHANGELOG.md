# Changelog

All notable changes to **Acuity AI — Restaurant Intelligence & Lead Generation Agent** are documented in this file.

## [v1.0.0] — 2026-12-09
### Added
- Complete SQLite database schema (`app/database/migrations/001_initial.sql`) with 29 tables, WAL mode, foreign keys, and pre-migration backups.
- Hardened Antigravity CLI adapter (`app/ai/antigravity_client.py`) using `agy -p --output-format json --json-schema`, restricted runtime permissions, retry backoff, cancellation, and quota/auth failure detection.
- Hybrid OpenStreetMap Overpass + Antigravity web discovery, URL redirect resolution, deterministic phone/domain/address normalization, historical deduplication, and 100-point deterministic lead scoring.
- Robots-aware HTTP digital presence auditor (`app/research/digital_audit.py`) inspecting HTTPS, viewport responsiveness, menus, online ordering, reservations, payment integration, WhatsApp links, and broken links.
- 11-worksheet branded Excel workbook generator (`app/reports/excel_export.py`) with OpenPyXL charts, text-enforced phone cells, formula injection protection, and automatic reopen verification (`app/reports/validation.py`).
- Gmail API OAuth delivery engine (`app/email/gmail_delivery.py`) with recipient allowlist enforcement, SHA-256 attachment checksums, and duplicate-send protection.
- LAN-accessible Flask + Waitress web dashboard (`app/web/routes.py`) with 16 navigation views, lead review/compose controls, dark/light themes, local SVG charts, PBKDF2 authentication, CSRF protection, and contact suppression.
- Timezone-aware 09:00 `Asia/Kolkata` APScheduler daemon (`app/scheduler/jobs.py`) with 72-locality Kolkata rotation starting at Sodepur, missed-run catch-up, single-instance file locking, and `runit` service supervision (`acuity-*` commands).
- Automated pytest suite (`tests/`) with isolated temporary databases and synthetic test fixtures.
