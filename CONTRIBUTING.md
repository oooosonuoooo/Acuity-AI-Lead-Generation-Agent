# Contributing Guide

## Development Standards
1. **Single AI Engine Policy**: All AI reasoning must route exclusively through `app/ai/antigravity_client.py` invoking the installed `agy` binary. Do not add third-party LLM SDKs.
2. **Deterministic Core**: Keep phone normalization, scoring arithmetic, deduplication, SQLite transactions, Excel validation, and email delivery deterministic in Python.
3. **Zero Fabrication**: Never mock or hardcode restaurant records in production workflows. Automated tests must use isolated temporary directories (`tmp_path`) and clearly labeled synthetic fixtures.
4. **Verification Before Commit**:
   - Run `.venv/bin/pytest -v`
   - Run `python -m compileall -q app tests`
   - Verify `git status` contains no `.env`, `*.db`, `*.xlsx`, tokens, or private logs.
