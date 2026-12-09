"""SQLite connection manager, migrations, backups, and repositories."""

from __future__ import annotations

import json
import shutil
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo

from app.config import AppConfig, load_localities, load_services_catalogue
from app.leads.normalization import normalize_address, normalize_domain, normalize_name, normalize_phone

IST = ZoneInfo("Asia/Kolkata")


def now_ist_iso() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class DatabaseManager:
    """Thread-safe SQLite database wrapper with WAL mode, migrations, and backups."""

    def __init__(self, db_path: Path, migrations_dir: Path | None = None) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.migrations_dir = migrations_dir or (Path(__file__).resolve().parent / "migrations")

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=15000;")
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            yield conn
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()

    def backup_to(self, backup_dir: Path, label: str = "auto") -> Path:
        backup_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(IST).strftime("%Y%m%d_%H%M%S")
        dest = backup_dir / f"acuity_leads_{label}_{ts}.db"
        src_conn = self.connect()
        try:
            dst_conn = sqlite3.connect(str(dest))
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
        finally:
            src_conn.close()
        return dest

    def integrity_check(self) -> tuple[bool, str]:
        conn = self.connect()
        try:
            row = conn.execute("PRAGMA integrity_check;").fetchone()
            msg = str(row[0]) if row else "unknown"
            return (msg.lower() == "ok", msg)
        finally:
            conn.close()

    def apply_migrations(self, backup_dir: Path | None = None) -> list[str]:
        applied: list[str] = []
        conn = self.connect()
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations "
                "(version TEXT PRIMARY KEY, applied_at TEXT NOT NULL);"
            )
            existing = {
                row["version"]
                for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
            }
        finally:
            conn.close()

        sql_files = sorted(self.migrations_dir.glob("*.sql"))
        pending = [p for p in sql_files if p.stem not in existing]
        if pending and backup_dir and self.db_path.exists() and self.db_path.stat().st_size > 0:
            self.backup_to(backup_dir, label="pre_migration")

        for sql_file in pending:
            sql_text = sql_file.read_text(encoding="utf-8")
            with self.transaction() as tx:
                # executescript issues implicit COMMIT, so run statements sequentially safely
                statements = [s.strip() for s in sql_text.split(";\n") if s.strip()]
                for stmt in statements:
                    if stmt.upper().startswith("PRAGMA"):
                        continue
                    tx.execute(stmt)
                tx.execute(
                    "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                    (sql_file.stem, now_ist_iso()),
                )
            applied.append(sql_file.stem)
        return applied

    def seed_reference_data(self, cfg: AppConfig) -> None:
        localities = load_localities(cfg.project_root)
        catalogue = load_services_catalogue(cfg.project_root)
        now = now_ist_iso()

        with self.transaction() as tx:
            for loc in localities:
                area_id = loc["area_id"]
                name = loc["name"]
                tx.execute(
                    """
                    INSERT INTO localities(
                        area_id, name, normalized_name, alternative_names_json,
                        pin_codes_json, zone, rotation_position, active, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    ON CONFLICT(area_id) DO UPDATE SET
                        name = excluded.name,
                        normalized_name = excluded.normalized_name,
                        alternative_names_json = excluded.alternative_names_json,
                        pin_codes_json = excluded.pin_codes_json,
                        zone = excluded.zone,
                        rotation_position = excluded.rotation_position,
                        updated_at = excluded.updated_at
                    """,
                    (
                        area_id,
                        name,
                        normalize_name(name),
                        json.dumps(loc.get("alternative_names", [])),
                        json.dumps(loc.get("pin_codes", [])),
                        loc.get("zone", ""),
                        int(loc["rotation_position"]),
                        now,
                        now,
                    ),
                )
                tx.execute(
                    """
                    INSERT OR IGNORE INTO area_coverage(
                        area_id, rotation_cycle, coverage_status, updated_at
                    ) VALUES (?, 1, 'PENDING', ?)
                    """,
                    (area_id, now),
                )

            categories = catalogue.get("categories", {})
            for cat_key, cat_obj in categories.items():
                cat_label = cat_obj.get("label", cat_key)
                for svc in cat_obj.get("services", []):
                    tx.execute(
                        """
                        INSERT INTO service_catalogue(
                            service_id, category_key, category_label, service_name,
                            enabled, confirmed, description, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(service_id) DO UPDATE SET
                            category_key = excluded.category_key,
                            category_label = excluded.category_label,
                            service_name = excluded.service_name,
                            enabled = excluded.enabled,
                            confirmed = excluded.confirmed,
                            description = excluded.description,
                            updated_at = excluded.updated_at
                        """,
                        (
                            svc["id"],
                            cat_key,
                            cat_label,
                            svc["name"],
                            1 if svc.get("enabled", True) else 0,
                            1 if svc.get("confirmed", True) else 0,
                            svc.get("description", ""),
                            now,
                        ),
                    )


class AcuityRepository:
    """High-level database operations for runs, leads, evidence, and reports."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def get_setting(self, key: str, default: str = "") -> str:
        conn = self.db.connect()
        try:
            row = conn.execute(
                "SELECT setting_value FROM application_settings WHERE setting_key = ?",
                (key,),
            ).fetchone()
            return str(row["setting_value"]) if row else default
        finally:
            conn.close()

    def set_setting(self, key: str, value: str) -> None:
        now = now_ist_iso()
        with self.db.transaction() as tx:
            tx.execute(
                """
                INSERT INTO application_settings(setting_key, setting_value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(setting_key) DO UPDATE SET
                    setting_value = excluded.setting_value,
                    updated_at = excluded.updated_at
                """,
                (key, str(value), now),
            )

    def get_locality_by_name(self, name: str) -> dict[str, Any] | None:
        norm = normalize_name(name)
        conn = self.db.connect()
        try:
            row = conn.execute(
                "SELECT * FROM localities WHERE normalized_name = ? OR LOWER(name) = LOWER(?)",
                (norm, name),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def list_localities_with_coverage(self) -> list[dict[str, Any]]:
        conn = self.db.connect()
        try:
            rows = conn.execute(
                """
                SELECT l.*, ac.rotation_cycle, ac.coverage_status,
                       ac.previous_research_dates_json, ac.total_businesses_discovered,
                       ac.total_qualified_leads, ac.direct_owner_contacts,
                       ac.last_completed_run_id, ac.last_completed_at,
                       ac.revisit_required, ac.revisit_notes
                FROM localities l
                JOIN area_coverage ac ON l.area_id = ac.area_id
                WHERE l.active = 1
                ORDER BY l.rotation_position ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def get_active_or_canonical_run(self, run_date: str, area_id: str) -> dict[str, Any] | None:
        conn = self.db.connect()
        try:
            row = conn.execute(
                """
                SELECT * FROM daily_runs
                WHERE run_date = ? AND area_id = ? AND is_canonical_daily = 1
                  AND status != 'CANCELLED'
                ORDER BY created_at DESC LIMIT 1
                """,
                (run_date, area_id),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def get_latest_incomplete_run(self) -> dict[str, Any] | None:
        conn = self.db.connect()
        try:
            row = conn.execute(
                """
                SELECT * FROM daily_runs
                WHERE status IN ('RUNNING', 'PAUSED', 'INTERRUPTED')
                ORDER BY updated_at DESC LIMIT 1
                """
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def create_run(
        self,
        run_date: str,
        area_id: str,
        locality_name: str,
        trigger_type: str = "scheduled",
        is_canonical_daily: bool = True,
    ) -> dict[str, Any]:
        now = now_ist_iso()
        run_id = f"RUN_{run_date.replace('-', '')}_{area_id}_{uuid.uuid4().hex[:6].upper()}"
        with self.db.transaction() as tx:
            tx.execute(
                """
                INSERT INTO daily_runs(
                    run_id, run_date, area_id, locality_name, trigger_type, status,
                    started_at, is_canonical_daily, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'RUNNING', ?, ?, ?, ?)
                """,
                (
                    run_id,
                    run_date,
                    area_id,
                    locality_name,
                    trigger_type,
                    now,
                    1 if is_canonical_daily else 0,
                    now,
                    now,
                ),
            )
            tx.execute(
                """
                UPDATE area_coverage
                SET coverage_status = CASE WHEN coverage_status = 'COMPLETED' THEN coverage_status ELSE 'IN_PROGRESS' END,
                    updated_at = ?
                WHERE area_id = ?
                """,
                (now, area_id),
            )
        return self.get_run(run_id)  # type: ignore[return-value]

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        conn = self.db.connect()
        try:
            row = conn.execute("SELECT * FROM daily_runs WHERE run_id = ?", (run_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def update_run(self, run_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = now_ist_iso()
        assignments = ", ".join(f"{k} = ?" for k in fields)
        values = list(fields.values()) + [run_id]
        with self.db.transaction() as tx:
            tx.execute(f"UPDATE daily_runs SET {assignments} WHERE run_id = ?", values)

    def save_checkpoint(self, run_id: str, stage_name: str, cursor_index: int, state: dict[str, Any]) -> None:
        now = now_ist_iso()
        cp_id = f"{run_id}__{stage_name}"
        with self.db.transaction() as tx:
            tx.execute(
                """
                INSERT INTO research_checkpoints(checkpoint_id, run_id, stage_name, cursor_index, state_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(checkpoint_id) DO UPDATE SET
                    cursor_index = excluded.cursor_index,
                    state_json = excluded.state_json,
                    updated_at = excluded.updated_at
                """,
                (cp_id, run_id, stage_name, cursor_index, json.dumps(state), now),
            )

    def get_checkpoint(self, run_id: str, stage_name: str) -> dict[str, Any] | None:
        conn = self.db.connect()
        try:
            row = conn.execute(
                "SELECT * FROM research_checkpoints WHERE run_id = ? AND stage_name = ?",
                (run_id, stage_name),
            ).fetchone()
            if not row:
                return None
            out = dict(row)
            out["state"] = json.loads(out.get("state_json") or "{}")
            return out
        finally:
            conn.close()

    def log_agent_execution(
        self,
        run_id: str | None,
        stage_name: str,
        status: str,
        conversation_id: str | None = None,
        model_name: str | None = None,
        duration_seconds: float | None = None,
        usage: dict[str, Any] | None = None,
        error_message: str | None = None,
    ) -> None:
        usage = usage or {}
        with self.db.transaction() as tx:
            tx.execute(
                """
                INSERT INTO agent_execution_logs(
                    log_id, run_id, stage_name, conversation_id, model_name, status,
                    duration_seconds, input_tokens, output_tokens, total_tokens,
                    error_message, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id("AGL"),
                    run_id,
                    stage_name,
                    conversation_id,
                    model_name,
                    status,
                    duration_seconds,
                    usage.get("input_tokens"),
                    usage.get("output_tokens"),
                    usage.get("total_tokens"),
                    error_message,
                    now_ist_iso(),
                ),
            )

    def record_health_check(self, component: str, status: str, details: dict[str, Any]) -> None:
        with self.db.transaction() as tx:
            tx.execute(
                "INSERT INTO system_health(health_id, checked_at, component, status, details_json) VALUES (?, ?, ?, ?, ?)",
                (new_id("HLTH"), now_ist_iso(), component, status, json.dumps(details)),
            )

    def generate_next_lead_id(self) -> str:
        conn = self.db.connect()
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM restaurant_entities WHERE lead_id IS NOT NULL"
            ).fetchone()
            n = int(row["cnt"]) + 1 if row else 1
            while True:
                candidate = f"ACU-{n:05d}"
                exists = conn.execute(
                    "SELECT 1 FROM restaurant_entities WHERE lead_id = ?", (candidate,)
                ).fetchone()
                if not exists:
                    return candidate
                n += 1
        finally:
            conn.close()

    def is_contact_suppressed(self, value: str | None) -> bool:
        if not value:
            return False
        norm = normalize_phone(value) or value.strip().lower()
        conn = self.db.connect()
        try:
            row = conn.execute(
                "SELECT 1 FROM suppressed_contacts WHERE contact_value = ? OR LOWER(contact_value) = LOWER(?)",
                (norm, value.strip()),
            ).fetchone()
            return row is not None
        finally:
            conn.close()

    def suppress_contact(
        self,
        restaurant_id: str | None,
        contact_value: str,
        contact_type: str,
        reason: str,
        suppressed_by: str = "admin",
    ) -> None:
        now = now_ist_iso()
        norm = normalize_phone(contact_value) or contact_value.strip().lower()
        with self.db.transaction() as tx:
            tx.execute(
                """
                INSERT INTO suppressed_contacts(
                    suppression_id, restaurant_id, contact_value, contact_type,
                    reason, suppressed_by, suppressed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (new_id("SUP"), restaurant_id, norm, contact_type, reason, suppressed_by, now),
            )
            if restaurant_id:
                tx.execute(
                    """
                    UPDATE restaurant_contacts
                    SET suppressed = 1, updated_at = ?
                    WHERE restaurant_id = ? AND (normalized_phone = ? OR LOWER(email_address) = LOWER(?) OR raw_phone = ?)
                    """,
                    (now, restaurant_id, norm, contact_value, contact_value),
                )

    def list_qualified_leads(
        self,
        run_id: str | None = None,
        locality: str | None = None,
        priority: str | None = None,
        category: str | None = None,
        search: str | None = None,
        owner_verified: bool | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses = ["r.qualification_status = 'QUALIFIED'"]
        params: list[Any] = []
        if run_id:
            clauses.append("r.first_discovered_run_id = ?")
            params.append(run_id)
        if locality:
            clauses.append("LOWER(r.locality_name) = LOWER(?)")
            params.append(locality)
        if priority:
            clauses.append("ls.lead_priority = ?")
            params.append(priority)
        if category:
            clauses.append("LOWER(r.business_category) LIKE LOWER(?)")
            params.append(f"%{category}%")
        if search:
            clauses.append(
                "(LOWER(r.restaurant_name) LIKE LOWER(?) OR LOWER(COALESCE(r.cuisine,'')) LIKE LOWER(?) "
                "OR LOWER(COALESCE(r.full_address,'')) LIKE LOWER(?) OR LOWER(COALESCE(r.lead_id,'')) LIKE LOWER(?))"
            )
            q = f"%{search}%"
            params.extend([q, q, q, q])
        if owner_verified is True:
            clauses.append("EXISTS (SELECT 1 FROM business_owners bo WHERE bo.restaurant_id = r.restaurant_id)")
        elif owner_verified is False:
            clauses.append("NOT EXISTS (SELECT 1 FROM business_owners bo WHERE bo.restaurant_id = r.restaurant_id)")

        where_sql = " AND ".join(clauses)
        conn = self.db.connect()
        try:
            rows = conn.execute(
                f"""
                SELECT r.*,
                       COALESCE(ls.total_score, 0) AS total_score,
                       COALESCE(ls.lead_priority, 'LOW PRIORITY') AS lead_priority,
                       ls.owner_identity_pts, ls.direct_owner_contact_pts,
                       ls.verified_restaurant_contact_pts, ls.website_digital_opportunity_pts,
                       ls.erp_crm_pos_automation_pts, ls.recent_opening_expansion_pts,
                       ls.other_growth_opportunities_pts,
                       (SELECT bo.full_name FROM business_owners bo WHERE bo.restaurant_id = r.restaurant_id ORDER BY bo.confidence DESC LIMIT 1) AS owner_name,
                       (SELECT bo.designation FROM business_owners bo WHERE bo.restaurant_id = r.restaurant_id ORDER BY bo.confidence DESC LIMIT 1) AS owner_designation,
                       (SELECT bo.direct_business_phone FROM business_owners bo WHERE bo.restaurant_id = r.restaurant_id AND bo.direct_business_phone IS NOT NULL ORDER BY bo.confidence DESC LIMIT 1) AS direct_owner_phone,
                       (SELECT rc.normalized_phone FROM restaurant_contacts rc WHERE rc.restaurant_id = r.restaurant_id AND rc.suppressed = 0 ORDER BY rc.is_primary DESC, rc.is_direct_owner DESC LIMIT 1) AS primary_phone,
                       (SELECT rc.email_address FROM restaurant_contacts rc WHERE rc.restaurant_id = r.restaurant_id AND rc.email_address IS NOT NULL AND rc.suppressed = 0 LIMIT 1) AS primary_email,
                       (SELECT rc.whatsapp_number FROM restaurant_contacts rc WHERE rc.restaurant_id = r.restaurant_id AND rc.whatsapp_advertised = 1 AND rc.suppressed = 0 LIMIT 1) AS whatsapp_number
                FROM restaurant_entities r
                LEFT JOIN lead_scores ls ON ls.score_id = (
                    SELECT s2.score_id FROM lead_scores s2 WHERE s2.restaurant_id = r.restaurant_id ORDER BY s2.scored_at DESC LIMIT 1
                )
                WHERE {where_sql}
                ORDER BY COALESCE(ls.total_score, 0) DESC, r.created_at DESC
                LIMIT ? OFFSET ?
                """,
                (*params, limit, offset),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def get_restaurant_full_detail(self, restaurant_id: str) -> dict[str, Any] | None:
        conn = self.db.connect()
        try:
            ent = conn.execute(
                "SELECT * FROM restaurant_entities WHERE restaurant_id = ?", (restaurant_id,)
            ).fetchone()
            if not ent:
                return None
            out = dict(ent)
            out["owners"] = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM business_owners WHERE restaurant_id = ? ORDER BY confidence DESC",
                    (restaurant_id,),
                ).fetchall()
            ]
            out["contacts"] = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM restaurant_contacts WHERE restaurant_id = ? ORDER BY is_direct_owner DESC, is_primary DESC",
                    (restaurant_id,),
                ).fetchall()
            ]
            out["observations"] = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM contact_observations WHERE restaurant_id = ? ORDER BY observed_at DESC",
                    (restaurant_id,),
                ).fetchall()
            ]
            out["evidence"] = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM source_evidence WHERE restaurant_id = ? ORDER BY verification_timestamp DESC",
                    (restaurant_id,),
                ).fetchall()
            ]
            out["audits"] = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM digital_audits WHERE restaurant_id = ? ORDER BY created_at DESC",
                    (restaurant_id,),
                ).fetchall()
            ]
            out["opportunities"] = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM sales_opportunities WHERE restaurant_id = ? ORDER BY priority_rank ASC",
                    (restaurant_id,),
                ).fetchall()
            ]
            score_row = conn.execute(
                "SELECT * FROM lead_scores WHERE restaurant_id = ? ORDER BY scored_at DESC LIMIT 1",
                (restaurant_id,),
            ).fetchone()
            out["score"] = dict(score_row) if score_row else None
            msg_row = conn.execute(
                "SELECT * FROM sales_messages WHERE restaurant_id = ? ORDER BY updated_at DESC LIMIT 1",
                (restaurant_id,),
            ).fetchone()
            out["sales_message"] = dict(msg_row) if msg_row else None
            out["competitors"] = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT cc.*, ce.restaurant_name AS competitor_name, ce.locality_name AS competitor_locality,
                           ce.official_website AS competitor_website, ce.google_maps_url AS competitor_maps_url,
                           ce.google_rating AS competitor_rating
                    FROM competitor_comparisons cc
                    JOIN competitor_entities ce ON ce.competitor_id = cc.competitor_id
                    WHERE cc.target_restaurant_id = ?
                    """,
                    (restaurant_id,),
                ).fetchall()
            ]
            return out
        finally:
            conn.close()

    def get_dashboard_metrics(self) -> dict[str, Any]:
        conn = self.db.connect()
        try:
            today_str = datetime.now(IST).strftime("%Y-%m-%d")
            latest_run = conn.execute(
                "SELECT * FROM daily_runs ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
            today_leads = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM lead_history lh
                WHERE lh.delivered_date = ?
                """,
                (today_str,),
            ).fetchone()["cnt"]
            total_leads = conn.execute(
                "SELECT COUNT(*) AS cnt FROM restaurant_entities WHERE qualification_status = 'QUALIFIED'"
            ).fetchone()["cnt"]
            verified_owners = conn.execute(
                "SELECT COUNT(DISTINCT restaurant_id) AS cnt FROM business_owners"
            ).fetchone()["cnt"]
            direct_owner_nums = conn.execute(
                "SELECT COUNT(DISTINCT restaurant_id) AS cnt FROM restaurant_contacts WHERE is_direct_owner = 1 AND suppressed = 0 AND normalized_phone IS NOT NULL"
            ).fetchone()["cnt"]
            direct_biz_nums = conn.execute(
                "SELECT COUNT(DISTINCT restaurant_id) AS cnt FROM restaurant_contacts WHERE suppressed = 0 AND normalized_phone IS NOT NULL"
            ).fetchone()["cnt"]
            priority_rows = conn.execute(
                """
                SELECT COALESCE(ls.lead_priority, 'LOW PRIORITY') AS priority, COUNT(*) AS cnt
                FROM restaurant_entities r
                LEFT JOIN lead_scores ls ON ls.score_id = (
                    SELECT s2.score_id FROM lead_scores s2 WHERE s2.restaurant_id = r.restaurant_id ORDER BY s2.scored_at DESC LIMIT 1
                )
                WHERE r.qualification_status = 'QUALIFIED'
                GROUP BY priority
                """
            ).fetchall()
            priorities = {r["priority"]: r["cnt"] for r in priority_rows}
            completed_localities = conn.execute(
                "SELECT COUNT(*) AS cnt FROM area_coverage WHERE coverage_status = 'COMPLETED'"
            ).fetchone()["cnt"]
            total_localities = conn.execute(
                "SELECT COUNT(*) AS cnt FROM localities WHERE active = 1"
            ).fetchone()["cnt"]
            excluded_total = conn.execute(
                "SELECT COUNT(*) AS cnt FROM excluded_leads"
            ).fetchone()["cnt"]
            error_runs = conn.execute(
                "SELECT COUNT(*) AS cnt FROM daily_runs WHERE status IN ('FAILED', 'ERROR', 'INTERRUPTED')"
            ).fetchone()["cnt"]
            email_latest = conn.execute(
                "SELECT * FROM email_delivery ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
            opp_rows = conn.execute(
                "SELECT opportunity_type, COUNT(*) AS cnt FROM sales_opportunities GROUP BY opportunity_type"
            ).fetchall()
            trend_rows = conn.execute(
                """
                SELECT run_date, locality_name, total_qualified_leads, hot_leads, warm_leads, duplicates_removed, excluded_count
                FROM daily_runs
                ORDER BY run_date ASC, created_at ASC LIMIT 30
                """
            ).fetchall()
            return {
                "today_date": today_str,
                "today_leads": today_leads,
                "total_leads": total_leads,
                "verified_owners": verified_owners,
                "direct_owner_numbers": direct_owner_nums,
                "direct_business_numbers": direct_biz_nums,
                "hot_leads": priorities.get("HOT", 0),
                "warm_leads": priorities.get("WARM", 0),
                "potential_leads": priorities.get("POTENTIAL", 0),
                "low_priority_leads": priorities.get("LOW PRIORITY", 0),
                "completed_localities": completed_localities,
                "total_localities": total_localities,
                "excluded_total": excluded_total,
                "error_runs": error_runs,
                "latest_run": dict(latest_run) if latest_run else None,
                "email_latest": dict(email_latest) if email_latest else None,
                "opportunities_by_type": {r["opportunity_type"]: r["cnt"] for r in opp_rows},
                "daily_trends": [dict(r) for r in trend_rows],
            }
        finally:
            conn.close()

    def merge_restaurants(self, keep_id: str, merge_id: str, reason: str = "Manual merge") -> None:
        if keep_id == merge_id:
            raise ValueError("Cannot merge a restaurant into itself")
        now = now_ist_iso()
        with self.db.transaction() as tx:
            merge_row = tx.execute(
                "SELECT restaurant_name, normalized_name FROM restaurant_entities WHERE restaurant_id = ?",
                (merge_id,),
            ).fetchone()
            if not merge_row:
                raise ValueError(f"Restaurant {merge_id} not found")
            tx.execute(
                "INSERT INTO restaurant_aliases(alias_id, restaurant_id, alias_name, normalized_alias, alias_type, created_at) VALUES (?, ?, ?, ?, 'merged', ?)",
                (new_id("ALS"), keep_id, merge_row["restaurant_name"], merge_row["normalized_name"], now),
            )
            for tbl in (
                "restaurant_aliases",
                "restaurant_outlets",
                "business_owners",
                "restaurant_contacts",
                "contact_observations",
                "source_evidence",
                "digital_audits",
                "sales_opportunities",
            ):
                tx.execute(f"UPDATE {tbl} SET restaurant_id = ? WHERE restaurant_id = ?", (keep_id, merge_id))
            tx.execute(
                "INSERT INTO duplicate_records(duplicate_id, candidate_name, matched_restaurant_id, match_reason, similarity_score, resolution_status, decision_notes, decided_at) VALUES (?, ?, ?, 'manual_merge', 1.0, 'MANUALLY_MERGED', ?, ?)",
                (new_id("DUP"), merge_row["restaurant_name"], keep_id, reason, now),
            )
            tx.execute("DELETE FROM restaurant_entities WHERE restaurant_id = ?", (merge_id,))
