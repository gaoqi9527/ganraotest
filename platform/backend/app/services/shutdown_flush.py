"""Save in-progress lab batches to Excel before process exit."""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.services.active_run_store import read_active_run
from app.services.export_service import ExportService
from app.services.lab_run_control import lab_run_control

logger = logging.getLogger(__name__)


def collect_flush_run_ids() -> list[str]:
    run_ids: set[str] = set()
    stored = read_active_run()
    if stored and stored.get("test_run_id"):
        run_ids.add(str(stored["test_run_id"]))
    run_ids.update(lab_run_control.list_active_run_ids())
    return sorted(run_ids)


def flush_active_runs_to_excel(db: Session) -> list[str]:
    """Best-effort Excel snapshot for active batches (does not stop tests)."""
    exporter = ExportService()
    saved_paths: list[str] = []
    for run_id in collect_flush_run_ids():
        try:
            path = exporter.save_sensitivity_workbook(db, run_id)
        except Exception as exc:
            logger.warning("[ShutdownFlush] save failed run=%s: %s", run_id, exc)
            continue
        if path is not None:
            saved_paths.append(str(path))
            logger.info("[ShutdownFlush] saved run=%s path=%s", run_id, path)
    return saved_paths
