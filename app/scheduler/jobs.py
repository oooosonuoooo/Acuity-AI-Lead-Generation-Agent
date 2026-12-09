"""APScheduler 09:00 Asia/Kolkata scheduler, locking, wake-lock, and catch-up recovery."""

from __future__ import annotations

import fcntl
import os
import shutil
import subprocess
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import AppConfig
from app.database.repositories import AcuityRepository, DatabaseManager, now_ist_iso
from app.research.pipeline import ResearchPipeline
from app.scheduler.area_rotation import AreaRotationManager

IST = ZoneInfo("Asia/Kolkata")


@contextmanager
def single_instance_lock(lock_path: Path, blocking: bool = False) -> Iterator[bool]:
    """Acquire an advisory POSIX lock to prevent duplicate scheduled or worker runs."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    flags = fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB)
    acquired = False
    try:
        try:
            fcntl.flock(fd, flags)
            acquired = True
            os.ftruncate(fd, 0)
            os.write(fd, f"{os.getpid()}\n".encode("ascii"))
        except BlockingIOError:
            acquired = False
        yield acquired
    finally:
        if acquired:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


class WakeLockGuard:
    """Acquire Termux wake-lock during active research and release cleanly afterward."""

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled
        self.acquired = False

    def __enter__(self) -> "WakeLockGuard":
        if self.enabled and shutil.which("termux-wake-lock"):
            try:
                subprocess.run(["termux-wake-lock"], timeout=5, check=False, capture_output=True)
                self.acquired = True
            except Exception:
                self.acquired = False
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.acquired and shutil.which("termux-wake-unlock"):
            try:
                subprocess.run(["termux-wake-unlock"], timeout=5, check=False, capture_output=True)
            except Exception:
                pass


class JobCoordinator:
    """Thread-safe manual and scheduled research execution manager."""

    def __init__(self, config: AppConfig, db: DatabaseManager) -> None:
        self.config = config
        self.db = db
        self.repo = AcuityRepository(db)
        self.job_lock_path = config.database_path.parent / "research_job.lock"
        self.scheduler_lock_path = config.database_path.parent / "scheduler_daemon.lock"
        self._active_cancel_event: threading.Event | None = None
        self._active_thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def is_paused(self) -> bool:
        return self.repo.get_setting("scheduler_paused", "false").lower() == "true"

    def set_paused(self, paused: bool) -> None:
        self.repo.set_setting("scheduler_paused", "true" if paused else "false")

    def request_cancel(self) -> bool:
        with self._lock:
            if self._active_cancel_event is not None:
                self._active_cancel_event.set()
                return True
        return False

    def is_job_running(self) -> bool:
        with self._lock:
            if self._active_thread and self._active_thread.is_alive():
                return True
        # Check cross-process lock non-destructively
        with single_instance_lock(self.job_lock_path, blocking=False) as got:
            return not got

    def run_research_sync(
        self,
        *,
        locality_name: str | None = None,
        trigger_type: str = "manual",
        resume_run_id: str | None = None,
        skip_email: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        with single_instance_lock(self.job_lock_path, blocking=False) as acquired:
            if not acquired:
                return {"status": "LOCKED", "error": "Another research job is already running."}

            evt = cancel_event or threading.Event()
            with self._lock:
                self._active_cancel_event = evt
            try:
                with WakeLockGuard(self.config.use_wake_lock):
                    rotation = AreaRotationManager(self.config, self.db)
                    if resume_run_id:
                        run = self.repo.get_run(resume_run_id)
                        if not run:
                            raise ValueError(f"Run {resume_run_id} not found")
                        target_locality = run["locality_name"]
                    elif locality_name:
                        target_locality = locality_name
                    else:
                        loc_obj = rotation.select_next_locality()
                        target_locality = loc_obj["name"]

                    pipeline = ResearchPipeline(self.config, self.db)
                    return pipeline.execute_run(
                        locality_name=target_locality,
                        trigger_type=trigger_type,
                        resume_run_id=resume_run_id,
                        cancel_event=evt,
                        skip_email=skip_email,
                        is_canonical_daily=(trigger_type in ("scheduled", "catchup", "manual_daily")),
                    )
            finally:
                with self._lock:
                    self._active_cancel_event = None

    def start_background_job(
        self,
        *,
        locality_name: str | None = None,
        trigger_type: str = "manual",
        resume_run_id: str | None = None,
        skip_email: bool = False,
    ) -> tuple[bool, str]:
        if self.is_job_running():
            return False, "A research job is already running."

        evt = threading.Event()

        def _worker() -> None:
            try:
                self.run_research_sync(
                    locality_name=locality_name,
                    trigger_type=trigger_type,
                    resume_run_id=resume_run_id,
                    skip_email=skip_email,
                    cancel_event=evt,
                )
            except Exception:
                pass

        t = threading.Thread(target=_worker, daemon=True, name="acuity-research-worker")
        with self._lock:
            self._active_cancel_event = evt
            self._active_thread = t
        t.start()
        return True, "Research job started in background."

    def check_missed_daily_run(self, now_dt: datetime | None = None) -> dict[str, Any] | None:
        """Detect missed 09:00 IST scheduled runs or interrupted jobs requiring catch-up."""
        if self.is_paused() or not self.config.catchup_missed_runs:
            return None

        now = now_dt or datetime.now(IST)
        today_str = now.strftime("%Y-%m-%d")

        # 1. Interrupted / paused run recovery
        incomplete = self.repo.get_latest_incomplete_run()
        if incomplete:
            return {"action": "resume", "run_id": incomplete["run_id"], "locality": incomplete["locality_name"]}

        # 2. Check if today's 09:00 IST schedule window has passed without any canonical run
        scheduled_today = now.replace(
            hour=self.config.schedule_hour,
            minute=self.config.schedule_minute,
            second=0,
            microsecond=0,
        )
        grace_end = scheduled_today + timedelta(hours=self.config.catchup_grace_hours)
        if not (scheduled_today <= now <= grace_end):
            return None

        conn = self.db.connect()
        try:
            row = conn.execute(
                """
                SELECT run_id, status FROM daily_runs
                WHERE run_date = ? AND is_canonical_daily = 1 AND status != 'CANCELLED'
                LIMIT 1
                """,
                (today_str,),
            ).fetchone()
            if row:
                return None
        finally:
            conn.close()

        next_loc = AreaRotationManager(self.config, self.db).select_next_locality()
        return {"action": "catchup", "locality": next_loc["name"]}


def run_scheduler_daemon(config: AppConfig, db: DatabaseManager) -> None:
    """Run the persistent APScheduler daemon with heartbeat and missed-run catchup."""
    coord = JobCoordinator(config, db)
    repo = AcuityRepository(db)

    with single_instance_lock(coord.scheduler_lock_path, blocking=False) as acquired:
        if not acquired:
            raise RuntimeError("Scheduler daemon is already running (lock held).")

        scheduler = BackgroundScheduler(timezone=IST)

        def _daily_tick() -> None:
            if coord.is_paused():
                return
            coord.run_research_sync(trigger_type="scheduled")

        def _heartbeat_tick() -> None:
            now_iso = now_ist_iso()
            job = scheduler.get_job("acuity_daily_research")
            next_run = job.next_run_time.isoformat() if job and job.next_run_time else ""
            repo.set_setting("scheduler_heartbeat", now_iso)
            repo.set_setting("scheduler_next_run", next_run)
            repo.set_setting("scheduler_state", "PAUSED" if coord.is_paused() else "ACTIVE")
            repo.record_health_check(
                "scheduler",
                "PAUSED" if coord.is_paused() else "OK",
                {"pid": os.getpid(), "next_run": next_run, "heartbeat": now_iso},
            )
            # Detect missed run if phone was offline/asleep at 09:00 IST
            if not coord.is_job_running():
                missed = coord.check_missed_daily_run()
                if missed:
                    if missed["action"] == "resume":
                        coord.start_background_job(resume_run_id=missed["run_id"], trigger_type="catchup")
                    else:
                        coord.start_background_job(locality_name=missed["locality"], trigger_type="catchup")

        scheduler.add_job(
            _daily_tick,
            trigger=CronTrigger(
                hour=config.schedule_hour,
                minute=config.schedule_minute,
                timezone=IST,
            ),
            id="acuity_daily_research",
            replace_existing=True,
            misfire_grace_time=3600,
            coalesce=True,
            max_instances=1,
        )
        scheduler.add_job(
            _heartbeat_tick,
            trigger="interval",
            seconds=max(30, config.scheduler_heartbeat_interval_seconds if hasattr(config, "scheduler_heartbeat_interval_seconds") else 60),
            id="acuity_heartbeat",
            replace_existing=True,
            coalesce=True,
            max_instances=1,
        )
        scheduler.start()
        _heartbeat_tick()
        try:
            while True:
                time.sleep(5)
        except (KeyboardInterrupt, SystemExit):
            scheduler.shutdown(wait=False)
            repo.set_setting("scheduler_state", "STOPPED")
