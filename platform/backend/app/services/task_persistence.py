"""任务级持久化：TestRun / TaskRecord / SearchLog 边测边存。"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, asdict, fields
from typing import Any, TYPE_CHECKING

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.instruments.drivers.callbox.base import SensitivityResult
from app.instruments.setup import InstrumentSetup
from app.models import (
    EventLog,
    Project,
    SearchLog,
    TaskRecord,
    TestPlan,
    TestResult,
    TestRun,
    iso_utc,
    now_utc,
)

if TYPE_CHECKING:
    from app.test_engine.channel_runner import ChannelRunConfig

LAB_PROJECT_CODE = "LAB"
LAB_PLAN_NAME = "ad-hoc-channel"


def serialize_channel_config(cfg: "ChannelRunConfig") -> dict[str, Any]:
    """ChannelRunConfig → 可 JSON 序列化字典。"""
    from app.test_engine.channel_runner import ChannelRunConfig

    if not isinstance(cfg, ChannelRunConfig):
        raise TypeError("cfg must be ChannelRunConfig")
    data = asdict(cfg)
    for key in ("test_run_id", "resume_task_id", "finalize_run"):
        data.pop(key, None)
    return data


def _notes_payload(run: TestRun) -> dict[str, Any]:
    if not run.notes:
        return {}
    try:
        data = json.loads(run.notes)
        return data if isinstance(data, dict) else {"human": run.notes}
    except json.JSONDecodeError:
        return {"human": run.notes}


def save_run_channel_config(db: Session, test_run_id: str, cfg: "ChannelRunConfig") -> None:
    run = db.query(TestRun).filter_by(id=test_run_id).first()
    if not run:
        raise ValueError(f"TestRun {test_run_id} 不存在")
    payload = _notes_payload(run)
    payload["channel_config"] = serialize_channel_config(cfg)
    if not payload.get("human"):
        payload["human"] = cfg.run_notes or run.notes or ""
    run.notes = json.dumps(payload, ensure_ascii=False)
    db.commit()


def load_run_channel_config(db: Session, test_run_id: str) -> dict[str, Any] | None:
    run = db.query(TestRun).filter_by(id=test_run_id).first()
    if not run:
        return None
    cfg = _notes_payload(run).get("channel_config")
    return cfg if isinstance(cfg, dict) else None


def deserialize_channel_config(data: dict[str, Any], **overrides: Any) -> "ChannelRunConfig":
    from app.test_engine.channel_runner import ChannelRunConfig

    valid = {f.name for f in fields(ChannelRunConfig)}
    merged = {k: v for k, v in data.items() if k in valid}
    merged.update(overrides)
    return ChannelRunConfig(**merged)


def log_run_event(
    db: Session,
    test_run_id: str,
    category: str,
    message: str,
    *,
    level: str = "info",
    task_record_id: int | None = None,
    payload: dict[str, Any] | None = None,
    force: bool = False,
) -> None:
    """Run 级事件落库（续测、批次收尾等）。暂停期间默认跳过，force=True 时强制写入。"""
    from app.services.lab_run_control import lab_run_control

    if not force and not lab_run_control.should_persist_logs(test_run_id):
        return
    row = EventLog(
        test_run_id=test_run_id,
        task_record_id=task_record_id,
        category=category,
        level=level,
        message=message,
        payload_json=json.dumps(payload, ensure_ascii=False) if payload else None,
    )
    db.add(row)
    db.commit()


def reopen_channel_task(
    db: Session,
    test_run_id: str,
    task_record_id: int,
    *,
    clear_points: bool = False,
) -> ChannelTaskHandle:
    """续测：重置 Task 状态，可选清空已落库测点。"""
    task = (
        db.query(TaskRecord)
        .filter_by(id=task_record_id, test_run_id=test_run_id)
        .first()
    )
    if not task:
        raise ValueError(f"TaskRecord {task_record_id} 不存在")

    if clear_points:
        db.query(SearchLog).filter_by(task_record_id=task_record_id).delete()

    if task.result_id:
        old = db.query(TestResult).filter_by(id=task.result_id).first()
        if old:
            db.delete(old)
        task.result_id = None

    task.status = "running"
    task.started_at = now_utc()
    task.ended_at = None
    task.failure_reason = None
    task.retry_count = int(task.retry_count or 0) + 1
    db.commit()

    handle = ChannelTaskHandle(db=db, test_run_id=test_run_id, task_record_id=task_record_id)
    handle.log_event(
        "system",
        "channel_task_resume",
        payload={"retry_count": task.retry_count, "cleared_points": clear_points},
    )
    return handle


def ensure_lab_fixtures(db: Session) -> tuple[str, str]:
    """确保 Lab adhoc 用的 Project / TestPlan 存在。"""
    project = db.query(Project).filter_by(code=LAB_PROJECT_CODE).first()
    if not project:
        project = Project(
            id=str(uuid.uuid4()),
            name="Lab Ad-hoc",
            code=LAB_PROJECT_CODE,
            description="实验室单信道 / 稳定性临时任务",
        )
        db.add(project)
        db.flush()
    plan = (
        db.query(TestPlan)
        .filter_by(project_id=project.id, name=LAB_PLAN_NAME)
        .first()
    )
    if not plan:
        plan = TestPlan(
            id=str(uuid.uuid4()),
            project_id=project.id,
            name=LAB_PLAN_NAME,
            description="Channel E2E sensitivity",
            yaml_config="technologies: []\nscenarios: []\n",
        )
        db.add(plan)
        db.flush()
    db.commit()
    return project.id, plan.id


def create_lab_test_run(
    db: Session,
    *,
    instrument_id: str,
    phone_serial: str,
    notes: str = "",
) -> str:
    """创建一次 Lab 批次 TestRun。"""
    project_id, plan_id = ensure_lab_fixtures(db)
    run = TestRun(
        id=str(uuid.uuid4()),
        project_id=project_id,
        test_plan_id=plan_id,
        status="running",
        started_at=now_utc(),
        phone_serial=phone_serial or "unknown",
        callbox_name=instrument_id,
        notes=notes or None,
    )
    db.add(run)
    db.commit()
    return run.id


@dataclass
class ChannelTaskHandle:
    """单信道任务持久化句柄（持有 DB Session，测点立即 commit）。"""

    db: Session
    test_run_id: str
    task_record_id: int
    _seq: int = 0

    def __post_init__(self) -> None:
        max_seq = (
            self.db.query(func.max(SearchLog.seq))
            .filter_by(task_record_id=self.task_record_id)
            .scalar()
        )
        self._seq = int(max_seq or 0)

    def log_event(
        self,
        category: str,
        message: str,
        *,
        level: str = "info",
        payload: dict[str, Any] | None = None,
        force: bool = False,
    ) -> None:
        from app.services.lab_run_control import lab_run_control

        if not force and not lab_run_control.should_persist_logs(self.test_run_id):
            return
        row = EventLog(
            test_run_id=self.test_run_id,
            task_record_id=self.task_record_id,
            category=category,
            level=level,
            message=message,
            payload_json=json.dumps(payload, ensure_ascii=False) if payload else None,
        )
        self.db.add(row)
        self.db.commit()

    def clear_search_points(self) -> None:
        """清空本任务已落库的探底点（掉链重测前调用）。"""
        self.db.query(SearchLog).filter_by(task_record_id=self.task_record_id).delete()
        self._seq = 0
        self.db.commit()

    def record_point(self, point: dict[str, Any]) -> None:
        """每测完一个功率点立即落库。"""
        from app.services.lab_run_control import lab_run_control

        if not lab_run_control.should_persist_logs(self.test_run_id):
            return
        self._seq += 1
        samples = point.get("samples")
        known = {
            "power_dbm",
            "bler",
            "stage",
            "callstatic",
            "callstat",
            "tx_power_dbm",
            "rsrp_report",
            "link_lost",
            "link_abort_reason",
            "fine_debounced",
            "samples",
        }
        extra = {k: v for k, v in point.items() if k not in known}
        row = SearchLog(
            test_run_id=self.test_run_id,
            task_record_id=self.task_record_id,
            seq=self._seq,
            power_dbm=float(point.get("power_dbm", 0)),
            bler=float(point.get("bler", 1.0)),
            stage=point.get("stage"),
            callstatic=point.get("callstatic"),
            callstat=point.get("callstat"),
            tx_power_dbm=point.get("tx_power_dbm"),
            rsrp_report=point.get("rsrp_report"),
            link_lost=bool(point.get("link_lost")),
            link_abort_reason=point.get("link_abort_reason"),
            fine_debounced=point.get("fine_debounced"),
            samples_json=json.dumps(samples, ensure_ascii=False) if samples else None,
            extra_json=json.dumps(extra, ensure_ascii=False) if extra else None,
            measured_at=now_utc(),
        )
        self.db.add(row)
        self.db.commit()

    def _point_count(self) -> int:
        return (
            self.db.query(func.count(SearchLog.id))
            .filter_by(task_record_id=self.task_record_id)
            .scalar()
            or 0
        )

    def complete(self, sens: SensitivityResult, setup: InstrumentSetup, *, finalize_run: bool = True) -> int:
        """任务成功：写入 TestResult 并标记 pass。"""
        task = self.db.query(TaskRecord).filter_by(id=self.task_record_id).first()
        if not task:
            raise RuntimeError(f"TaskRecord {self.task_record_id} 不存在")

        result = TestResult(
            test_run_id=self.test_run_id,
            technology=task.technology,
            band=task.band,
            channel_label=task.channel_label,
            scenario=task.scenario,
            is_reference=task.is_reference,
            iteration=task.iteration,
            sensitivity_dbm=float(sens.sensitivity_dbm),
            target_bler=float(sens.target_bler),
            achieved_bler=float(sens.achieved_bler),
            measurement_duration_s=float(sens.measurement_time_s),
            sweep_data_json=json.dumps(sens.sweep_data, ensure_ascii=False),
            attach_status="OK",
            floor_hit=float(sens.sensitivity_dbm) <= -119.5,
        )
        self.db.add(result)
        self.db.flush()
        compute_desense_for_result(self.db, self.test_run_id, task, result)

        task.status = "pass"
        task.result_id = result.id
        task.ended_at = now_utc()
        task.failure_reason = None
        if finalize_run:
            self._sync_test_run_status()
        self.db.commit()
        return int(result.id)

    def fail(self, reason: str, *, finalize_run: bool = True) -> None:
        """任务失败；若已有测点则标 partial。"""
        task = self.db.query(TaskRecord).filter_by(id=self.task_record_id).first()
        if not task:
            return
        has_points = self._point_count() > 0
        task.status = "partial" if has_points else "fail"
        task.failure_reason = reason
        task.ended_at = now_utc()
        self.log_event("system", reason, level="error", force=True)
        if finalize_run:
            self._sync_test_run_status()
        self.db.commit()

    def _sync_test_run_status(self) -> None:
        run = self.db.query(TestRun).filter_by(id=self.test_run_id).first()
        if not run:
            return
        tasks = self.db.query(TaskRecord).filter_by(test_run_id=self.test_run_id).all()
        if not tasks:
            return
        statuses = {t.status for t in tasks}
        if statuses <= {"pass"}:
            run.status = "completed"
            run.completed_at = now_utc()
        elif "running" in statuses:
            run.status = "running"
        elif statuses & {"partial", "fail"}:
            if all(s in ("pass", "partial", "fail", "skipped") for s in statuses):
                run.status = "failed" if "fail" in statuses and "pass" not in statuses else "completed"
                run.completed_at = now_utc()
            else:
                run.status = "running"


def start_channel_task(
    db: Session,
    *,
    instrument_id: str,
    phone_serial: str,
    band: str,
    setup: InstrumentSetup,
    scenario: str = "idle",
    is_reference: bool = True,
    technology: str = "LTE",
    channel_label: str | None = None,
    iteration: int = 0,
    test_run_id: str | None = None,
    run_notes: str = "",
) -> ChannelTaskHandle:
    """创建或复用 TestRun，并开启一个 running 状态的 TaskRecord。"""
    if test_run_id:
        run_id = test_run_id
        run = db.query(TestRun).filter_by(id=run_id).first()
        if not run:
            raise ValueError(f"TestRun {run_id} 不存在")
        if run.status not in ("running", "pending"):
            run.status = "running"
    else:
        run_id = create_lab_test_run(
            db,
            instrument_id=instrument_id,
            phone_serial=phone_serial,
            notes=run_notes,
        )

    task = TaskRecord(
        test_run_id=run_id,
        technology=technology,
        band=band.upper(),
        channel_label=channel_label,
        dl_channel=int(setup.dl_channel),
        ul_channel=int(setup.ul_channel),
        scenario=scenario,
        is_reference=is_reference,
        iteration=int(iteration),
        status="running",
        started_at=now_utc(),
    )
    db.add(task)
    db.commit()
    db.refresh(task)

    handle = ChannelTaskHandle(db=db, test_run_id=run_id, task_record_id=int(task.id))
    handle.log_event(
        "system",
        "channel_task_start",
        payload={
            "band": band,
            "dl_channel": int(setup.dl_channel),
            "ul_channel": int(setup.ul_channel),
            "scenario": scenario,
            "iteration": iteration,
        },
    )
    return handle


def search_log_to_points(
    db: Session,
    task_record_id: int,
    *,
    since_seq: int = 0,
) -> list[dict[str, Any]]:
    """从 search_log 重建 sweep 点列表；since_seq>0 时仅返回新增点（长跑轮询省内存）。"""
    query = db.query(SearchLog).filter_by(task_record_id=task_record_id)
    if since_seq > 0:
        query = query.filter(SearchLog.seq > int(since_seq))
    rows = query.order_by(SearchLog.seq).all()
    out: list[dict[str, Any]] = []
    for r in rows:
        pt: dict[str, Any] = {
            "seq": r.seq,
            "power_dbm": r.power_dbm,
            "bler": r.bler,
            "stage": r.stage,
            "callstatic": r.callstatic,
            "callstat": r.callstat,
            "tx_power_dbm": r.tx_power_dbm,
            "rsrp_report": r.rsrp_report,
            "link_lost": r.link_lost,
            "link_abort_reason": r.link_abort_reason,
            "fine_debounced": r.fine_debounced,
            "measured_at": iso_utc(r.measured_at),
        }
        if r.samples_json:
            try:
                pt["samples"] = json.loads(r.samples_json)
            except Exception:
                pass
        if r.extra_json:
            try:
                pt.update(json.loads(r.extra_json))
            except Exception:
                pass
        out.append(pt)
    return out


def compute_desense_for_result(
    db: Session, test_run_id: str, task: TaskRecord, result: TestResult
) -> None:
    """L3：非 reference 相对 reference 计算 desense。"""
    if task.is_reference:
        return
    ref = (
        db.query(TestResult)
        .join(TaskRecord, TaskRecord.result_id == TestResult.id)
        .filter(
            TaskRecord.test_run_id == test_run_id,
            TaskRecord.is_reference.is_(True),
            TaskRecord.band == task.band,
            TaskRecord.dl_channel == task.dl_channel,
            TaskRecord.status == "pass",
        )
        .order_by(TaskRecord.id.desc())
        .first()
    )
    if ref is None:
        return
    result.reference_sensitivity_dbm = float(ref.sensitivity_dbm)
    result.desense_db = round(float(result.sensitivity_dbm) - float(ref.sensitivity_dbm), 2)
