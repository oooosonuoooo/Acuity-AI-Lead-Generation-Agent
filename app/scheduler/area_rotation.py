"""Geographical locality rotation manager starting with Sodepur."""

from __future__ import annotations

import json
from typing import Any

from app.config import AppConfig
from app.database.repositories import AcuityRepository, DatabaseManager, now_ist_iso


class AreaRotationManager:
    """Deterministic locality selection ensuring full Kolkata coverage without premature repeats."""

    def __init__(self, config: AppConfig, db: DatabaseManager) -> None:
        self.config = config
        self.db = db
        self.repo = AcuityRepository(db)

    def select_next_locality(self) -> dict[str, Any]:
        """Select the next locality in the rotation; start with Sodepur unless already covered."""
        # If there is an interrupted/paused/running canonical run, keep its locality
        incomplete = self.repo.get_latest_incomplete_run()
        if incomplete:
            loc = self.repo.get_locality_by_name(incomplete["locality_name"])
            if loc:
                return loc

        rows = self.repo.list_localities_with_coverage()
        if not rows:
            raise RuntimeError("No active localities seeded in database")

        # Prioritize Sodepur if it is still PENDING in cycle 1
        for r in rows:
            if r["name"].lower() == "sodepur" and r["coverage_status"] == "PENDING":
                return r

        pending = [r for r in rows if r["coverage_status"] in ("PENDING", "IN_PROGRESS")]
        if pending:
            return pending[0]

        # All localities in this cycle were covered/attempted -> advance cycle cleanly
        now = now_ist_iso()
        with self.db.transaction() as tx:
            tx.execute(
                """
                UPDATE area_coverage
                SET rotation_cycle = rotation_cycle + 1,
                    coverage_status = 'PENDING',
                    revisit_required = 1,
                    updated_at = ?
                """,
                (now,),
            )
        refreshed = self.repo.list_localities_with_coverage()
        return refreshed[0]

    def peek_next_locality(self, exclude_area_id: str | None = None) -> dict[str, Any] | None:
        rows = self.repo.list_localities_with_coverage()
        for r in rows:
            if exclude_area_id and r["area_id"] == exclude_area_id:
                continue
            if r["coverage_status"] in ("PENDING", "IN_PROGRESS"):
                return r
        for r in rows:
            if not exclude_area_id or r["area_id"] != exclude_area_id:
                return r
        return rows[0] if rows else None

    def mark_locality_covered(
        self,
        *,
        area_id: str,
        run_id: str,
        run_date: str,
        businesses_discovered: int,
        qualified_leads: int,
        direct_owner_contacts: int,
    ) -> None:
        now = now_ist_iso()
        conn = self.db.connect()
        try:
            row = conn.execute(
                "SELECT * FROM area_coverage WHERE area_id = ?", (area_id,)
            ).fetchone()
            dates = json.loads(row["previous_research_dates_json"]) if row else []
            if run_date not in dates:
                dates.append(run_date)
        finally:
            conn.close()

        with self.db.transaction() as tx:
            tx.execute(
                """
                UPDATE area_coverage
                SET coverage_status = 'COMPLETED',
                    previous_research_dates_json = ?,
                    total_businesses_discovered = total_businesses_discovered + ?,
                    total_qualified_leads = total_qualified_leads + ?,
                    direct_owner_contacts = direct_owner_contacts + ?,
                    last_completed_run_id = ?,
                    last_completed_at = ?,
                    revisit_required = 0,
                    updated_at = ?
                WHERE area_id = ?
                """,
                (
                    json.dumps(dates),
                    businesses_discovered,
                    qualified_leads,
                    direct_owner_contacts,
                    run_id,
                    now,
                    now,
                    area_id,
                ),
            )

    def update_rotation_position(self, area_id: str, new_position: int) -> None:
        now = now_ist_iso()
        with self.db.transaction() as tx:
            tx.execute(
                "UPDATE localities SET rotation_position = ?, updated_at = ? WHERE area_id = ?",
                (int(new_position), now, area_id),
            )
