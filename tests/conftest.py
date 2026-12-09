"""Shared pytest fixtures using isolated temporary directories and synthetic data."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from app.config import PROJECT_ROOT, AppConfig, load_config
from app.database.repositories import DatabaseManager
from app.security.auth import hash_password


@pytest.fixture
def isolated_env(tmp_path: Path) -> tuple[AppConfig, DatabaseManager]:
    """Create an isolated temporary project config and SQLite database."""
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(PROJECT_ROOT / "config" / "localities.json", cfg_dir / "localities.json")
    shutil.copy(PROJECT_ROOT / "config" / "services.yaml", cfg_dir / "services.yaml")
    shutil.copy(PROJECT_ROOT / "config" / "settings.example.yaml", cfg_dir / "settings.example.yaml")
    shutil.copytree(PROJECT_ROOT / "prompts", tmp_path / "prompts")

    cfg = load_config(tmp_path)
    cfg.database_path = tmp_path / "data" / "test_acuity.db"
    cfg.sandbox_dir = tmp_path / "data" / "sandbox"
    cfg.reports_daily_dir = tmp_path / "reports" / "daily"
    cfg.reports_master_dir = tmp_path / "reports" / "master"
    cfg.logs_dir = tmp_path / "logs"
    cfg.backups_dir = tmp_path / "backups"
    cfg.admin_username = "admin"
    cfg.admin_password_hash = hash_password("TestPass123!")
    cfg.session_secret = "test_session_secret_key_for_unit_tests_only"
    cfg.ensure_directories()

    db = DatabaseManager(cfg.database_path)
    db.apply_migrations(backup_dir=cfg.backups_dir)
    db.seed_reference_data(cfg)
    return cfg, db
