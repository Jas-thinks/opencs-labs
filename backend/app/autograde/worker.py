"""Dedicated grading worker pool (claims only autograde_* jobs)."""

from __future__ import annotations

import datetime as dt
import logging
import threading

from sqlalchemy import delete

from app.autograde.models import AutogradeRun
from app.autograde.service import AutogradeService
from app.core.config import settings
from app.core.jobs import AUTOGRADE_KINDS, JobWorker

logger = logging.getLogger("opencs.autograde")


def _handle_run(db, payload: dict) -> None:
    AutogradeService(db).execute_run(payload["run_id"])


def _handle_verify(db, payload: dict) -> None:
    AutogradeService(db).execute_verify(
        payload["assignment_id"], payload["spec_id"],
        bool(payload.get("acknowledge_starter", False)),
    )


def _handle_generate(db, payload: dict) -> None:
    AutogradeService(db).execute_generate(payload["assignment_id"], payload["spec_id"])


def _handle_prune(db, payload: dict) -> None:
    from app.core.time import now_utc

    cutoff = now_utc() - dt.timedelta(days=settings.autograde_try_retention_days)
    db.execute(delete(AutogradeRun).where(
        AutogradeRun.trigger == "try", AutogradeRun.created_at < cutoff))
    db.commit()


class GradingWorkerPool:
    def __init__(self) -> None:
        self.worker = JobWorker()
        self.worker.handlers.update({
            "autograde_submission": _handle_run,
            "autograde_try": _handle_run,
            "autograde_verify": _handle_verify,
            "autograde_generate": _handle_generate,
            "prune_autograde_try_runs": _handle_prune,
        })
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        parallel = max(1, int(settings.autograde_max_parallel))
        for index in range(parallel):
            thread = threading.Thread(target=self._loop, name=f"opencs-grading-{index}",
                                      daemon=True)
            thread.start()
            self._threads.append(thread)
        logger.info("grading worker pool started (%s thread(s))", parallel)

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                processed = self.worker.run_once(kinds=AUTOGRADE_KINDS, exclude_kinds=())
            except Exception:  # noqa: BLE001 - the loop must survive a bad job
                logger.exception("grading worker tick failed")
                processed = False
            if not processed:
                self._stop.wait(max(1, int(settings.autograde_poll_seconds)))
