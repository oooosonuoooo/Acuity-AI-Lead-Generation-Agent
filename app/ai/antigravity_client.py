"""Hardened subprocess adapter for the installed Google Antigravity CLI (`agy`)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from app.config import AppConfig
from app.security.sanitizers import redact_secrets

T = TypeVar("T", bound=BaseModel)


class AntigravityError(RuntimeError):
    """Base error for Antigravity CLI failures."""


class AntigravityNotFoundError(AntigravityError):
    """Raised when the configured agy executable cannot be found or run."""


class AntigravityAuthError(AntigravityError):
    """Raised when Antigravity CLI authentication is missing or expired."""


class AntigravityQuotaExhaustedError(AntigravityError):
    """Raised when Antigravity free-tier quota or rate limit is exhausted."""


class AntigravityPermissionDeniedError(AntigravityError):
    """Raised when required tool permissions are denied or blocked."""


class AntigravityNetworkUnavailableError(AntigravityError):
    """Raised when internet research is unavailable."""


class AntigravityTimeoutError(AntigravityError):
    """Raised when a headless run exceeds the configured timeout."""


class AntigravityCancelledError(AntigravityError):
    """Raised when a run is cancelled via cancellation event."""


class AntigravityInvalidResponseError(AntigravityError):
    """Raised when stdout JSON or structured output fails schema validation."""


@dataclass
class AntigravityResponse:
    conversation_id: str | None
    status: str
    raw_response: str
    structured_output: dict[str, Any] | None
    duration_seconds: float
    usage: dict[str, Any] = field(default_factory=dict)
    stderr: str = ""


def _classify_failure(stderr: str, stdout: str, error_msg: str) -> AntigravityError:
    combined = f"{stderr}\n{stdout}\n{error_msg}".lower()
    if any(
        k in combined
        for k in (
            "authentication required",
            "not authenticated",
            "unauthenticated",
            "login required",
            "oauth",
            "invalid credentials",
            "token expired",
        )
    ):
        return AntigravityAuthError(redact_secrets(error_msg or stderr or "Antigravity authentication required"))
    if any(
        k in combined
        for k in (
            "quota",
            "rate limit",
            "too many requests",
            "resource_exhausted",
            "429",
            "limit reached",
            "allowance",
        )
    ):
        return AntigravityQuotaExhaustedError(redact_secrets(error_msg or stderr or "Antigravity quota or rate limit reached"))
    if any(k in combined for k in ("permission denied", "tool denied", "denied by permission")):
        return AntigravityPermissionDeniedError(redact_secrets(error_msg or stderr or "Antigravity tool permission denied"))
    if any(
        k in combined
        for k in (
            "network unreachable",
            "name resolution",
            "dns",
            "connection refused",
            "connection reset",
            "failed to connect",
            "no internet",
            "eai_again",
        )
    ):
        return AntigravityNetworkUnavailableError(redact_secrets(error_msg or stderr or "Network unavailable for Antigravity research"))
    return AntigravityError(redact_secrets(error_msg or stderr or "Antigravity execution failed"))


class AntigravityClient:
    """Wrapper invoking `agy -p` safely via argument arrays with restricted runtime permissions."""

    def __init__(self, config: AppConfig, repo: Any | None = None) -> None:
        self.config = config
        self.repo = repo
        self.executable = self._resolve_executable(config.agy_executable)
        self.config.sandbox_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _resolve_executable(configured_path: str) -> str:
        raw = (configured_path or "").strip()
        if not raw:
            return shutil.which("agy") or "agy"
        if "/" in raw or "\\" in raw:
            return str(Path(raw))
        return shutil.which(raw) or raw

    def validate_executable(self) -> tuple[bool, str]:
        path = Path(self.executable)
        if not path.exists() or not os.access(path, os.X_OK):
            return False, f"Antigravity executable not found or not executable: {self.executable}"
        try:
            proc = subprocess.run(
                [self.executable, "--version"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if proc.returncode != 0:
                return False, redact_secrets(proc.stderr or proc.stdout or "Failed to query agy --version")
            return True, (proc.stdout or "").strip()
        except Exception as exc:
            return False, redact_secrets(str(exc))

    def check_usage(self) -> dict[str, Any]:
        """Inspect current Antigravity quota usage using `agy usage --json`."""
        ok, msg = self.validate_executable()
        if not ok:
            return {"available": False, "error": msg}
        try:
            proc = subprocess.run(
                [self.executable, "usage", "--json"],
                capture_output=True,
                text=True,
                timeout=35,
                check=False,
            )
            out = (proc.stdout or "").strip()
            err = (proc.stderr or "").strip()
            if proc.returncode != 0:
                # Fallback parse if --json is unsupported in some output paths
                return {"available": False, "error": redact_secrets(err or out or f"exit {proc.returncode}")}
            try:
                parsed = json.loads(out)
                return {"available": True, "usage": parsed}
            except json.JSONDecodeError:
                return {"available": True, "raw": out}
        except Exception as exc:
            return {"available": False, "error": redact_secrets(str(exc))}

    def build_restricted_settings(self, allow_web_research: bool = True) -> str:
        """Build strict session-only settings blocking local shell/file/MCP access."""
        allow_rules = ["read_url(*)"] if allow_web_research else []
        settings_obj = {
            "agentMode": "",
            "toolPermission": "request-review",
            "allowNonWorkspaceAccess": False,
            "enableTerminalSandbox": False,
            "disableSlashCommands": True,
            "useG1Credits": False,
            "permissions": {
                "allow": allow_rules,
                "ask": [],
                "deny": [
                    "command(*)",
                    "write_file(*)",
                    "read_file(*)",
                    "execute_url(*)",
                    "download_url(*)",
                    "mcp(*)",
                ],
            },
        }
        return json.dumps(settings_obj, separators=(",", ":"))

    def run_prompt(
        self,
        prompt: str,
        *,
        json_schema: dict[str, Any] | None = None,
        stage_name: str = "general",
        run_id: str | None = None,
        allow_web_research: bool = True,
        timeout_seconds: int | None = None,
        cancel_event: threading.Event | None = None,
    ) -> AntigravityResponse:
        """Invoke `agy -p` with bounded retries, cancellation, and structured output parsing."""
        ok, err_detail = self.validate_executable()
        if not ok:
            raise AntigravityNotFoundError(err_detail)

        timeout_s = timeout_seconds or self.config.agy_timeout_seconds
        cmd: list[str] = [
            self.executable,
            "-p",
            prompt,
            "--output-format",
            "json",
            "--disable-slash-commands",
            "--model",
            self.config.agy_model,
            "--print-timeout",
            f"{timeout_s}s",
        ]
        has_effort_suffix = any(
            self.config.agy_model.endswith(s) for s in ("-low", "-medium", "-high", "-xhigh")
        )
        if self.config.agy_effort and not has_effort_suffix:
            cmd.extend(["--effort", self.config.agy_effort])
        if self.config.restrict_runtime_tools:
            cmd.extend(["--settings", self.build_restricted_settings(allow_web_research=allow_web_research)])
        if json_schema is not None:
            cmd.extend(["--json-schema", json.dumps(json_schema, separators=(",", ":"))])

        max_attempts = max(1, self.config.agy_max_retries + 1)
        last_exc: Exception | None = None

        for attempt in range(1, max_attempts + 1):
            if cancel_event and cancel_event.is_set():
                raise AntigravityCancelledError("Research run cancelled before Antigravity invocation")

            t0 = time.monotonic()
            proc = subprocess.Popen(
                cmd,
                cwd=str(self.config.sandbox_dir),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                stdin=subprocess.DEVNULL,
            )
            try:
                stdout_str, stderr_str = self._communicate_with_cancel(
                    proc, timeout_s + 15, cancel_event
                )
            except AntigravityCancelledError:
                self._terminate_process(proc)
                if self.repo:
                    self.repo.log_agent_execution(
                        run_id, stage_name, "CANCELLED", model_name=self.config.agy_model
                    )
                raise
            except AntigravityTimeoutError:
                self._terminate_process(proc)
                elapsed = time.monotonic() - t0
                if self.repo:
                    self.repo.log_agent_execution(
                        run_id,
                        stage_name,
                        "TIMEOUT",
                        model_name=self.config.agy_model,
                        duration_seconds=elapsed,
                        error_message=f"Timed out after {timeout_s}s (attempt {attempt})",
                    )
                last_exc = AntigravityTimeoutError(f"agy timed out after {timeout_s}s")
                if attempt < max_attempts:
                    time.sleep(min(2 ** attempt, 8))
                    continue
                raise last_exc

            elapsed = time.monotonic() - t0
            parsed = self._parse_stdout_json(stdout_str)
            if parsed is None:
                err_obj = _classify_failure(stderr_str, stdout_str, f"Exit code {proc.returncode}; invalid JSON output")
                if self.repo:
                    self.repo.log_agent_execution(
                        run_id,
                        stage_name,
                        "INVALID_JSON",
                        model_name=self.config.agy_model,
                        duration_seconds=elapsed,
                        error_message=str(err_obj)[:500],
                    )
                # Do not retry auth or quota failures
                if isinstance(err_obj, (AntigravityAuthError, AntigravityQuotaExhaustedError)):
                    raise err_obj
                last_exc = AntigravityInvalidResponseError(str(err_obj))
                if attempt < max_attempts:
                    time.sleep(min(2 ** attempt, 8))
                    continue
                raise last_exc

            status = str(parsed.get("status", "ERROR")).upper()
            conv_id = parsed.get("conversation_id")
            usage = parsed.get("usage") or {}
            err_msg = str(parsed.get("error") or "")

            if self.repo:
                self.repo.log_agent_execution(
                    run_id,
                    stage_name,
                    status,
                    conversation_id=conv_id,
                    model_name=self.config.agy_model,
                    duration_seconds=float(parsed.get("duration_seconds") or elapsed),
                    usage=usage,
                    error_message=redact_secrets(err_msg)[:500] if err_msg else None,
                )

            if status != "SUCCESS" or proc.returncode != 0:
                classified = _classify_failure(stderr_str, stdout_str, err_msg or f"Status={status}")
                if isinstance(
                    classified,
                    (
                        AntigravityAuthError,
                        AntigravityQuotaExhaustedError,
                        AntigravityPermissionDeniedError,
                    ),
                ):
                    raise classified
                last_exc = classified
                if attempt < max_attempts:
                    time.sleep(min(2 ** attempt, 8))
                    continue
                raise classified

            return AntigravityResponse(
                conversation_id=conv_id,
                status=status,
                raw_response=str(parsed.get("response") or ""),
                structured_output=parsed.get("structured_output"),
                duration_seconds=float(parsed.get("duration_seconds") or elapsed),
                usage=usage,
                stderr=redact_secrets(stderr_str),
            )

        assert last_exc is not None
        raise last_exc

    def run_structured(
        self,
        prompt: str,
        model_cls: type[T],
        *,
        stage_name: str,
        run_id: str | None = None,
        allow_web_research: bool = True,
        timeout_seconds: int | None = None,
        cancel_event: threading.Event | None = None,
    ) -> tuple[T, AntigravityResponse]:
        """Run `agy -p` with a Pydantic-derived JSON schema and validate the result."""
        schema = model_cls.model_json_schema()
        resp = self.run_prompt(
            prompt,
            json_schema=schema,
            stage_name=stage_name,
            run_id=run_id,
            allow_web_research=allow_web_research,
            timeout_seconds=timeout_seconds,
            cancel_event=cancel_event,
        )
        payload: Any = resp.structured_output
        if payload is None and resp.raw_response:
            try:
                payload = json.loads(resp.raw_response)
            except json.JSONDecodeError as exc:
                raise AntigravityInvalidResponseError(
                    f"Antigravity output was not valid JSON for {model_cls.__name__}: {exc}"
                ) from exc
        if not isinstance(payload, dict):
            raise AntigravityInvalidResponseError(
                f"Expected JSON object in structured_output for {model_cls.__name__}"
            )
        try:
            validated = model_cls.model_validate(payload)
        except ValidationError as exc:
            raise AntigravityInvalidResponseError(
                f"Schema validation failed for {model_cls.__name__}: {exc}"
            ) from exc
        return validated, resp

    @staticmethod
    def _communicate_with_cancel(
        proc: subprocess.Popen[str],
        timeout_s: int,
        cancel_event: threading.Event | None,
    ) -> tuple[str, str]:
        deadline = time.monotonic() + timeout_s
        while True:
            if cancel_event and cancel_event.is_set():
                raise AntigravityCancelledError("Cancelled while waiting for Antigravity CLI")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AntigravityTimeoutError("Timeout waiting for Antigravity CLI")
            slice_timeout = min(0.5, remaining) if cancel_event else remaining
            try:
                return proc.communicate(timeout=slice_timeout)
            except subprocess.TimeoutExpired:
                if cancel_event and cancel_event.is_set():
                    raise AntigravityCancelledError("Cancelled while waiting for Antigravity CLI")
                if time.monotonic() >= deadline:
                    raise AntigravityTimeoutError("Timeout waiting for Antigravity CLI")

    @staticmethod
    def _terminate_process(proc: subprocess.Popen[str]) -> None:
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=2)
            except Exception:
                pass

    @staticmethod
    def _parse_stdout_json(stdout_str: str) -> dict[str, Any] | None:
        text = (stdout_str or "").strip()
        if not text:
            return None
        try:
            obj = json.loads(text)
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            # Handle occasional multi-line output where last line is the JSON envelope
            for line in reversed(text.splitlines()):
                line = line.strip()
                if line.startswith("{") and line.endswith("}"):
                    try:
                        obj = json.loads(line)
                        if isinstance(obj, dict):
                            return obj
                    except json.JSONDecodeError:
                        continue
            return None
