"""Track the current lab matrix batch for headless launcher + UI reconnect."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.runtime_paths import user_data_dir
from app.services.app_settings import active_run_file_path

logger = logging.getLogger(__name__)

ACTIVE_RUN_FILENAME = "active_run.txt"


def _migrate_legacy_active_run(path: Path) -> None:
    legacy = user_data_dir() / ACTIVE_RUN_FILENAME
    if path.is_file() or not legacy.is_file():
        return
    try:
        path.write_text(legacy.read_text(encoding="utf-8"), encoding="utf-8")
        legacy.unlink(missing_ok=True)
        logger.info("[ActiveRun] migrated legacy file to %s", path)
    except OSError as exc:
        logger.warning("[ActiveRun] legacy migrate failed: %s", exc)


def active_run_path() -> Path:
    path = active_run_file_path()
    _migrate_legacy_active_run(path)
    return path


def set_active_run(
    test_run_id: str,
    *,
    instrument_id: str = "",
    phone_serial: str = "",
    source: str = "matrix",
) -> None:
    path = active_run_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "test_run_id": test_run_id,
        "instrument_id": instrument_id,
        "phone_serial": phone_serial,
        "source": source,
        "started_at": datetime.now(timezone.utc).isoformat(),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("[ActiveRun] set run=%s instrument=%s path=%s", test_run_id, instrument_id, path)


def read_active_run() -> dict[str, Any] | None:
    path = active_run_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("[ActiveRun] invalid file: %s", exc)
        return None
    run_id = str(data.get("test_run_id") or "").strip()
    if not run_id:
        return None
    return data


def clear_active_run(test_run_id: str | None = None) -> None:
    path = active_run_path()
    if not path.is_file():
        return
    if test_run_id:
        stored = read_active_run()
        if stored and stored.get("test_run_id") != test_run_id:
            return
    try:
        path.unlink()
        logger.info("[ActiveRun] cleared run=%s", test_run_id or "*")
    except OSError as exc:
        logger.warning("[ActiveRun] clear failed: %s", exc)


def format_run_progress_line(status: dict[str, Any]) -> str:
    """One-line summary for headless console polling."""
    run_id = str(status.get("test_run_id") or "")[:8]
    run_status = str(status.get("status") or "unknown")
    summary = status.get("task_summary") or {}
    tasks = status.get("tasks") or []
    total = len(tasks)
    terminal = {"pass", "fail", "partial", "skipped"}
    done = sum(1 for task in tasks if str(task.get("status") or "") in terminal)
    running_tasks = [
        task for task in tasks if str(task.get("status") or "") == "running"
    ]
    current = running_tasks[0] if running_tasks else None
    if current:
        current_text = (
            f"{current.get('band', '?')} "
            f"DL{current.get('dl_channel', '?')} "
            f"{current.get('scenario', '')}".strip()
        )
    else:
        pending = [task for task in tasks if str(task.get("status") or "") == "pending"]
        if pending:
            nxt = pending[0]
            current_text = (
                f"待跑 {nxt.get('band', '?')} "
                f"DL{nxt.get('dl_channel', '?')}"
            )
        else:
            current_text = "无进行中任务"
    paused = " [暂停]" if status.get("paused") else ""
    parts = [
        f"[进度] 批次 {run_id}",
        f"状态 {run_status}{paused}",
        f"完成 {done}/{total}",
        f"当前 {current_text}",
    ]
    if summary:
        detail = ", ".join(f"{k}={v}" for k, v in sorted(summary.items()))
        parts.append(f"({detail})")
    return " | ".join(parts)
