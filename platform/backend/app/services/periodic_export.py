"""Periodic Excel snapshots for long-running lab batches."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

from app.models import SessionLocal
from app.services.export_service import ExportService
from app.services.lab_run_control import lab_run_control

logger = logging.getLogger(__name__)

AUTO_EXPORT_INTERVAL_S = 30 * 60
CHECK_INTERVAL_S = 30


def save_run_snapshot(run_id: str) -> str | None:
    """Write one in-progress Excel snapshot for a currently active batch."""
    db = SessionLocal()
    try:
        path = ExportService().save_sensitivity_workbook(
            db,
            run_id,
            filename_suffix="snapshot",
        )
        return str(path) if path is not None else None
    finally:
        db.close()


async def run_periodic_export_loop(
    stop_event: asyncio.Event,
    *,
    on_snapshot: Callable[[str, str], Awaitable[None]] | None = None,
) -> None:
    """Export each real in-memory batch every 30 minutes, never stale SQLite runs."""
    last_export_at: dict[str, float] = {}
    try:
        while not stop_event.is_set():
            active_run_ids = set(lab_run_control.list_active_run_ids())
            now = time.monotonic()
            for run_id in active_run_ids:
                started_tracking_at = last_export_at.setdefault(run_id, now)
                if now - started_tracking_at < AUTO_EXPORT_INTERVAL_S:
                    continue
                try:
                    saved_path = await asyncio.to_thread(save_run_snapshot, run_id)
                except Exception:
                    logger.exception("[PeriodicExport] snapshot failed run=%s", run_id)
                    # Retry after the next interval; do not retry the same heavy export repeatedly.
                    last_export_at[run_id] = now
                    continue
                last_export_at[run_id] = now
                if saved_path:
                    logger.info("[PeriodicExport] snapshot saved run=%s path=%s", run_id, saved_path)
                    if on_snapshot is not None:
                        await on_snapshot(run_id, saved_path)

            for run_id in tuple(last_export_at):
                if run_id not in active_run_ids:
                    last_export_at.pop(run_id, None)

            try:
                await asyncio.wait_for(stop_event.wait(), timeout=CHECK_INTERVAL_S)
            except TimeoutError:
                pass
    except asyncio.CancelledError:
        raise
