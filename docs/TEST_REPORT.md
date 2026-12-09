# Automated & Integration Test Report

## Test Environment
- **Host**: Android 13 (`realme RMX3241`, `aarch64`), Termux + Debian 13 (Trixie) `proot-distro`
- **Python**: `/usr/bin/python3` (`3.13.5`) via `.venv`
- **Test Runner**: `pytest 8.3.5` (isolated temporary databases via `tmp_path`, clearly synthetic fixtures only)

## Automated Test Suite Results
Command executed: `.venv/bin/python -m pytest -v`
Result: **18 passed in 10.48s**

| Test File | Tests | Scope Verified |
| --- | --- | --- |
| `tests/test_antigravity_client.py` | 8 | Exclusive `antigravity_cli` enforcement, restricted `--settings` deny rules, missing executable error, structured JSON schema validation, auth/quota error classification, invalid JSON handling, cancellation |
| `tests/test_leads_and_research.py` | 6 | Indian/Kolkata phone normalization, qualification gates (closed, missing phone, out-of-locality), exact 100-pt scoring rubric, historical deduplication & shared-reception non-merge, competitor isolation, Sodepur-first area rotation, outreach QA phrase scrubbing |
| `tests/test_reports_scheduler_web.py` | 4 | Excel formula injection escaping (`CWE-1236`), text-enforced phone columns, 11-sheet workbook generation & reopen validation, Gmail `AUTH_REQUIRED` & duplicate-send guard, POSIX job locking & missed-run recovery, Flask session auth, CSRF protection, all 16 routes, and contact suppression |

## Live Integration & Smoke Verification
- **Bytecode Validation**: `.venv/bin/python -m compileall -q app tests` exited with code `0`.
- **Idempotent Installer**: Re-running `./install.sh` preserved existing `.env`, admin credentials, and SQLite schema (`migrations_applied: []`, `integrity_ok: true`).
- **Live Antigravity CLI Probe**: Verified `agy 1.5.27` headless `-p --output-format json --json-schema` with restricted `--settings` executes real Google web search grounding and returns valid structured JSON.
- **Live LAN Web Server Verification**: Verified Waitress serving `http://192.168.0.204:8080`:
  - Unauthenticated `GET /` redirects `302 -> /login?next=/`
  - Authenticated session (`admin`) accesses all 16 navigation routes with `200 OK`.
