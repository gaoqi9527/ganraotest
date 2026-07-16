"""Test Run endpoints — create, start, stop, monitor."""

import uuid
import yaml
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.models import get_db, TestRun, TestPlan, TestResult, TaskRecord
from app.schemas.test_run import TestRunCreate, TestRunStatus
from app.services.test_manager import get_test_manager

router = APIRouter()
manager = get_test_manager()


@router.get("/", response_model=list[TestRunStatus])
def list_runs(project_id: str | None = None, db: Session = Depends(get_db)):
    q = db.query(TestRun).order_by(TestRun.created_at.desc())
    if project_id:
        q = q.filter_by(project_id=project_id)
    return q.all()


@router.post("/", status_code=201)
def create_run(data: TestRunCreate, db: Session = Depends(get_db)):
    plan = db.query(TestPlan).filter_by(id=data.test_plan_id).first()
    if not plan:
        raise HTTPException(status_code=400, detail="Test plan not found")
    run = TestRun(
        project_id=data.project_id,
        test_plan_id=data.test_plan_id,
        phone_serial=data.phone_serial,
        phone_model=data.phone_model,
        callbox_name=data.callbox_name,
        notes=data.notes,
        status="pending",
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return {"id": run.id, "status": run.status}


@router.post("/{run_id}/start")
async def start_run(run_id: str, db: Session = Depends(get_db)):
    run = db.query(TestRun).filter_by(id=run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    if run.status in ("running", "completed"):
        raise HTTPException(status_code=400, detail=f"Cannot start run with status {run.status}")
    await manager.start_run(run_id, db, resume=False)
    return {"id": run_id, "status": "running"}


@router.post("/{run_id}/resume")
async def resume_run(
    run_id: str,
    include_failed: bool = False,
    db: Session = Depends(get_db),
):
    """继续未完成任务点；可选包含 fail 一起重试。"""
    run = db.query(TestRun).filter_by(id=run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    if run.status == "running":
        raise HTTPException(status_code=400, detail="Run is already running")
    if run.status == "completed":
        raise HTTPException(status_code=400, detail="Completed run cannot be resumed")

    rows = db.query(TaskRecord).filter_by(test_run_id=run_id).all()
    pending_count = sum(1 for r in rows if r.status in ("pending", "running"))
    fail_count = sum(1 for r in rows if r.status == "fail")
    total_to_run = pending_count + (fail_count if include_failed else 0)
    run.resume_count = int(run.resume_count or 0) + 1
    run.last_resume_at = datetime.now(timezone.utc)
    run.last_resume_include_failed = bool(include_failed)
    db.commit()

    await manager.start_run(run_id, db, resume=True, include_failed=include_failed)
    return {
        "id": run_id,
        "status": "running",
        "mode": "resume",
        "include_failed": include_failed,
        "pending_count": pending_count,
        "fail_count": fail_count,
        "total_to_run": total_to_run,
        "resume_count": run.resume_count,
        "last_resume_at": run.last_resume_at,
    }


@router.post("/{run_id}/rerun-failed")
async def rerun_failed_points(run_id: str, db: Session = Depends(get_db)):
    """基于失败点创建新 run，仅重跑失败任务点。"""
    run = db.query(TestRun).filter_by(id=run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    plan = db.query(TestPlan).filter_by(id=run.test_plan_id).first()
    if not plan:
        raise HTTPException(status_code=404, detail="Test plan not found")

    failed = (
        db.query(TestResult)
        .filter_by(test_run_id=run_id)
        .filter(TestResult.attach_status.in_(["ATTACH_FAIL", "MEASUREMENT_FAIL"]))
        .all()
    )
    if not failed:
        raise HTTPException(status_code=400, detail="No failed points to rerun")

    parsed = yaml.safe_load(plan.yaml_config) or {}
    settings = parsed.get("settings") or {}

    overrides = []
    seen = set()
    for r in failed:
        item = {
            "band": r.band,
            "channel_label": r.channel_label or "M",
            "scenario": r.scenario,
            "is_reference": bool(r.is_reference),
            "iteration": 0 if r.is_reference else int(r.iteration) + 1,
        }
        k = (item["band"], item["channel_label"], item["scenario"], item["is_reference"], item["iteration"])
        if k in seen:
            continue
        seen.add(k)
        overrides.append(item)

    settings["task_overrides"] = overrides
    parsed["settings"] = settings
    parsed["name"] = f"{parsed.get('name', 'Plan')} [rerun_failed]"
    parsed["description"] = f"{parsed.get('description', '')}\n仅重跑失败点，来源 run={run_id}".strip()
    rerun_yaml = yaml.safe_dump(parsed, allow_unicode=True, sort_keys=False)

    rerun_plan = TestPlan(
        project_id=plan.project_id,
        name=f"{plan.name} [rerun_failed]",
        description=f"{plan.description or ''}\n仅重跑失败点，来源 run={run_id}".strip(),
        yaml_config=rerun_yaml,
    )
    db.add(rerun_plan)
    db.flush()

    rerun = TestRun(
        project_id=run.project_id,
        test_plan_id=rerun_plan.id,
        phone_serial=run.phone_serial,
        phone_model=run.phone_model,
        callbox_name=run.callbox_name,
        notes=(run.notes or "") + f"\nrerun_failed_from={run_id}",
        status="pending",
    )
    db.add(rerun)
    db.commit()
    db.refresh(rerun)

    await manager.start_run(rerun.id, db)
    return {"id": rerun.id, "status": "running", "task_overrides": len(overrides)}


@router.get("/{run_id}/failed-points-count")
def get_failed_points_count(run_id: str, db: Session = Depends(get_db)):
    """返回可用于重跑的失败点数量。"""
    run = db.query(TestRun).filter_by(id=run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    failed = (
        db.query(TestResult)
        .filter_by(test_run_id=run_id)
        .filter(TestResult.attach_status.in_(["ATTACH_FAIL", "MEASUREMENT_FAIL"]))
        .all()
    )
    keys = {
        (
            r.band,
            r.channel_label or "M",
            r.scenario,
            bool(r.is_reference),
            0 if r.is_reference else int(r.iteration) + 1,
        )
        for r in failed
    }
    return {"run_id": run_id, "failed_points": len(keys)}


@router.get("/{run_id}/tasks")
def get_run_tasks(run_id: str, status: str | None = None, db: Session = Depends(get_db)):
    """返回任务账本，可按状态过滤。"""
    run = db.query(TestRun).filter_by(id=run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    q = db.query(TaskRecord).filter_by(test_run_id=run_id).order_by(
        TaskRecord.band,
        TaskRecord.channel_label,
        TaskRecord.scenario,
        TaskRecord.iteration,
    )
    if status:
        q = q.filter_by(status=status)
    rows = q.all()
    return [
        {
            "id": r.id,
            "technology": r.technology,
            "band": r.band,
            "channel_label": r.channel_label,
            "dl_channel": r.dl_channel,
            "ul_channel": r.ul_channel,
            "scenario": r.scenario,
            "is_reference": r.is_reference,
            "iteration": r.iteration,
            "status": r.status,
            "retry_count": r.retry_count,
            "failure_reason": r.failure_reason,
            "started_at": r.started_at,
            "ended_at": r.ended_at,
            "result_id": r.result_id,
        }
        for r in rows
    ]


@router.post("/{run_id}/stop")
def stop_run(run_id: str):
    manager.cancel_run(run_id)
    return {"id": run_id, "status": "cancelled"}


@router.get("/{run_id}", response_model=TestRunStatus)
def get_run(run_id: str, db: Session = Depends(get_db)):
    run = db.query(TestRun).filter_by(id=run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    progress = manager.get_progress(run_id)
    return TestRunStatus(
        id=run.id,
        status=run.status,
        progress_pct=progress.get("pct", 0),
        current_band=progress.get("band"),
        current_scenario=progress.get("scenario"),
        elapsed_s=0,
        message=progress.get("message"),
        resume_count=int(run.resume_count or 0),
        last_resume_at=run.last_resume_at,
        last_resume_include_failed=bool(run.last_resume_include_failed),
    )
