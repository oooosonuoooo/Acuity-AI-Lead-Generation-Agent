"""Unified CLI entrypoint for Acuity AI Restaurant Lead Generation Agent."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import sys
from pathlib import Path

from app.ai.antigravity_client import AntigravityClient
from app.config import load_config
from app.database.repositories import AcuityRepository, DatabaseManager, now_ist_iso
from app.email.gmail_delivery import GmailDeliveryService
from app.reports.excel_export import generate_daily_and_master_workbooks, import_historical_excel
from app.scheduler.area_rotation import AreaRotationManager
from app.scheduler.jobs import JobCoordinator, run_scheduler_daemon
from app.security.auth import hash_password


def _detect_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def cmd_init_db() -> int:
    cfg = load_config()
    db = DatabaseManager(cfg.database_path)
    applied = db.apply_migrations(backup_dir=cfg.backups_dir)
    db.seed_reference_data(cfg)
    ok, msg = db.integrity_check()
    print(json.dumps({"migrations_applied": applied, "integrity_ok": ok, "integrity_msg": msg}, indent=2))
    return 0 if ok else 1


def cmd_set_password(username: str, password: str) -> int:
    cfg = load_config()
    db = DatabaseManager(cfg.database_path)
    db.apply_migrations(backup_dir=cfg.backups_dir)
    repo = AcuityRepository(db)
    pw_hash = hash_password(password)
    repo.set_setting("admin_username", username)
    repo.set_setting("admin_password_hash", pw_hash)
    print(f"Updated dashboard credentials for user '{username}' in SQLite settings.")
    return 0


def cmd_web() -> int:
    from waitress import serve
    from app.web.routes import create_app

    cfg = load_config()
    db = DatabaseManager(cfg.database_path)
    db.apply_migrations(backup_dir=cfg.backups_dir)
    db.seed_reference_data(cfg)

    app = create_app(cfg, db)
    lan_ip = _detect_lan_ip()
    print(f"Starting Acuity AI Web Dashboard on http://{cfg.web_host}:{cfg.web_port} (LAN: http://{lan_ip}:{cfg.web_port})")
    serve(app, host=cfg.web_host, port=cfg.web_port, threads=4)
    return 0


def cmd_scheduler() -> int:
    cfg = load_config()
    db = DatabaseManager(cfg.database_path)
    db.apply_migrations(backup_dir=cfg.backups_dir)
    db.seed_reference_data(cfg)
    print(f"Starting Acuity AI Daily Scheduler ({cfg.schedule_hour:02d}:{cfg.schedule_minute:02d} {cfg.timezone})")
    run_scheduler_daemon(cfg, db)
    return 0


def cmd_run_now(locality: str | None, resume_run_id: str | None, skip_email: bool) -> int:
    cfg = load_config()
    db = DatabaseManager(cfg.database_path)
    db.apply_migrations(backup_dir=cfg.backups_dir)
    db.seed_reference_data(cfg)
    coord = JobCoordinator(cfg, db)
    res = coord.run_research_sync(
        locality_name=locality,
        trigger_type="manual_daily",
        resume_run_id=resume_run_id,
        skip_email=skip_email,
    )
    print(json.dumps(res, indent=2))
    return 0


def cmd_doctor() -> int:
    cfg = load_config()
    db = DatabaseManager(cfg.database_path)
    if cfg.database_path.exists():
        db_ok, db_msg = db.integrity_check()
    else:
        db_ok, db_msg = False, "Database not initialized yet"

    ai = AntigravityClient(cfg)
    agy_ok, agy_msg = ai.validate_executable()
    usage = ai.check_usage() if agy_ok else {"available": False}

    import requests

    try:
        r = requests.head("https://www.google.com", timeout=5)
        net_ok = r.status_code < 500
    except Exception as exc:
        net_ok = False

    gmail_auth = GmailDeliveryService(cfg, db).authorization_status() if cfg.database_path.exists() else {"authorized": False, "state": "DB_NOT_INIT"}
    disk = shutil.disk_usage(cfg.project_root)
    lan_ip = _detect_lan_ip()

    repo = AcuityRepository(db) if cfg.database_path.exists() else None
    scheduler_hb = repo.get_setting("scheduler_heartbeat", "never") if repo else "n/a"
    scheduler_state = repo.get_setting("scheduler_state", "UNKNOWN") if repo else "UNKNOWN"
    next_loc = (
        AreaRotationManager(cfg, db).peek_next_locality()["name"]
        if cfg.database_path.exists()
        else "Sodepur"
    )

    recent_failures: list[dict] = []
    if cfg.database_path.exists():
        conn = db.connect()
        try:
            recent_failures = [
                dict(row)
                for row in conn.execute(
                    "SELECT run_id, locality_name, status, error_message, updated_at FROM daily_runs WHERE status IN ('FAILED','PAUSED','ERROR') ORDER BY updated_at DESC LIMIT 5"
                ).fetchall()
            ]
        finally:
            conn.close()

    report = {
        "checked_at": now_ist_iso(),
        "project_root": str(cfg.project_root),
        "lan_ip": lan_ip,
        "dashboard_url": f"http://{lan_ip}:{cfg.web_port}",
        "antigravity_ok": agy_ok,
        "antigravity_version": agy_msg,
        "antigravity_usage": usage,
        "internet_ok": net_ok,
        "database_ok": db_ok,
        "database_integrity": db_msg,
        "gmail_status": gmail_auth,
        "scheduler_state": scheduler_state,
        "scheduler_heartbeat": scheduler_hb,
        "next_locality": next_loc,
        "storage_free_gb": round(disk.free / (1024 ** 3), 2),
        "storage_total_gb": round(disk.total / (1024 ** 3), 2),
        "recent_failures": recent_failures,
    }
    print(json.dumps(report, indent=2))
    return 0 if (agy_ok and db_ok) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Acuity AI Restaurant Lead Generation CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="Initialize and migrate SQLite database")
    sub.add_parser("web", help="Run LAN web dashboard via Waitress")
    sub.add_parser("scheduler", help="Run 09:00 Asia/Kolkata scheduler daemon")

    p_run = sub.add_parser("run-now", help="Execute research run immediately")
    p_run.add_argument("--locality", default=None)
    p_run.add_argument("--resume-run-id", default=None)
    p_run.add_argument("--skip-email", action="store_true")

    sub.add_parser("doctor", help="Run full system & dependency diagnostics")
    sub.add_parser("auth-gmail", help="Run one-time Gmail API OAuth consent")

    p_pw = sub.add_parser("set-password", help="Set dashboard admin password hash")
    p_pw.add_argument("--username", default="admin")
    p_pw.add_argument("--password", required=True)

    p_exp = sub.add_parser("export-excel", help="Regenerate daily & master Excel workbooks")
    p_exp.add_argument("--run-id", required=True)

    p_imp = sub.add_parser("import-excel", help="Import historical Excel leads into SQLite")
    p_imp.add_argument("path")

    args = parser.parse_args(argv)
    if args.command == "init-db":
        return cmd_init_db()
    if args.command == "web":
        return cmd_web()
    if args.command == "scheduler":
        return cmd_scheduler()
    if args.command == "run-now":
        return cmd_run_now(args.locality, args.resume_run_id, args.skip_email)
    if args.command == "doctor":
        return cmd_doctor()
    if args.command == "auth-gmail":
        cfg = load_config()
        db = DatabaseManager(cfg.database_path)
        db.apply_migrations(backup_dir=cfg.backups_dir)
        token_path = GmailDeliveryService(cfg, db).run_interactive_oauth()
        print(f"Gmail OAuth token saved cleanly to {token_path}")
        return 0
    if args.command == "set-password":
        return cmd_set_password(args.username, args.password)
    if args.command == "export-excel":
        cfg = load_config()
        db = DatabaseManager(cfg.database_path)
        daily_p, master_p = generate_daily_and_master_workbooks(cfg, db, run_id=args.run_id)
        print(json.dumps({"daily": str(daily_p), "master": str(master_p)}, indent=2))
        return 0
    if args.command == "import-excel":
        cfg = load_config()
        db = DatabaseManager(cfg.database_path)
        db.apply_migrations(backup_dir=cfg.backups_dir)
        res = import_historical_excel(db, Path(args.path))
        print(json.dumps(res, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
