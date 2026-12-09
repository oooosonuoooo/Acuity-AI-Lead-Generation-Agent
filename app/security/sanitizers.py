"""Input, output, spreadsheet, path, log, and prompt-injection sanitizers."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_MAX_EXCEL_LEN = 32_767

_SECRET_PATTERNS = [
    re.compile(r"(gho_[A-Za-z0-9_]{10,})"),
    re.compile(r"(ghp_[A-Za-z0-9_]{10,})"),
    re.compile(r"(AIza[0-9A-Za-z\-_]{20,})"),
    re.compile(r"(ya29\.[0-9A-Za-z\-_]+)"),
    re.compile(r"(Bearer\s+[A-Za-z0-9\-._~+/]+=*)", re.IGNORECASE),
    re.compile(r"(pbkdf2_sha256\$\d+\$[0-9a-f]+\$[0-9a-f]+)"),
    re.compile(r'("?(?:client_secret|refresh_token|access_token|password|session_secret)"?\s*[:=]\s*"?)([^"\s,}]+)', re.IGNORECASE),
]

_INJECTION_PHRASES = [
    re.compile(r"</?untrusted_web_data>", re.IGNORECASE),
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior)\s+instructions", re.IGNORECASE),
    re.compile(r"system\s*:\s*you\s+are", re.IGNORECASE),
]


def sanitize_excel_cell(value: Any) -> Any:
    """Prevent spreadsheet formula injection (CWE-1236) in text cells."""
    if value is None or isinstance(value, (int, float, bool)):
        return value
    text = str(value)
    # Strip ASCII control characters except newline/tab
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    stripped = text.lstrip(" ")
    if stripped and stripped[0] in _FORMULA_PREFIXES:
        text = "'" + text
    if len(text) > _MAX_EXCEL_LEN:
        text = text[: _MAX_EXCEL_LEN - 3] + "..."
    return text


def sanitize_excel_phone(phone: str | None) -> str:
    """Format phone strings safely for Excel text cells without formula evaluation."""
    if not phone:
        return ""
    cleaned = re.sub(r"[\x00-\x1f\x7f]", "", str(phone)).strip()
    if not cleaned:
        return ""
    # Strip any formula operators other than a single leading '+' on digits/spaces/hyphens
    if re.fullmatch(r"\+?[0-9][0-9\s\-()]{4,22}", cleaned):
        if cleaned.startswith("+"):
            # Guard against formula injection while preserving clean text if prefixed or stored as text
            return "'" + cleaned if cleaned.startswith("+=") else cleaned
        return cleaned
    return sanitize_excel_cell(cleaned)


def redact_secrets(text: str) -> str:
    """Redact API keys, OAuth tokens, passwords, and hashes from log strings."""
    if not text:
        return ""
    out = text
    for idx, pat in enumerate(_SECRET_PATTERNS):
        if idx == len(_SECRET_PATTERNS) - 1:
            out = pat.sub(r"\1[REDACTED]", out)
        else:
            out = pat.sub("[REDACTED]", out)
    return out


def sanitize_untrusted_text(text: str, max_chars: int = 8000) -> str:
    """Normalize untrusted external text and neutralize delimiter breakouts."""
    if not text:
        return ""
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", str(text))
    for pat in _INJECTION_PHRASES:
        cleaned = pat.sub("[filtered-untrusted-phrase]", cleaned)
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + "... [truncated]"
    return cleaned


def safe_resolve_within(base_dir: Path, target_path: str | Path) -> Path:
    """Resolve a path and enforce that it remains strictly within base_dir."""
    base_resolved = base_dir.resolve()
    candidate = (base_resolved / target_path).resolve()
    if not candidate.is_relative_to(base_resolved):
        raise PermissionError(f"Path traversal blocked: {target_path}")
    return candidate
