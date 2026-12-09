# Security and Privacy Architecture

- **Network Boundary**: Loopback (`127.0.0.1:8080`) by default during installation; LAN (`0.0.0.0:8080` when `ACUITY_ALLOW_LAN=true`) enforces RFC1918/loopback source IP checks. Never expose via public tunnels or router port forwarding.
- **Transport Encryption Notice**: Plain LAN HTTP traffic on local Wi-Fi is unencrypted. Configure `ACUITY_TLS_CERT_FILE` and `ACUITY_TLS_KEY_FILE` (or local reverse proxy TLS) if running on untrusted shared Wi-Fi networks.
- **Authentication & CSRF**: PBKDF2-HMAC-SHA256 (`310,000` iterations), sliding-window login rate limiter, signed `HttpOnly; SameSite=Lax` sessions, and per-session CSRF verification on all POST endpoints.
- **Prompt Injection Defense**: Antigravity runtime invocations execute in an empty sandbox directory (`data/research_sandbox`) with `command(*)`, `write_file(*)`, `read_file(*)`, `execute_url(*)`, `download_url(*)`, and `mcp(*)` denied. Web snippets are wrapped in `<untrusted_web_data>` delimiters.
- **Secret Redaction**: `redact_secrets()` scrubs OAuth/API tokens, hashes, and passwords before logging errors.
- **Privacy & Suppression**: Collects only publicly published B2B hospitality contact details; `/leads/<id>/suppress` suppresses any number/email and disables compose shortcuts immediately.
