"""Tests for Antigravity CLI adapter, schema parsing, error classification, and tool restrictions."""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path

import pytest

from app.ai.antigravity_client import (
    AntigravityAuthError,
    AntigravityCancelledError,
    AntigravityClient,
    AntigravityInvalidResponseError,
    AntigravityNotFoundError,
    AntigravityQuotaExhaustedError,
)
from app.config import load_config
from app.database.models import DiscoveryBatchOutput


def test_only_antigravity_engine_permitted(tmp_path: Path) -> None:
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "settings.yaml").write_text("ai:\n  engine: ollama\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported AI engine"):
        load_config(tmp_path)


def test_restricted_settings_deny_dangerous_tools(isolated_env) -> None:
    cfg, _ = isolated_env
    client = AntigravityClient(cfg)
    settings = json.loads(client.build_restricted_settings(allow_web_research=True))
    assert settings["allowNonWorkspaceAccess"] is False
    assert settings["disableSlashCommands"] is True
    assert settings["useG1Credits"] is False
    assert "read_url(*)" in settings["permissions"]["allow"]
    for denied in ("command(*)", "write_file(*)", "read_file(*)", "execute_url(*)", "download_url(*)", "mcp(*)"):
        assert denied in settings["permissions"]["deny"]


def test_missing_executable_raises(isolated_env) -> None:
    cfg, _ = isolated_env
    cfg.agy_executable = "/nonexistent/path/to/agy"
    client = AntigravityClient(cfg)
    with pytest.raises(AntigravityNotFoundError):
        client.run_prompt("hello")


def test_structured_output_parsing_success(isolated_env, monkeypatch) -> None:
    cfg, db = isolated_env
    cfg.agy_executable = "/bin/echo"  # passes executable check
    client = AntigravityClient(cfg)

    payload = {
        "conversation_id": "conv_123",
        "status": "SUCCESS",
        "response": "{}",
        "structured_output": {
            "locality": "Sodepur",
            "search_queries_used": ["Sodepur restaurants"],
            "restaurants": [
                {
                    "restaurant_name": "Synthetic Bistro Test",
                    "locality": "Sodepur",
                    "full_address": "BT Road, Sodepur, Kolkata 700110",
                    "contacts": [{"raw_phone": "09830011223", "source_url": "https://example.com"}],
                    "evidence": [
                        {
                            "field_being_verified": "business_identity",
                            "observed_value": "Synthetic Bistro Test",
                            "original_source_url": "https://example.com",
                        }
                    ],
                }
            ],
        },
        "duration_seconds": 1.5,
        "usage": {"total_tokens": 500},
    }

    class FakeProc:
        returncode = 0

        def communicate(self, timeout=None):
            return json.dumps(payload), ""

    monkeypatch.setattr(client, "validate_executable", lambda: (True, "1.5.27"))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: FakeProc())

    parsed, resp = client.run_structured(
        "Find restaurants", DiscoveryBatchOutput, stage_name="test_stage"
    )
    assert parsed.locality == "Sodepur"
    assert len(parsed.restaurants) == 1
    assert resp.conversation_id == "conv_123"


@pytest.mark.parametrize(
    "err_text,exc_cls",
    [
        ("authentication required: please login", AntigravityAuthError),
        ("HTTP 429 quota exceeded limit reached", AntigravityQuotaExhaustedError),
    ],
)
def test_auth_and_quota_classification(isolated_env, monkeypatch, err_text, exc_cls) -> None:
    cfg, _ = isolated_env
    cfg.agy_max_retries = 0
    client = AntigravityClient(cfg)

    class FakeProc:
        returncode = 1

        def communicate(self, timeout=None):
            return json.dumps({"status": "ERROR", "error": err_text}), err_text

    monkeypatch.setattr(client, "validate_executable", lambda: (True, "1.5.27"))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: FakeProc())

    with pytest.raises(exc_cls):
        client.run_prompt("test")


def test_invalid_json_raises(isolated_env, monkeypatch) -> None:
    cfg, _ = isolated_env
    cfg.agy_max_retries = 0
    client = AntigravityClient(cfg)

    class FakeProc:
        returncode = 0

        def communicate(self, timeout=None):
            return "not valid json", ""

    monkeypatch.setattr(client, "validate_executable", lambda: (True, "1.5.27"))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: FakeProc())

    with pytest.raises(AntigravityInvalidResponseError):
        client.run_prompt("test")


def test_cancellation_stops_prompt(isolated_env) -> None:
    cfg, _ = isolated_env
    client = AntigravityClient(cfg)
    client.validate_executable = lambda: (True, "1.5.27")  # type: ignore[method-assign]
    evt = threading.Event()
    evt.set()
    with pytest.raises(AntigravityCancelledError):
        client.run_prompt("test", cancel_event=evt)
