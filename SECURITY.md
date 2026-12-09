# Security Policy — Acuity AI Lead Generation Agent

## Data Protection & Secrets Management
- `.env`, `config/settings.yaml`, `config/gmail_credentials.json`, `config/gmail_token.json`, `data/*.db`, `reports/**/*.xlsx`, `logs/`, and `backups/` are strictly excluded in `.gitignore`.
- Dashboard passwords are stored using PBKDF2-HMAC-SHA256 (`310,000` iterations + 16-byte cryptographic salt).
- Session cookies use `HttpOnly` and `SameSite=Lax`. All state-changing `POST` endpoints validate CSRF tokens.
- Access to the web dashboard is restricted to loopback and RFC1918/RFC4193 private LAN addresses. Do not expose port `8080` over public tunnels or router port forwarding.
- Ordinary LAN HTTP is unencrypted on Wi-Fi; configure `ACUITY_TLS_CERT_FILE` and `ACUITY_TLS_KEY_FILE` or a trusted local reverse proxy when deploying over shared wireless networks.

## AI Prompt Injection & Runtime Tool Containment
- Runtime Antigravity CLI calls execute inside an isolated empty working directory (`data/research_sandbox`) with `--disable-slash-commands` and a strict `--settings` permission policy denying `command(*)`, `write_file(*)`, `read_file(*)`, `execute_url(*)`, `download_url(*)`, and `mcp(*)`.
- Untrusted external listings and website text are wrapped inside `<untrusted_web_data>` blocks and sanitized before prompt construction.

## Spreadsheet & Database Hardening
- All SQLite queries use parameterized SQL bindings.
- All untrusted text values written to `.xlsx` workbooks pass through `sanitize_excel_cell()` (`CWE-1236` formula injection prevention), and telephone columns are forced to string cell type (`data_type="s"`, `number_format="@"`).

## Contact Suppression & Responsible Outreach
- Only publicly advertised business contact details are collected.
- Any prospect email or telephone number can be suppressed via the dashboard (`/leads/<id>/suppress`), immediately disabling outreach compose links.
- No prospect-facing emails or WhatsApp messages are automatically dispatched; all drafts require manual review by the sales team.
