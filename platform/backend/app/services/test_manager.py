"""Manages active test runs — start, cancel, progress tracking."""

import asyncio
from collections import defaultdict
from datetime import datetime, timezone
from sqlalchemy.orm import Session
from app.models import TestRun, TestPlan, SessionLocal


_instance = None


def get_test_manager():
    global _instance
    if _instance is None:
        _instance = TestManager()
    return _instance


class TestManager:
    """Singleton-like manager for test run lifecycle."""

    def __init__(self):
        self._active_tasks: dict[str, asyncio.Task] = {}
        self._events: dict[str, list[dict]] = defaultdict(list)
        self._progress: dict[str, dict] = {}

    async def start_run(
        self,
        run_id: str,
        db: Session,
        resume: bool = False,
        include_failed: bool = False,
    ) -> None:
        """Start a test run as a background asyncio task."""
        from app.test_engine.sequencer import TestSequencer

        run = db.query(TestRun).filter_by(id=run_id).first()
        run.status = "running"
        run.started_at = datetime.now(timezone.utc)
        db.commit()

        sequencer = TestSequencer(
            run_id=run_id,
            event_callback=self._on_event,
            resume=resume,
            include_failed=include_failed,
        )

        task = asyncio.create_task(self._run_sequencer(sequencer, run_id))
        self._active_tasks[run_id] = task

    def cancel_run(self, run_id: str) -> None:
        if run_id in self._active_tasks:
            self._active_tasks[run_id].cancel()
            db = SessionLocal()
            try:
                run = db.query(TestRun).filter_by(id=run_id).first()
                if run:
                    run.status = "cancelled"
                    run.completed_at = datetime.now(timezone.utc)
                    db.commit()
            finally:
                db.close()

    def get_progress(self, run_id: str) -> dict:
        return self._progress.get(run_id, {})

    def get_events(self, run_id: str) -> list[dict]:
        return self._events.get(run_id, [])

    def is_finished(self, run_id: str) -> bool:
        task = self._active_tasks.get(run_id)
        return task is None or task.done()

    def _on_event(self, run_id: str, event: dict) -> None:
        self._events[run_id].append(event)
        if "progress_pct" in event:
            self._progress[run_id] = event

    async def _run_sequencer(self, sequencer, run_id: str) -> None:
        try:
            await sequencer.run()
            db = SessionLocal()
            try:
                run = db.query(TestRun).filter_by(id=run_id).first()
                if run:
                    run.status = "completed"
                    run.completed_at = datetime.now(timezone.utc)
                    db.commit()
            finally:
                db.close()
        except asyncio.CancelledError:
            pass
        except Exception as e:
            db = SessionLocal()
            try:
                run = db.query(TestRun).filter_by(id=run_id).first()
                if run:
                    run.status = "failed"
                    run.completed_at = datetime.now(timezone.utc)
                    err = str(e).strip() or f"{type(e).__name__}"
                    run.notes = f"{run.notes}\nError: {err}" if run.notes else f"Error: {err}"
                    db.commit()
            finally:
                db.close()
