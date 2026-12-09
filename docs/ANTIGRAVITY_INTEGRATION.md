# Google Antigravity CLI Integration

**Google Antigravity CLI (`agy`)** is a proprietary CLI and service (not open-source) and serves as the **sole AI engine** for Acuity AI. No backup AI models, OpenAI, Anthropic, Ollama, Groq, or external Gemini API clients are used or permitted.

## Execution Mechanism
`app/ai/antigravity_client.py` invokes `/usr/local/bin/agy` strictly via `subprocess.Popen` argument arrays (`shell=False`):
- `-p <prompt>` (non-interactive headless print mode)
- `--output-format json` (machine-readable envelope with `conversation_id`, `status`, `structured_output`, `usage`, `duration_seconds`)
- `--json-schema <schema>` (generated from Pydantic v2 models in `app/database/models.py`)
- `--disable-slash-commands`
- `--model gemini-4-hydrogen-low` (configurable via `AGY_MODEL`)
- `--effort medium` (configurable via `AGY_EFFORT`)
- `--print-timeout 180s`
- `--settings <restricted_json>`

## Runtime Security Policy
Every runtime research call executes inside `data/research_sandbox/` with:
- `allowNonWorkspaceAccess: false`
- `useG1Credits: false` (never triggers paid credit purchases)
- `permissions.allow`: `["read_url(*)"]`
- `permissions.deny`: `["command(*)", "write_file(*)", "read_file(*)", "execute_url(*)", "download_url(*)", "mcp(*)"]`

## Failure & Quota Handling
- **Authentication errors**: Raises `AntigravityAuthError`, sets run state to `PAUSED`, and awaits interactive `agy` re-authentication.
- **Quota / rate limit**: Raises `AntigravityQuotaExhaustedError`, preserves all completed stage checkpoints in SQLite (`research_checkpoints`), pauses the run without retrying aggressively, and allows instant resume once quota refreshes.
- **Usage logging**: Every call logs `conversation_id`, token counts, duration, and status to `agent_execution_logs`.
