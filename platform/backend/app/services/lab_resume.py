"""Lab 批次续测、状态查询。"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import EventLog, SearchLog, TaskRecord, TestRun, iso_utc, now_utc
from app.services.export_service import ExportService
from app.services.task_persistence import load_run_channel_config, log_run_event


def list_incomplete_tasks(
    db: Session,
    test_run_id: str,
    *,
    include_failed: bool = True,
    include_partial: bool = True,
) -> list[TaskRecord]:
    statuses = ["pending", "running"]
    if include_failed:
        statuses.append("fail")
    if include_partial:
        statuses.append("partial")
    return (
        db.query(TaskRecord)
        .filter(TaskRecord.test_run_id == test_run_id, TaskRecord.status.in_(statuses))
        .order_by(TaskRecord.id)
        .all()
    )


def reset_all_stale_running_tasks(db: Session) -> int:
    """服务启动时：将所有 running TestRun 里的 stale running Task 标为 partial/pending。"""
    runs = (
        db.query(TestRun)
        .filter(TestRun.status.in_(["running", "pending"]))
        .all()
    )
    total = 0
    for run in runs:
        total += reset_stale_running_tasks(db, run.id)
    return total


def reset_stale_running_tasks(db: Session, test_run_id: str) -> int:
    rows = (
        db.query(TaskRecord)
        .filter_by(test_run_id=test_run_id, status="running")
        .all()
    )
    for task in rows:
        pt_count = (
            db.query(func.count(SearchLog.id))
            .filter_by(task_record_id=task.id)
            .scalar()
            or 0
        )
        task.status = "partial" if pt_count > 0 else "pending"
        task.failure_reason = task.failure_reason or "interrupted"
    if rows:
        run = db.query(TestRun).filter_by(id=test_run_id).first()
        if run and run.status == "completed":
            run.status = "running"
            run.completed_at = None
        db.commit()
    return len(rows)


def finalize_tasks_on_user_stop(db: Session, test_run_id: str) -> dict[str, int]:
    """用户停止：保留已落库测点/事件，将仍 running 的任务标为 partial 或 fail。"""
    rows = (
        db.query(TaskRecord)
        .filter_by(test_run_id=test_run_id, status="running")
        .all()
    )
    partial = 0
    failed = 0
    for task in rows:
        pt_count = (
            db.query(func.count(SearchLog.id))
            .filter_by(task_record_id=task.id)
            .scalar()
            or 0
        )
        if pt_count > 0:
            task.status = "partial"
            task.failure_reason = task.failure_reason or "用户停止测试"
            partial += 1
        else:
            task.status = "fail"
            task.failure_reason = "用户停止测试"
            failed += 1
        task.ended_at = now_utc()
        log_run_event(
            db,
            test_run_id,
            "system",
            "用户停止测试",
            level="warning",
            task_record_id=int(task.id),
            payload={"saved_search_points": int(pt_count)},
            force=True,
        )
    if rows:
        db.commit()
    return {"partial": partial, "failed": failed, "total": len(rows)}


def list_events(
    db: Session,
    *,
    test_run_id: str | None = None,
    task_record_id: int | None = None,
    limit: int = 200,
    since_id: int = 0,
) -> list[dict[str, Any]]:
    """查询 event_log（recovery / system / instrument）。"""
    if since_id > 0:
        q = db.query(EventLog).filter(EventLog.id > int(since_id)).order_by(EventLog.id.asc())
        if test_run_id:
            q = q.filter(EventLog.test_run_id == test_run_id)
        if task_record_id is not None:
            q = q.filter(EventLog.task_record_id == task_record_id)
        rows = q.limit(max(1, min(limit, 1000))).all()
    else:
        q = db.query(EventLog).order_by(EventLog.id.desc())
        if test_run_id:
            q = q.filter(EventLog.test_run_id == test_run_id)
        if task_record_id is not None:
            q = q.filter(EventLog.task_record_id == task_record_id)
        rows = q.limit(max(1, min(limit, 1000))).all()
        rows = list(reversed(rows))
    out: list[dict[str, Any]] = []
    for row in rows:
        payload = None
        if row.payload_json:
            try:
                payload = json.loads(row.payload_json)
            except json.JSONDecodeError:
                payload = row.payload_json
        out.append(
            {
                "id": row.id,
                "test_run_id": row.test_run_id,
                "task_record_id": row.task_record_id,
                "category": row.category,
                "level": row.level,
                "message": row.message,
                "payload": payload,
                "created_at": iso_utc(row.created_at),
            }
        )
    return out


def task_point_count(db: Session, task_id: int) -> int:
    return int(
        db.query(func.count(SearchLog.id)).filter_by(task_record_id=task_id).scalar() or 0
    )


def _notes_human(run: TestRun) -> str:
    if not run.notes:
        return ""
    try:
        data = json.loads(run.notes)
        if isinstance(data, dict):
            return str(data.get("human") or "")
    except json.JSONDecodeError:
        pass
    return run.notes or ""


def get_run_status(db: Session, test_run_id: str) -> dict[str, Any]:
    run = db.query(TestRun).filter_by(id=test_run_id).first()
    if not run:
        raise ValueError(f"TestRun {test_run_id} 不存在")

    tasks = (
        db.query(TaskRecord)
        .filter_by(test_run_id=test_run_id)
        .order_by(TaskRecord.id)
        .all()
    )
    summary: dict[str, int] = {}
    task_rows: list[dict[str, Any]] = []
    for t in tasks:
        summary[t.status] = summary.get(t.status, 0) + 1
        task_rows.append(
            {
                "id": t.id,
                "band": t.band,
                "dl_channel": t.dl_channel,
                "ul_channel": t.ul_channel,
                "scenario": t.scenario,
                "iteration": t.iteration,
                "status": t.status,
                "is_reference": t.is_reference,
                "point_count": task_point_count(db, int(t.id)),
                "failure_reason": t.failure_reason,
                "result_id": t.result_id,
            }
        )

    incomplete = list_incomplete_tasks(db, test_run_id)
    event_count = (
        db.query(func.count(EventLog.id)).filter_by(test_run_id=test_run_id).scalar() or 0
    )
    export_event = (
        db.query(EventLog)
        .filter_by(test_run_id=test_run_id, category="system", message="sensitivity_export_saved")
        .order_by(EventLog.id.desc())
        .first()
    )
    export_path: str | None = None
    if export_event and export_event.payload_json:
        try:
            payload = json.loads(export_event.payload_json)
            export_path = payload.get("path")
        except json.JSONDecodeError:
            export_path = None
    return {
        "test_run_id": test_run_id,
        "status": run.status,
        "phone_serial": run.phone_serial,
        "instrument_id": run.callbox_name,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        "resume_count": int(run.resume_count or 0),
        "has_config": load_run_channel_config(db, test_run_id) is not None,
        "task_summary": summary,
        "incomplete_count": len(incomplete),
        "event_count": int(event_count),
        "export_path": export_path,
        "tasks": task_rows,
    }


def list_resumable_runs(db: Session, limit: int = 20) -> list[dict[str, Any]]:
    runs = (
        db.query(TestRun)
        .filter(TestRun.callbox_name.isnot(None))
        .order_by(TestRun.created_at.desc())
        .limit(limit * 3)
        .all()
    )
    out: list[dict[str, Any]] = []
    for run in runs:
        incomplete = list_incomplete_tasks(db, run.id)
        if not incomplete and run.status == "completed":
            continue
        if run.status not in ("running", "failed", "pending") and not incomplete:
            continue
        out.append(
            {
                "test_run_id": run.id,
                "status": run.status,
                "instrument_id": run.callbox_name,
                "phone_serial": run.phone_serial,
                "created_at": run.created_at.isoformat() if run.created_at else None,
                "incomplete_count": len(incomplete),
                "notes": _notes_human(run),
            }
        )
        if len(out) >= limit:
            break
    return out


def _auto_save_sensitivity_workbook(db: Session, test_run_id: str) -> str | None:
    try:
        saved_path = ExportService().save_sensitivity_workbook(db, test_run_id)
        if saved_path is None:
            return None
        path_text = str(saved_path)
        log_run_event(
            db,
            test_run_id,
            "system",
            "sensitivity_export_saved",
            payload={"path": path_text},
            force=True,
        )
        return path_text
    except Exception:
        return None


def finalize_lab_run(db: Session, test_run_id: str) -> None:
    run = db.query(TestRun).filter_by(id=test_run_id).first()
    if not run:
        return
    tasks = db.query(TaskRecord).filter_by(test_run_id=test_run_id).all()
    if not tasks:
        return
    statuses = {t.status for t in tasks}
    if statuses <= {"pass"}:
        run.status = "completed"
    elif any(t.status == "pass" for t in tasks):
        run.status = "completed"
    else:
        run.status = "failed"
    run.completed_at = now_utc()
    db.commit()
    _auto_save_sensitivity_workbook(db, test_run_id)
