"""Central configuration loader for Acuity AI Lead Generation Agent."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Mandatory single AI engine policy
ALLOWED_AI_ENGINE = "antigravity_cli"


def _parse_env_file(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.exists():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        values[key] = val
    return values


def _bool_env(env: dict[str, str], key: str, default: bool) -> bool:
    val = env.get(key)
    if val is None or val == "":
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


def _int_env(env: dict[str, str], key: str, default: int) -> int:
    val = env.get(key)
    if val is None or val == "":
        return default
    try:
        return int(val)
    except ValueError:
        return default


@dataclass
class AppConfig:
    project_root: Path = PROJECT_ROOT
    env: str = "production"
    company_name: str = "Acuity Software Services Pvt. Ltd."
    timezone: str = "Asia/Kolkata"

    database_path: Path = field(default_factory=lambda: PROJECT_ROOT / "data" / "acuity_leads.db")
    sandbox_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "data" / "research_sandbox")
    reports_daily_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "reports" / "daily")
    reports_master_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "reports" / "master")
    logs_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "logs")
    backups_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "backups")

    # AI (Antigravity CLI only)
    ai_engine: str = ALLOWED_AI_ENGINE
    agy_executable: str = "/usr/local/bin/agy"
    agy_model: str = "gemini-4-hydrogen-low"
    agy_effort: str = ""
    agy_timeout_seconds: int = 180
    agy_max_retries: int = 2
    agy_concurrency: int = 1
    agy_max_requests_per_run: int = 12
    agy_batch_size: int = 6
    restrict_runtime_tools: bool = True

    # Research & Scheduler
    min_daily_leads: int = 20
    target_candidates_per_locality: int = 35
    http_timeout_seconds: int = 12
    user_agent: str = "AcuityResearchBot/1.0 (+https://acuitysoftwareservices.com)"
    respect_robots_txt: bool = True
    enable_osm_discovery: bool = True
    scheduler_enabled: bool = True
    schedule_hour: int = 9
    schedule_minute: int = 0
    catchup_missed_runs: bool = True
    catchup_grace_hours: int = 18
    use_wake_lock: bool = True

    # Web Dashboard
    web_host: str = "127.0.0.1"
    web_port: int = 8080
    allow_lan: bool = False
    admin_username: str = "admin"
    admin_password_hash: str = ""
    session_secret: str = ""
    session_timeout_minutes: int = 480
    rate_limit_per_minute: int = 60
    tls_cert_file: str = ""
    tls_key_file: str = ""

    # Email Delivery
    report_recipient: str = "sales@acuitysoftwareservices.com"
    allowed_recipients: list[str] = field(
        default_factory=lambda: ["sales@acuitysoftwareservices.com"]
    )
    gmail_credentials_file: Path = field(
        default_factory=lambda: PROJECT_ROOT / "config" / "gmail_credentials.json"
    )
    gmail_token_file: Path = field(
        default_factory=lambda: PROJECT_ROOT / "config" / "gmail_token.json"
    )
    max_attachment_mb: int = 20

    # Retention
    backup_retention_count: int = 14
    log_retention_days: int = 30

    def ensure_directories(self) -> None:
        for path in (
            self.database_path.parent,
            self.sandbox_dir,
            self.reports_daily_dir,
            self.reports_master_dir,
            self.logs_dir,
            self.backups_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


def _resolve_path(root: Path, raw: str | Path) -> Path:
    p = Path(raw)
    return p if p.is_absolute() else (root / p)


def load_config(project_root: Path | None = None) -> AppConfig:
    root = project_root or PROJECT_ROOT
    env_file_vars = _parse_env_file(root / ".env")
    merged_env = {**env_file_vars, **os.environ}

    settings_path = root / "config" / "settings.yaml"
    if not settings_path.exists():
        settings_path = root / "config" / "settings.example.yaml"

    yaml_cfg: dict[str, Any] = {}
    if settings_path.exists():
        yaml_cfg = yaml.safe_load(settings_path.read_text(encoding="utf-8")) or {}

    app_y = yaml_cfg.get("app", {})
    ai_y = yaml_cfg.get("ai", {})
    res_y = yaml_cfg.get("research", {})
    sch_y = yaml_cfg.get("scheduler", {})
    web_y = yaml_cfg.get("web", {})
    eml_y = yaml_cfg.get("email", {})

    engine = str(ai_y.get("engine", ALLOWED_AI_ENGINE))
    if engine != ALLOWED_AI_ENGINE:
        raise ValueError(
            f"Unsupported AI engine '{engine}'. Only '{ALLOWED_AI_ENGINE}' is permitted."
        )

    allowed_raw = merged_env.get("ACUITY_ALLOWED_RECIPIENTS")
    if allowed_raw:
        allowed_recipients = [x.strip() for x in allowed_raw.split(",") if x.strip()]
    else:
        allowed_recipients = list(
            eml_y.get("allowed_recipients", ["sales@acuitysoftwareservices.com"])
        )

    allow_lan = _bool_env(merged_env, "ACUITY_ALLOW_LAN", bool(web_y.get("allow_lan", False)))
    raw_host = merged_env.get("ACUITY_HOST", "").strip()
    if allow_lan and raw_host in ("", "127.0.0.1", "localhost"):
        effective_host = "0.0.0.0"
    elif raw_host:
        effective_host = raw_host
    else:
        effective_host = "0.0.0.0" if allow_lan else str(web_y.get("host", "127.0.0.1"))

    cfg = AppConfig(
        project_root=root,
        env=merged_env.get("ACUITY_ENV", "production"),
        company_name=str(app_y.get("company", "Acuity Software Services Pvt. Ltd.")),
        timezone=merged_env.get("ACUITY_TIMEZONE", str(app_y.get("timezone", "Asia/Kolkata"))),
        database_path=_resolve_path(
            root,
            merged_env.get("ACUITY_DB_PATH", app_y.get("database_path", "data/acuity_leads.db")),
        ),
        sandbox_dir=_resolve_path(
            root,
            merged_env.get("ACUITY_SANDBOX_DIR", app_y.get("sandbox_dir", "data/research_sandbox")),
        ),
        reports_daily_dir=_resolve_path(
            root, app_y.get("reports_daily_dir", "reports/daily")
        ),
        reports_master_dir=_resolve_path(
            root, app_y.get("reports_master_dir", "reports/master")
        ),
        logs_dir=_resolve_path(root, app_y.get("logs_dir", "logs")),
        backups_dir=_resolve_path(root, app_y.get("backups_dir", "backups")),
        ai_engine=ALLOWED_AI_ENGINE,
        agy_executable=merged_env.get(
            "AGY_EXECUTABLE", str(ai_y.get("executable", "/usr/local/bin/agy"))
        ),
        agy_model=merged_env.get("AGY_MODEL", str(ai_y.get("model", "gemini-4-hydrogen-low"))),
        agy_effort=merged_env.get("AGY_EFFORT", str(ai_y.get("reasoning_effort", ""))),
        agy_timeout_seconds=_int_env(
            merged_env, "AGY_TIMEOUT_SECONDS", int(ai_y.get("timeout_seconds", 180))
        ),
        agy_max_retries=int(ai_y.get("max_retries", 2)),
        agy_concurrency=max(1, min(2, _int_env(merged_env, "AGY_CONCURRENCY", int(ai_y.get("concurrency", 1))))),
        agy_max_requests_per_run=_int_env(
            merged_env, "AGY_MAX_REQUESTS_PER_RUN", int(ai_y.get("max_requests_per_run", 12))
        ),
        agy_batch_size=int(ai_y.get("batch_size", 6)),
        restrict_runtime_tools=bool(ai_y.get("restrict_runtime_tools", True)),
        min_daily_leads=_int_env(
            merged_env, "ACUITY_MIN_DAILY_LEADS", int(res_y.get("min_daily_leads", 20))
        ),
        target_candidates_per_locality=int(res_y.get("target_candidates_per_locality", 35)),
        http_timeout_seconds=int(res_y.get("http_timeout_seconds", 12)),
        user_agent=str(
            res_y.get("user_agent", "AcuityResearchBot/1.0 (+https://acuitysoftwareservices.com)")
        ),
        respect_robots_txt=bool(res_y.get("respect_robots_txt", True)),
        enable_osm_discovery=bool(res_y.get("enable_osm_discovery", True)),
        scheduler_enabled=bool(sch_y.get("enabled", True)),
        schedule_hour=_int_env(
            merged_env, "ACUITY_DAILY_SCHEDULE_HOUR", int(sch_y.get("hour", 9))
        ),
        schedule_minute=_int_env(
            merged_env, "ACUITY_DAILY_SCHEDULE_MINUTE", int(sch_y.get("minute", 0))
        ),
        catchup_missed_runs=_bool_env(
            merged_env, "ACUITY_CATCHUP_MISSED_RUNS", bool(sch_y.get("catchup_missed_runs", True))
        ),
        catchup_grace_hours=int(sch_y.get("catchup_grace_hours", 18)),
        use_wake_lock=_bool_env(merged_env, "ACUITY_USE_WAKE_LOCK", True),
        web_host=effective_host,
        web_port=_int_env(merged_env, "ACUITY_PORT", int(web_y.get("port", 8080))),
        allow_lan=allow_lan,
        admin_username=merged_env.get("ACUITY_ADMIN_USERNAME", "admin"),
        admin_password_hash=merged_env.get("ACUITY_ADMIN_PASSWORD_HASH", ""),
        session_secret=merged_env.get("ACUITY_SESSION_SECRET", ""),
        session_timeout_minutes=int(web_y.get("session_timeout_minutes", 480)),
        rate_limit_per_minute=int(web_y.get("rate_limit_per_minute", 60)),
        tls_cert_file=merged_env.get("ACUITY_TLS_CERT_FILE", ""),
        tls_key_file=merged_env.get("ACUITY_TLS_KEY_FILE", ""),
        report_recipient=merged_env.get(
            "ACUITY_REPORT_RECIPIENT",
            str(eml_y.get("recipient", "sales@acuitysoftwareservices.com")),
        ),
        allowed_recipients=allowed_recipients,
        gmail_credentials_file=_resolve_path(
            root,
            merged_env.get(
                "ACUITY_GMAIL_CREDENTIALS_FILE",
                eml_y.get("credentials_file", "config/gmail_credentials.json"),
            ),
        ),
        gmail_token_file=_resolve_path(
            root,
            merged_env.get(
                "ACUITY_GMAIL_TOKEN_FILE",
                eml_y.get("token_file", "config/gmail_token.json"),
            ),
        ),
        max_attachment_mb=int(eml_y.get("max_attachment_mb", 20)),
        backup_retention_count=_int_env(merged_env, "ACUITY_BACKUP_RETENTION_COUNT", 14),
        log_retention_days=_int_env(merged_env, "ACUITY_LOG_RETENTION_DAYS", 30),
    )
    cfg.ensure_directories()
    return cfg


def load_localities(project_root: Path | None = None) -> list[dict[str, Any]]:
    root = project_root or PROJECT_ROOT
    path = root / "config" / "localities.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return list(data.get("localities", []))


def load_services_catalogue(project_root: Path | None = None) -> dict[str, Any]:
    root = project_root or PROJECT_ROOT
    path = root / "config" / "services.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def save_services_catalogue(data: dict[str, Any], project_root: Path | None = None) -> None:
    root = project_root or PROJECT_ROOT
    path = root / "config" / "services.yaml"
    tmp_path = path.with_suffix(".yaml.tmp")
    tmp_path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    tmp_path.replace(path)


def load_prompts(project_root: Path | None = None) -> dict[str, str]:
    root = project_root or PROJECT_ROOT
    prompts_dir = root / "prompts"
    required = [
        "restaurant_research",
        "contact_verification",
        "digital_audit",
        "competitor_analysis",
        "lead_qualification",
        "sales_pitch",
        "quality_assurance",
    ]
    loaded: dict[str, str] = {}
    for name in required:
        p = prompts_dir / f"{name}.md"
        if p.exists():
            loaded[name] = p.read_text(encoding="utf-8").strip()
    return loaded
