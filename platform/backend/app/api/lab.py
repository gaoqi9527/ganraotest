"""实验室分步调试 API — 保持仪表连接，逐步下发 SCPI 并返回原始响应。"""

import asyncio
from dataclasses import asdict, replace
from io import StringIO
import csv
from typing import Any

from fastapi import APIRouter, HTTPException, Depends
from sqlalchemy.orm import Session
from fastapi.responses import Response
from pydantic import BaseModel, Field, model_validator

from app.instruments.manager import InstrumentManager
from app.instruments.setup import build_instrument_setup, resolve_instrument_id
from app.config import load_yaml_config
from app.test_engine.band_checklist import get_checklist_scan_range
from app.lab_sessions import get_session, list_sessions, save_session, update_session
from app.models import SessionLocal, TestRun, now_utc, get_db
from app.services.band_index import BAND_INDEX_WORKBOOK, build_matrix_tasks, load_lte_band_index
from app.services.lab_run_control import lab_run_control
from app.services.lab_resume import (
    finalize_lab_run,
    finalize_tasks_on_user_stop,
    get_run_status,
    list_events,
    list_incomplete_tasks,
    list_resumable_runs,
    reset_all_stale_running_tasks,
    reset_stale_running_tasks,
)
from app.services.task_persistence import (
    create_lab_test_run,
    deserialize_channel_config,
    load_run_channel_config,
    log_run_event,
    save_run_channel_config,
    search_log_to_points,
)
from app.test_engine.channel_runner import (
    ChannelRunConfig,
    SingleChannelRunner,
    request_to_channel_config,
)
from app.test_engine.registration_wait import wait_for_cell_registration
from app.phone.controller import PhoneController

router = APIRouter()
inst_manager = InstrumentManager()
INITIAL_HANDSHAKE_TIMEOUT_S = 300.0
CHANNEL_SWITCH_TIMEOUT_S = 180.0

# 一键读取仪表状态（实验室实测常用查询）
SNAPSHOT_QUERIES = [
    "CALLSTAT?",
    "CALLSTATIC?",
    "BAND?",
    "DLCHAN?",
    "ULCHAN?",
    "BANDWIDTH?",
    "OLVL?",
    "SIMMODELNUM?",
    "RSRP?",
    "TPUT_BLER?",
    "CALLREP?",
]

# 分步定义（仅仪表端，当前聚焦 MT8821C + LTE B3 中信道）
LAB_STEPS = [
    {
        "id": "connect",
        "title": "S0 连接仪表",
        "description": "每次点击：先断开再重连，恢复干净 Raw Socket 控制（Phone1 / 56001）",
        "scpi": False,
    },
    {
        "id": "preview",
        "title": "S1 预览配置",
        "description": "合并 lab_system + Checklist，不连接仪表",
        "scpi": False,
    },
    {
        "id": "preset",
        "title": "S2 复位 PRESET",
        "description": "PRESET",
        "profile_key": "preset",
    },
    {
        "id": "sim_model",
        "title": "S3 白卡 SIM",
        "description": "SIMMODELNUM（来自 lab_system.yaml）",
        "profile_key": "set_sim_model",
    },
    {
        "id": "ext_loss",
        "title": "S4 线损",
        "description": "EXTLOSSW ON + ULEXTLOSS + DLEXTLOSS",
        "profile_key": "set_ext_loss",
    },
    {
        "id": "band",
        "title": "S5 频段信道",
        "description": "BAND + DLCHAN + ULCHAN + BANDWIDTH",
        "profile_keys": ["set_band", "set_bandwidth"],
    },
    {
        "id": "power",
        "title": "S6 下行功率",
        "description": "OLVL",
        "profile_key": "set_cell_power",
    },
    {
        "id": "activate",
        "title": "S7 起小区",
        "description": "CALLPROC ON + CALLSO（位置注册，非 Start Call）",
        "profile_key": "activate_cell",
    },
    {
        "id": "callstat",
        "title": "S8 驻网状态",
        "description": "CALLSTAT?（前置检查，2/6=可继续 BLER）",
        "profile_key": "connection_state_query",
        "query_only": True,
    },
    {
        "id": "wait_registration",
        "title": "S9 等待驻网",
        "description": "每 2s 查询 CALLSTAT?，最多 30s（需手机开机+白卡）",
        "special": "wait_registration",
    },
    {
        "id": "start_call",
        "title": "S10 Start Call",
        "description": "CALLSA（进入 Connected，BLER 测量前置）",
        "profile_key": "start_call",
    },
    {
        "id": "bler_prepare",
        "title": "S11 BLER 准备",
        "description": "TESTPRM RX_SENS + TPUT_MEAS ON + TPUT_SAMPLE",
        "special": "bler_prepare",
    },
    {
        "id": "read_bler",
        "title": "S12 读 BLER",
        "description": "SWP + TPUT_BLER?（当前功率点）",
        "special": "read_bler",
    },
    {
        "id": "bler_sweep",
        "title": "S13 BLER 扫功率",
        "description": "起始功率+步进往下扫，跨 5% BLER 即停并记 RSRP（下限约 -120）",
        "special": "bler_sweep",
    },
    {
        "id": "band_scan",
        "title": "S14 频段全信道扫描",
        "description": "按起始/截至/步进遍历信道，每个信道执行 S13 灵敏度探底",
        "special": "band_scan",
    },
]


class LabInstrumentConfig(BaseModel):
    # 注网默认用较强电平（-55）；灵敏度扫功率另用 sweep_*，勿把注网功率设到太弱
    output_level_dbm: float = -55.0
    ext_loss: dict = Field(default_factory=lambda: {"ul_db": 25.0, "dl_db": 25.0})
    transport_host: str | None = None
    transport_port: int | None = None


class LabConnectRequest(BaseModel):
    """连接仪表时可覆盖 instruments.yaml 中的 host/port。"""

    transport_host: str | None = None
    transport_port: int | None = None


class LabStepRequest(BaseModel):
    band: str = "B3"
    instrument: LabInstrumentConfig = Field(default_factory=LabInstrumentConfig)
    timeout_s: float = 3.0
    wait_registration_s: float = 30.0
    poll_interval_s: float = 2.0
    measurements_per_step: int = 100
    debounce_repeat_count: int = 3  # 二分探底防抖次数，建议 2~3
    target_bler: float = 0.05
    # S13 只需起始功率与步进；下限固定仪表能力约 -120，跨越 5% 即停
    sweep_start_dbm: float = -85.0
    sweep_step_db: float = 2.0
    sweep_stop_dbm: float = -120.0  # 兼容旧前端；实际按 olvl_floor 使用
    channel_scan_start_ul: int | None = None
    channel_scan_end_ul: int | None = None
    channel_scan_step: int | None = None


class Phase3AcceptanceRequest(LabStepRequest):
    """Phase3 正式验收：单信道连续探底 N 次，统计波动。"""

    runs: int = 10
    max_spread_db: float = 2.0
    phone_serial: str = ""
    dl_channel: int | None = None
    ul_channel: int | None = None


class ChannelSensitivityRequest(LabStepRequest):
    """Phase3 核心：单信道端到端自动探底（手机+仪表+SearchEngine）。"""

    phone_serial: str = ""
    dl_channel: int | None = None
    ul_channel: int | None = None


class ScenarioChannelItem(BaseModel):
    """测试配置页选中的一个手机场景。"""

    name: str
    display_name: str = ""
    reference: bool = False
    phone_state: dict[str, Any] = Field(default_factory=dict)


class ScenarioChannelBatchRequest(ChannelSensitivityRequest):
    """同一信道下，按场景顺序执行单信道灵敏度探底。"""

    scenarios: list[ScenarioChannelItem] = Field(default_factory=list)
    iterations: int = 1
    stabilisation_delay_s: float = 3.0
    recovery_profile: str = "default"


class MatrixChannelBatchRequest(BaseModel):
    """多 Band × 多信道 × 多场景矩阵探底。"""

    bands: list[str] = Field(default_factory=list)
    channel_mode: str  # scan | top3
    phone_serial: str = ""
    instrument: LabInstrumentConfig = Field(default_factory=LabInstrumentConfig)
    scenarios: list[ScenarioChannelItem] = Field(default_factory=list)
    target_bler: float = 0.05
    sweep_start_dbm: float = -85.0
    sweep_step_db: float = 2.0
    sweep_stop_dbm: float = -120.0
    measurements_per_step: int = 100
    debounce_repeat_count: int = 3
    wait_registration_s: float = 60.0
    stabilisation_delay_s: float = 3.0
    recovery_profile: str = "default"
    iterations: int = 1

    @model_validator(mode="after")
    def _validate_matrix(self):
        mode = str(self.channel_mode or "").strip().lower()
        if mode not in {"scan", "top3"}:
            raise ValueError("channel_mode 必须为 scan 或 top3")
        self.channel_mode = mode
        if not self.bands:
            raise ValueError("请至少选择一个 LTE 频段")
        if not self.scenarios:
            raise ValueError("请至少选择一个测试场景")
        references = [scenario for scenario in self.scenarios if scenario.reference]
        if len(references) != 1 or references[0].name != "screen_off":
            raise ValueError("矩阵测试必须且只能包含 screen_off 作为基准态")
        return self


class LabRunStopRequest(BaseModel):
    output_level_dbm: float = -55.0


class LabResumeRequest(BaseModel):
    include_failed: bool = True
    include_partial: bool = True
    clear_points: bool = False


class LabProbeRequest(BaseModel):
    command: str
    write_only: bool = False
    timeout_s: float = 3.0


@router.get("/steps")
def list_lab_steps():
    return LAB_STEPS


@router.get("/band-index")
def get_lte_band_index():
    """从 Band/Channel Excel 读取可在测试配置页选择的 LTE Band。"""
    if not BAND_INDEX_WORKBOOK.exists():
        raise HTTPException(
            status_code=404,
            detail=f"未找到 LTE Band 索引表: {BAND_INDEX_WORKBOOK.name}",
        )
    try:
        bands = load_lte_band_index()
        return {
            "technology": "LTE",
            "source": BAND_INDEX_WORKBOOK.name,
            "bands": bands,
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"读取 LTE Band 索引表失败: {exc}") from exc


@router.get("/tasks/{task_id}/search-log")
def get_task_search_log(task_id: int, db: Session = Depends(get_db)):
    """查询单个 Task 已落库的探底点（边测边存，可轮询）。"""
    points = search_log_to_points(db, task_id)
    return {"task_record_id": task_id, "count": len(points), "points": points}


@router.get("/tasks/{task_id}/events")
def get_task_events(task_id: int, limit: int = 200, db: Session = Depends(get_db)):
    """查询 Task 级 event_log（recovery / system / instrument）。"""
    events = list_events(db, task_record_id=task_id, limit=limit)
    return {"task_record_id": task_id, "count": len(events), "events": events}


@router.get("/runs/{test_run_id}/events")
def get_run_events(test_run_id: str, limit: int = 200, db: Session = Depends(get_db)):
    """查询 TestRun 级 event_log。"""
    events = list_events(db, test_run_id=test_run_id, limit=limit)
    return {"test_run_id": test_run_id, "count": len(events), "events": events}


@router.get("/runs/resumable")
def list_resumable_lab_runs(limit: int = 20, db: Session = Depends(get_db)):
    """列出可续测的 TestRun（含 partial/fail/running）。"""
    return list_resumable_runs(db, limit=limit)


@router.get("/runs/{test_run_id}/status")
def get_lab_run_status(test_run_id: str, db: Session = Depends(get_db)):
    """查询 TestRun 任务账本与测点统计。"""
    try:
        return get_run_status(db, test_run_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/runs/{test_run_id}/control")
def get_lab_run_control(test_run_id: str):
    """查询批次协作式暂停/继续状态（用于前端按钮切换）。"""
    state = lab_run_control.get_control_state(test_run_id)
    return {"test_run_id": test_run_id, **state}


@router.post("/runs/{test_run_id}/pause")
async def pause_lab_run(test_run_id: str):
    """暂停测试：在当前控制动作完成后阻塞后续步骤，不取消批次任务。"""
    if not lab_run_control.request_pause(test_run_id):
        raise HTTPException(status_code=404, detail="当前没有可暂停的运行中批次")
    db = SessionLocal()
    try:
        log_run_event(
            db,
            test_run_id,
            "system",
            "lab_batch_pause_requested",
            payload={"action": "pause", "cooperative": True},
            force=True,
        )
    finally:
        db.close()
    return {"ok": True, "test_run_id": test_run_id, "action": "pause", "paused": True}


@router.post("/runs/{test_run_id}/continue")
async def continue_lab_run(test_run_id: str):
    """继续测试：从协作式暂停处恢复同一批次任务（不重启任务队列）。"""
    if not lab_run_control.request_resume(test_run_id):
        raise HTTPException(status_code=404, detail="当前批次未处于暂停状态")
    db = SessionLocal()
    try:
        log_run_event(
            db,
            test_run_id,
            "system",
            "lab_batch_continue_requested",
            payload={"action": "continue", "cooperative": True},
            force=True,
        )
    finally:
        db.close()
    return {"ok": True, "test_run_id": test_run_id, "action": "continue", "paused": False}


@router.post("/runs/{test_run_id}/stop")
async def stop_lab_run(test_run_id: str, req: LabRunStopRequest | None = None):
    """停止测试：中止平台指令，OLVL 恢复注网功率，手机退出场景并灭屏；不改变小区/驻网。"""
    body = req or LabRunStopRequest()
    if not lab_run_control.request_stop(test_run_id, output_level_dbm=body.output_level_dbm):
        raise HTTPException(status_code=404, detail="当前没有运行中的测试批次")
    db = SessionLocal()
    try:
        log_run_event(
            db,
            test_run_id,
            "system",
            "lab_batch_stop_requested",
            payload={
                "action": "stop",
                "output_level_dbm": body.output_level_dbm,
            },
            force=True,
        )
    finally:
        db.close()
    return {
        "ok": True,
        "test_run_id": test_run_id,
        "action": "stop",
        "output_level_dbm": body.output_level_dbm,
    }


@router.post("/runs/{test_run_id}/resume")
async def resume_lab_run(test_run_id: str, req: LabResumeRequest | None = None):
    """断点续测：跳过已完成 Task，重跑 partial/fail/pending。"""
    req = req or LabResumeRequest()
    db = SessionLocal()
    try:
        run = db.query(TestRun).filter_by(id=test_run_id).first()
        if not run:
            raise HTTPException(status_code=404, detail=f"TestRun {test_run_id} 不存在")
        if load_run_channel_config(db, test_run_id) is None:
            raise HTTPException(status_code=400, detail="该批次未保存 channel_config，无法续测")
        reset_stale_running_tasks(db, test_run_id)
        incomplete = list_incomplete_tasks(
            db,
            test_run_id,
            include_failed=req.include_failed,
            include_partial=req.include_partial,
        )
        if not incomplete:
            raise HTTPException(status_code=400, detail="没有可续测的任务")
        run.status = "running"
        run.completed_at = None
        run.resume_count = int(run.resume_count or 0) + 1
        run.last_resume_at = now_utc()
        db.commit()
        instrument_id = run.callbox_name
    finally:
        db.close()

    asyncio.create_task(
        _resume_lab_run_bg(
            test_run_id,
            instrument_id,
            include_failed=req.include_failed,
            include_partial=req.include_partial,
            clear_points=req.clear_points,
        )
    )
    return {
        "ok": True,
        "status": "running",
        "test_run_id": test_run_id,
        "instrument_id": instrument_id,
        "incomplete_count": len(incomplete),
        "poll_url": f"/api/lab/runs/{test_run_id}/status",
    }


@router.get("/sessions")
def list_lab_measurement_sessions(limit: int = 50):
    """Lab 联调保存的 S12/S13 会话列表（灵敏度判读页用）。"""
    return list_sessions(limit=limit)


@router.get("/sessions/{session_id}")
def get_lab_measurement_session(session_id: str):
    data = get_session(session_id)
    if not data:
        raise HTTPException(status_code=404, detail=f"未找到会话 {session_id}")
    return data


@router.get("/sessions/{session_id}/critical-csv")
def export_lab_critical_csv(session_id: str):
    """导出临界探底明细（CSV）。"""
    data = get_session(session_id)
    if not data:
        raise HTTPException(status_code=404, detail=f"未找到会话 {session_id}")
    points = data.get("sweep_data") or []
    target = float(data.get("target_bler") or 0.05)
    critical_rows = []
    for idx, p in enumerate(points):
        stage = p.get("stage")
        bler = float(p.get("bler", 1.0))
        in_critical = bool(stage) or abs(bler - target) <= 0.02
        if not in_critical:
            continue
        critical_rows.append(
            {
                "idx": idx,
                "power_dbm": p.get("power_dbm"),
                "bler": bler,
                "bler_pct": round(bler * 100, 4),
                "target_bler_pct": round(target * 100, 4),
                "pass_or_fail": "FAIL" if bler >= target else "PASS",
                "stage": stage or "",
                "samples": ",".join([f"{float(x):.6f}" for x in (p.get("samples") or [])]),
                "all_fail": p.get("all_fail"),
                "has_pass": p.get("has_pass"),
                "retry_count": p.get("retry_count"),
                "bler_raw": p.get("bler_raw"),
                "bler_abnormal": p.get("bler_abnormal"),
                "rsrp_report": p.get("rsrp_report"),
                "rsrp_raw": p.get("rsrp_raw"),
                "callstat": p.get("callstat"),
                "registered": p.get("registered"),
            }
        )
    output = StringIO()
    writer = csv.DictWriter(
        output,
        fieldnames=[
            "idx",
            "power_dbm",
            "bler",
            "bler_pct",
            "target_bler_pct",
            "pass_or_fail",
            "stage",
            "samples",
            "all_fail",
            "has_pass",
            "retry_count",
            "bler_raw",
            "bler_abnormal",
            "rsrp_report",
            "rsrp_raw",
            "callstat",
            "registered",
        ],
    )
    writer.writeheader()
    for row in critical_rows:
        writer.writerow(row)
    csv_text = output.getvalue()
    filename = f"lab_critical_{session_id[:8]}.csv"
    return Response(
        content=csv_text.encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{name}/preview")
def preview_lab_setup(
    name: str,
    band: str = "B3",
    output_level_dbm: float = -55.0,
    ext_loss_ul_db: float = 25.0,
    ext_loss_dl_db: float = 25.0,
):
    inst_cfg = LabInstrumentConfig(
        output_level_dbm=output_level_dbm,
        ext_loss={"ul_db": ext_loss_ul_db, "dl_db": ext_loss_dl_db},
    )
    try:
        setup = build_instrument_setup(
            name,
            band,
            {
                "output_level_dbm": inst_cfg.output_level_dbm,
                "ext_loss": inst_cfg.ext_loss,
            },
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "instrument_id": resolve_instrument_id(name),
        "band": band,
        "setup": asdict(setup),
        "hint": "B3 中信道：DLCHAN 1575 (1842.5MHz) / ULCHAN 19575 (1747.5MHz)",
    }


@router.get("/{name}/status")
def lab_connection_status(name: str):
    cfg = inst_manager._resolve_config(name)
    if not cfg:
        raise HTTPException(status_code=404, detail=f"未找到仪表 {name}")
    inst = inst_manager.get_instance(name)
    transport = inst_manager.get_active_transport(name)
    return {
        "name": resolve_instrument_id(name),
        "connected": inst_manager.is_online(name),
        "host": transport.get("host"),
        "port": transport.get("port"),
        "has_session": inst is not None,
    }


def _transport_override_from_request(
    transport_host: str | None,
    transport_port: int | None,
) -> dict[str, str | int | None] | None:
    host = (transport_host or "").strip() or None
    if host is None and transport_port is None:
        return None
    return {"host": host, "port": transport_port}


@router.post("/{name}/connect")
async def lab_connect(name: str, req: LabConnectRequest | None = None):
    """S0：强制先断开再重连，避免残留会话导致「已连接但无 SCPI」。"""
    body = req or LabConnectRequest()
    override = _transport_override_from_request(body.transport_host, body.transport_port)
    try:
        await inst_manager.disconnect(name)
        await asyncio.sleep(0.5)
        inst = await inst_manager.connect(name, transport_override=override)
        transport = inst_manager.get_active_transport(name)
        host = transport.get("host")
        port = transport.get("port")
        idn = getattr(inst, "_idn", None)
        return {
            "name": resolve_instrument_id(name),
            "connected": True,
            "host": host,
            "port": port,
            "idn": idn,
            "reconnected": True,
            "message": f"已断开并重连 {host}:{port}"
            + (f"（{idn}）" if idn else "")
            + "，后续步骤将保持会话",
        }
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/{name}/disconnect")
async def lab_disconnect(name: str):
    await inst_manager.disconnect(name)
    return {"name": resolve_instrument_id(name), "connected": False}


@router.post("/{name}/channel-sensitivity")
async def run_channel_sensitivity(name: str, req: ChannelSensitivityRequest):
    """Phase3 单信道 E2E：手机基线 → 仪表配置 → 驻网 → 起呼 → SearchEngine → {sensitivity, bler}。"""
    inst = await _get_lab_inst(name)
    runner = SingleChannelRunner()
    cfg = request_to_channel_config(name, req)
    result = await runner.run(inst, cfg)

    sensitivity_rsrp = result.sensitivity_rsrp_report
    session = save_session(
        {
            "kind": "channel_e2e",
            "title": f"单信道 E2E {cfg.band} DL{result.dl_channel}",
            "instrument_id": resolve_instrument_id(name),
            "band": cfg.band,
            "phone_serial": cfg.phone_serial or None,
            "output_level_dbm": cfg.output_level_dbm,
            "measurements_per_step": cfg.measurements_per_step,
            "target_bler": cfg.target_bler,
            "sweep_start_dbm": cfg.sweep_start_dbm,
            "sweep_step_db": cfg.sweep_step_db,
            "sweep_stop_dbm": cfg.sweep_stop_dbm,
            "dl_channel": result.dl_channel,
            "ul_channel": result.ul_channel,
            "sensitivity_dbm": result.sensitivity,
            "sensitivity_rsrp_report": sensitivity_rsrp,
            "achieved_bler": result.bler,
            "sweep_data": result.sweep_data,
            "measurement_time_s": result.measurement_time_s,
            "steps": result.steps,
            "phone_registered": result.phone_registered,
            "instrument_registered": result.instrument_registered,
            "ok": result.ok,
            "error": result.error,
            "test_run_id": result.test_run_id,
            "task_record_id": result.task_record_id,
            "result_id": result.result_id,
            "summary": (
                f"E2E {'成功' if result.ok else '失败'}: "
                f"{{sensitivity: {result.sensitivity}, bler: {result.bler}}}"
                if result.ok
                else f"E2E 失败: {result.error}"
            ),
        }
    )
    if not result.ok:
        raise HTTPException(status_code=502, detail=result.error or "单信道探底失败")
    return {
        **result.as_dict(),
        "session_id": session["id"],
        "test_run_id": result.test_run_id,
        "task_record_id": result.task_record_id,
        "summary": session["summary"],
    }


@router.post("/{name}/scenario-channel-batch")
async def start_scenario_channel_batch(name: str, req: ScenarioChannelBatchRequest):
    """在同一 DL/UL 信道下，按测试配置所选场景顺序执行探底并边测边落库。"""
    if not req.phone_serial.strip():
        raise HTTPException(status_code=400, detail="请选择被测手机")
    if req.dl_channel is None or req.ul_channel is None:
        raise HTTPException(status_code=400, detail="单信道测试必须填写 DL Channel 与 UL Channel")
    if not req.scenarios:
        raise HTTPException(status_code=400, detail="请至少选择一个测试场景")

    references = [scenario for scenario in req.scenarios if scenario.reference]
    if len(references) != 1 or references[0].name != "screen_off":
        raise HTTPException(
            status_code=400,
            detail="单信道场景批次必须且只能包含 screen_off 作为基准态",
        )

    cfg = request_to_channel_config(name, req)
    cfg.recovery_profile = req.recovery_profile
    cfg.stabilisation_delay_s = max(0.0, float(req.stabilisation_delay_s))
    cfg.scenario_phone_states = {
        scenario.name: dict(scenario.phone_state)
        for scenario in req.scenarios
    }
    cfg.run_notes = (
        f"scenario-channel batch {cfg.band} DL{req.dl_channel} "
        f"scenarios={','.join(scenario.name for scenario in req.scenarios)}"
    )

    db = SessionLocal()
    try:
        test_run_id = create_lab_test_run(
            db,
            instrument_id=resolve_instrument_id(name),
            phone_serial=cfg.phone_serial,
            notes=cfg.run_notes,
        )
        cfg.test_run_id = test_run_id
        cfg.finalize_run = False
        save_run_channel_config(db, test_run_id, cfg)
        log_run_event(
            db,
            test_run_id,
            "system",
            "scenario_channel_batch_started",
            payload={
                "band": cfg.band,
                "dl_channel": req.dl_channel,
                "ul_channel": req.ul_channel,
                "iterations": 1,
                "scenarios": [scenario.model_dump() for scenario in req.scenarios],
            },
        )
    finally:
        db.close()

    task = asyncio.create_task(_run_scenario_channel_batch_bg(name, req, test_run_id))
    lab_run_control.register(
        test_run_id,
        task,
        instrument_name=name,
        phone_serial=req.phone_serial.strip(),
        output_level_dbm=float(req.instrument.output_level_dbm),
    )
    return {
        "ok": True,
        "status": "running",
        "test_run_id": test_run_id,
        "poll_url": f"/api/lab/runs/{test_run_id}/status",
        "export_url": f"/api/export/run/{test_run_id}/sensitivity.xlsx",
    }


@router.post("/{name}/matrix-channel-batch")
async def start_matrix_channel_batch(name: str, req: MatrixChannelBatchRequest):
    """按 Excel 生成 Band × Channel × Scenario 矩阵并后台执行探底。"""
    if not req.phone_serial.strip():
        raise HTTPException(status_code=400, detail="请选择被测手机")

    try:
        matrix_tasks = build_matrix_tasks(
            [str(band).upper() for band in req.bands],
            req.channel_mode,  # type: ignore[arg-type]
            [scenario.model_dump() for scenario in req.scenarios],
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"生成矩阵任务失败: {exc}") from exc

    if not matrix_tasks:
        raise HTTPException(status_code=400, detail="矩阵任务为空，请检查频段与信道模式")

    notes = (
        f"matrix-channel batch mode={req.channel_mode} "
        f"bands={','.join(str(b).upper() for b in req.bands)} "
        f"tasks={len(matrix_tasks)} "
        f"scenarios={','.join(s.name for s in req.scenarios)}"
    )
    db = SessionLocal()
    try:
        test_run_id = create_lab_test_run(
            db,
            instrument_id=resolve_instrument_id(name),
            phone_serial=req.phone_serial.strip(),
            notes=notes,
        )
        # 用首个任务落一份可续测的基础配置。
        first = matrix_tasks[0]
        seed_cfg = ChannelRunConfig(
            instrument_id=name,
            band=str(first["band"]),
            phone_serial=req.phone_serial.strip(),
            output_level_dbm=float(req.instrument.output_level_dbm),
            ext_loss_ul_db=float((req.instrument.ext_loss or {}).get("ul_db", 25.0)),
            ext_loss_dl_db=float((req.instrument.ext_loss or {}).get("dl_db", 25.0)),
            dl_channel=int(first["dl_channel"]),
            ul_channel=int(first["ul_channel"]),
            bandwidth_mhz=float(first["bandwidth_mhz"]),
            target_bler=float(req.target_bler),
            sweep_start_dbm=float(req.sweep_start_dbm),
            sweep_stop_dbm=float(req.sweep_stop_dbm or -120.0),
            sweep_step_db=float(req.sweep_step_db),
            measurements_per_step=int(req.measurements_per_step),
            debounce_repeat_count=int(req.debounce_repeat_count),
            wait_registration_s=float(req.wait_registration_s),
            recovery_profile=req.recovery_profile,
            stabilisation_delay_s=max(0.0, float(req.stabilisation_delay_s)),
            scenario_phone_states={
                scenario.name: dict(scenario.phone_state) for scenario in req.scenarios
            },
            test_run_id=test_run_id,
            finalize_run=False,
            run_notes=notes,
        )
        save_run_channel_config(db, test_run_id, seed_cfg)
        log_run_event(
            db,
            test_run_id,
            "system",
            "matrix_channel_batch_started",
            payload={
                "channel_mode": req.channel_mode,
                "bands": [str(b).upper() for b in req.bands],
                "task_count": len(matrix_tasks),
                "scenarios": [scenario.model_dump() for scenario in req.scenarios],
                "preview": matrix_tasks[:8],
            },
        )
    finally:
        db.close()

    task = asyncio.create_task(_run_matrix_channel_batch_bg(name, req, test_run_id, matrix_tasks))
    lab_run_control.register(
        test_run_id,
        task,
        instrument_name=name,
        phone_serial=req.phone_serial.strip(),
        output_level_dbm=float(req.instrument.output_level_dbm),
    )
    return {
        "ok": True,
        "status": "running",
        "test_run_id": test_run_id,
        "task_count": len(matrix_tasks),
        "channel_mode": req.channel_mode,
        "bands": [str(b).upper() for b in req.bands],
        "poll_url": f"/api/lab/runs/{test_run_id}/status",
        "export_url": f"/api/export/run/{test_run_id}/sensitivity.xlsx",
    }


@router.post("/{name}/phase3-acceptance")
async def run_phase3_acceptance(name: str, req: Phase3AcceptanceRequest):
    """Phase3 稳定性：连续 N 次单信道 E2E，后台执行，立即返回 session_id。"""
    runs = max(1, int(req.runs))
    session = save_session(
        {
            "kind": "phase3_acceptance",
            "status": "running",
            "title": f"Phase3 稳定性 {req.band} ×{runs}",
            "instrument_id": resolve_instrument_id(name),
            "band": req.band,
            "phone_serial": req.phone_serial or None,
            "target_bler": req.target_bler,
            "measurements_per_step": req.measurements_per_step,
            "debounce_repeat_count": req.debounce_repeat_count,
            "sweep_start_dbm": req.sweep_start_dbm,
            "sweep_step_db": req.sweep_step_db,
            "runs": runs,
            "max_spread_db": req.max_spread_db,
            "run_results": [],
            "stats": {"runs": runs, "success_count": 0, "max_spread_db": float(req.max_spread_db)},
            "passed": None,
            "summary": f"Phase3 运行中 0/{runs}",
        }
    )
    asyncio.create_task(_run_phase3_acceptance_bg(name, req, session["id"]))
    return {
        "ok": True,
        "status": "running",
        "session_id": session["id"],
        "runs": runs,
        "summary": session["summary"],
        "poll_url": f"/api/lab/sessions/{session['id']}",
    }


@router.post("/{name}/steps/{step_id}")
async def run_lab_step(name: str, step_id: str, req: LabStepRequest):
    meta = next((s for s in LAB_STEPS if s["id"] == step_id), None)
    if not meta:
        raise HTTPException(status_code=404, detail=f"未知步骤 {step_id}")

    if step_id == "preview":
        return preview_lab_setup(name, req.band, req.instrument.output_level_dbm)

    if step_id == "connect":
        return await lab_connect(name, LabConnectRequest(
            transport_host=req.instrument.transport_host,
            transport_port=req.instrument.transport_port,
        ))

    if step_id == "wait_registration":
        return await _wait_registration(name, req)

    if step_id == "bler_prepare":
        return await _run_bler_prepare(name, req)

    if step_id == "read_bler":
        return await _run_read_bler(name, req)

    if step_id == "bler_sweep":
        return await _run_bler_sweep(name, req)

    if step_id == "band_scan":
        return await _run_band_scan(name, req)

    try:
        inst = await inst_manager.get_or_connect(name)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"连接失败: {exc}") from exc

    setup = build_instrument_setup(
        name,
        req.band,
        {
            "output_level_dbm": req.instrument.output_level_dbm,
            "ext_loss": req.instrument.ext_loss,
        },
    )

    commands = _render_step_commands(inst, meta, setup)
    if not commands:
        raise HTTPException(status_code=400, detail=f"步骤 {step_id} 无可用 SCPI 命令")

    results = await _execute_commands(inst, commands, req.timeout_s, meta.get("query_only", False))
    ok = all(r["ok"] for r in results)

    parsed_callstat = None
    if step_id == "callstat" and results and results[-1].get("response"):
        if hasattr(inst, "_parse_callstat"):
            parsed_callstat = inst._parse_callstat(results[-1]["response"])
            results[-1]["parsed_code"] = parsed_callstat
            results[-1]["registered"] = (
                inst._is_registered_callstat(parsed_callstat)
                if hasattr(inst, "_is_registered_callstat")
                else None
            )

    return {
        "step_id": step_id,
        "title": meta["title"],
        "band": req.band,
        "setup": asdict(setup),
        "ok": ok,
        "results": results,
        "parsed_callstat": parsed_callstat,
    }


@router.post("/{name}/probe")
async def lab_probe(name: str, req: LabProbeRequest):
    try:
        inst = await inst_manager.get_or_connect(name)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"连接失败: {exc}") from exc

    if hasattr(inst, "_profile") and isinstance(inst._profile, dict):
        inst._profile["per_query_timeout_s"] = req.timeout_s

    cmd = req.command.strip()
    is_query = cmd.endswith("?") and not req.write_only
    results = await _execute_commands(
        inst,
        [cmd],
        req.timeout_s,
        query_only=is_query,
    )
    return {"command": cmd, "ok": results[0]["ok"], "result": results[0]}


async def _wait_registration(name: str, req: LabStepRequest) -> dict:
    try:
        inst = await inst_manager.get_or_connect(name)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"连接失败: {exc}") from exc

    import asyncio
    import time

    deadline = time.monotonic() + max(req.wait_registration_s, 5.0)
    interval = max(req.poll_interval_s, 0.5)
    results: list[dict] = []
    registered = False
    last_code = None

    while time.monotonic() < deadline:
        batch = await _execute_commands(
            inst, ["CALLSTAT?"], req.timeout_s, query_only=True
        )
        for item in batch:
            if hasattr(inst, "_parse_callstat"):
                code = inst._parse_callstat(item.get("response"))
                item["parsed_code"] = code
                last_code = code
                if hasattr(inst, "_is_registered_callstat"):
                    item["registered"] = inst._is_registered_callstat(code)
                    if item["registered"]:
                        registered = True
        results.extend(batch)
        if registered:
            break
        await asyncio.sleep(interval)

    return {
        "step_id": "wait_registration",
        "title": "S9 等待驻网",
        "ok": registered,
        "registered": registered,
        "parsed_callstat": last_code,
        "results": results,
        "hint": (
            "CALLSTAT=1 表示小区已起但 UE 未注册；注网后执行 S10→S11→S12 读 TPUT_BLER?"
        ),
    }


async def _get_lab_inst(name: str):
    try:
        return await inst_manager.get_or_connect(name)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"连接失败: {exc}") from exc


async def _run_bler_prepare(name: str, req: LabStepRequest) -> dict:
    inst = await _get_lab_inst(name)
    if not hasattr(inst, "prepare_bler_measurement"):
        raise HTTPException(status_code=400, detail="当前仪表不支持 BLER 准备")
    try:
        await inst.prepare_bler_measurement(req.measurements_per_step)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    cmds = inst._render_profile_commands(
        inst._profile.get("bler_prepare") or [],
        measurements_per_step=req.measurements_per_step,
    )
    return {
        "step_id": "bler_prepare",
        "title": "S11 BLER 准备",
        "ok": True,
        "results": [{"command": c, "response": "(write ok)", "ok": True} for c in cmds],
        "measurements_per_step": req.measurements_per_step,
    }


async def _run_read_bler(name: str, req: LabStepRequest) -> dict:
    inst = await _get_lab_inst(name)
    if not hasattr(inst, "read_bler"):
        raise HTTPException(status_code=400, detail="当前仪表不支持 BLER 读取")
    results: list[dict] = []
    try:
        bler, raw = await inst.read_bler(req.measurements_per_step)
        query = (inst._profile.get("bler_query") or ["TPUT_BLER?"])[0]
        results.append(
            {
                "command": query,
                "response": (raw or "").strip(),
                "ok": True,
                "parsed_bler": bler,
            }
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    session = save_session(
        {
            "kind": "bler_once",
            "title": "S12 单点 BLER",
            "instrument_id": resolve_instrument_id(name),
            "band": req.band,
            "output_level_dbm": req.instrument.output_level_dbm,
            "measurements_per_step": req.measurements_per_step,
            "target_bler": req.target_bler,
            "parsed_bler": bler,
            "raw_response": (raw or "").strip(),
            "results": results,
            "summary": f"BLER={bler:.4f}（目标 {req.target_bler:.0%}）",
        }
    )
    return {
        "step_id": "read_bler",
        "title": "S12 读 BLER",
        "ok": True,
        "results": results,
        "parsed_bler": bler,
        "target_bler": req.target_bler,
        "session_id": session["id"],
        "summary": f"BLER={bler:.4f}（目标 {req.target_bler:.0%}）",
    }


async def _run_bler_sweep(name: str, req: LabStepRequest) -> dict:
    inst = await _get_lab_inst(name)
    if not hasattr(inst, "measure_sensitivity"):
        raise HTTPException(status_code=400, detail="当前仪表不支持灵敏度扫频")
    try:
        result = await inst.measure_sensitivity(
            target_bler=req.target_bler,
            start_power=req.sweep_start_dbm,
            stop_power=req.sweep_stop_dbm if req.sweep_stop_dbm is not None else -120.0,
            step=req.sweep_step_db,
            measurements_per_step=req.measurements_per_step,
            debounce_repeat_count=req.debounce_repeat_count,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    sensitivity_rsrp = getattr(result, "sensitivity_rsrp_report", None)
    if sensitivity_rsrp is None and result.sweep_data:
        sensitivity_rsrp = result.sweep_data[-1].get("sensitivity_rsrp_report")

    session = save_session(
        {
            "kind": "bler_sweep",
            "title": "S13 BLER 扫功率 / 灵敏度",
            "instrument_id": resolve_instrument_id(name),
            "band": req.band,
            "output_level_dbm": req.instrument.output_level_dbm,
            "measurements_per_step": req.measurements_per_step,
            "target_bler": result.target_bler,
            "sweep_start_dbm": req.sweep_start_dbm,
            "sweep_step_db": req.sweep_step_db,
            "sweep_stop_dbm": -120.0,
            "sensitivity_dbm": result.sensitivity_dbm,
            "sensitivity_rsrp_report": sensitivity_rsrp,
            "achieved_bler": result.achieved_bler,
            "sweep_data": result.sweep_data,
            "measurement_time_s": result.measurement_time_s,
            "summary": (
                f"5% BLER 灵敏度 ≈ {result.sensitivity_dbm:.1f} dBm"
                + (
                    f"，RSRP 报告值≈ {sensitivity_rsrp:.1f}"
                    if sensitivity_rsrp is not None
                    else ""
                )
                + f"（共 {len(result.sweep_data)} 点，跨越目标即停）"
            ),
        }
    )
    return {
        "step_id": "bler_sweep",
        "title": "S13 BLER 扫功率",
        "ok": True,
        "sensitivity_dbm": result.sensitivity_dbm,
        "sensitivity_rsrp_report": sensitivity_rsrp,
        "target_bler": result.target_bler,
        "achieved_bler": result.achieved_bler,
        "sweep_data": result.sweep_data,
        "measurement_time_s": result.measurement_time_s,
        "session_id": session["id"],
        "analysis": session.get("analysis"),
        "summary": session["summary"],
    }


async def _resume_lab_run_bg(
    test_run_id: str,
    instrument_id: str,
    *,
    include_failed: bool,
    include_partial: bool,
    clear_points: bool,
) -> None:
    """后台续测未完成 Task。"""
    db = SessionLocal()
    try:
        run = db.query(TestRun).filter_by(id=test_run_id).first()
        config_dict = load_run_channel_config(db, test_run_id)
        phone_serial = (run.phone_serial if run else "") or ""
        tasks = (
            list_incomplete_tasks(
                db,
                test_run_id,
                include_failed=include_failed,
                include_partial=include_partial,
            )
            if config_dict
            else []
        )
        task_ids = [int(t.id) for t in tasks]
        log_run_event(
            db,
            test_run_id,
            "system",
            "lab_run_resume_start",
            payload={
                "instrument_id": instrument_id,
                "phone_serial": phone_serial,
                "task_ids": task_ids,
                "clear_points": clear_points,
            },
        )
    finally:
        db.close()

    if not config_dict or not tasks:
        return

    inst = await inst_manager.get_or_connect(instrument_id)
    runner = SingleChannelRunner()
    results: list[dict] = []

    for task in tasks:
        cfg = deserialize_channel_config(
            config_dict,
            instrument_id=instrument_id,
            phone_serial=phone_serial or config_dict.get("phone_serial") or "",
            test_run_id=test_run_id,
            iteration=int(task.iteration),
            resume_task_id=int(task.id),
            finalize_run=False,
            clear_points_on_resume=clear_points,
            band=task.band,
            dl_channel=int(task.dl_channel),
            ul_channel=int(task.ul_channel),
            scenario=task.scenario,
            is_reference=bool(task.is_reference),
            technology=task.technology,
            channel_label=task.channel_label,
            phone_state=(config_dict.get("scenario_phone_states") or {}).get(
                task.scenario,
                {"screen": "off"},
            ),
        )
        try:
            result = await runner.run(inst, cfg)
            results.append(
                {
                    "task_record_id": int(task.id),
                    "ok": result.ok,
                    "error": result.error,
                }
            )
        except Exception as exc:
            db = SessionLocal()
            try:
                log_run_event(
                    db,
                    test_run_id,
                    "system",
                    f"续测 Task {task.id} 异常: {exc}",
                    level="error",
                    task_record_id=int(task.id),
                    payload={"failure_type": "resume_task_error"},
                )
            finally:
                db.close()
            results.append(
                {
                    "task_record_id": int(task.id),
                    "ok": False,
                    "error": str(exc),
                }
            )
        await asyncio.sleep(2.0)

    db = SessionLocal()
    try:
        finalize_lab_run(db, test_run_id)
        ok_count = sum(1 for r in results if r.get("ok"))
        log_run_event(
            db,
            test_run_id,
            "system",
            "lab_run_resume_done",
            payload={
                "task_count": len(results),
                "success_count": ok_count,
                "results": results,
            },
        )
    finally:
        db.close()


async def _apply_user_stop_cleanup(
    instrument_name: str,
    phone_serial: str,
    output_level_dbm: float,
) -> dict[str, Any]:
    """用户停止：仅恢复 OLVL，手机退出场景并灭屏；不改 Band/Channel/驻网。"""
    report: dict[str, Any] = {
        "output_level_dbm": output_level_dbm,
        "actions": [],
    }
    try:
        inst = await inst_manager.get_or_connect(instrument_name)
        if hasattr(inst, "set_cell_power"):
            await inst.set_cell_power(float(output_level_dbm))
            report["actions"].append("instrument_set_cell_power")
    except Exception as exc:
        report["instrument_error"] = str(exc)
    if phone_serial:
        try:
            phone = PhoneController(phone_serial)
            await phone.stop_all_scenarios()
            report["actions"].append("phone_stop_scenarios")
            await phone.screen_off()
            report["actions"].append("phone_screen_off")
        except Exception as exc:
            report["phone_error"] = str(exc)
    return report


async def _finalize_lab_batch_run(
    test_run_id: str,
    phone_serial: str,
    results: list[dict[str, Any]],
    *,
    done_event: str,
) -> None:
    session = lab_run_control.get_session(test_run_id)
    stopped = lab_run_control.consume_stop_mode(test_run_id)
    lab_run_control.unregister(test_run_id)
    instrument_name = session.instrument_name if session else ""
    output_level_dbm = session.output_level_dbm if session else -55.0

    db = SessionLocal()
    try:
        if stopped:
            saved = finalize_tasks_on_user_stop(db, test_run_id)
            cleanup = await _apply_user_stop_cleanup(
                instrument_name,
                phone_serial,
                output_level_dbm,
            )
            task_count = sum(1 for item in results if item.get("task_record_id") is not None)
            if task_count:
                finalize_lab_run(db, test_run_id)
            run = db.query(TestRun).filter_by(id=test_run_id).first()
            if run:
                run.status = "cancelled"
                run.completed_at = now_utc()
            log_run_event(
                db,
                test_run_id,
                "system",
                "lab_batch_stopped",
                level="warning",
                payload={"cleanup": cleanup, "results": results, "saved_tasks": saved},
                force=True,
            )
            db.commit()
            return

        try:
            if phone_serial:
                await PhoneController(phone_serial).stop_all_scenarios()
        except Exception as exc:
            results.append({"ok": False, "cleanup_error": str(exc)})

        task_count = sum(1 for item in results if item.get("task_record_id") is not None)
        if task_count == 0:
            run = db.query(TestRun).filter_by(id=test_run_id).first()
            if run:
                run.status = "failed"
                run.completed_at = now_utc()
                db.commit()
        else:
            finalize_lab_run(db, test_run_id)
        success_count = sum(1 for item in results if item.get("ok"))
        log_run_event(
            db,
            test_run_id,
            "system",
            done_event,
            level="info" if success_count == len(results) else "warning",
            payload={
                "task_count": len(results),
                "success_count": success_count,
                "results": results,
            },
        )
    finally:
        db.close()


async def _wait_for_initial_cell_connection(
    inst,
    runner: SingleChannelRunner,
    cfg: ChannelRunConfig,
    *,
    timeout_s: float,
    test_run_id: str | None = None,
) -> tuple[bool, dict[str, Any]]:
    """场景开始前完成驻网与 Start Call，不应用任何手机场景。"""
    setup = runner._build_setup(cfg)
    if hasattr(inst, "apply_full_setup"):
        await inst.apply_full_setup(setup, reset=True)
    elif hasattr(inst, "set_cell_power"):
        await inst.set_cell_power(float(cfg.output_level_dbm))

    phone = PhoneController(cfg.phone_serial) if cfg.phone_serial else None

    def registration_log(message: str, payload: dict[str, Any] | None, level: str = "info") -> None:
        if not test_run_id:
            return
        if not lab_run_control.should_persist_logs(test_run_id):
            return
        db = SessionLocal()
        try:
            log_run_event(
                db,
                test_run_id,
                "instrument",
                message,
                level=level,
                payload=payload,
            )
        finally:
            db.close()

    deadline = asyncio.get_running_loop().time() + timeout_s
    last_state: dict[str, Any] = {
        "phone_registered": False,
        "instrument_registered": False,
        "callstatic": None,
        "band": cfg.band,
        "dl_channel": cfg.dl_channel,
        "ul_channel": cfg.ul_channel,
    }
    while asyncio.get_running_loop().time() < deadline:
        remaining = max(1.0, deadline - asyncio.get_running_loop().time())
        reg_timeout = min(float(cfg.wait_registration_s), remaining)
        instrument_registered, reg_state = await wait_for_cell_registration(
            inst,
            phone,
            timeout_s=reg_timeout,
            require_phone=True,
            band=cfg.band,
            dl_channel=cfg.dl_channel,
            ul_channel=cfg.ul_channel,
            log=registration_log if test_run_id else None,
            test_run_id=test_run_id,
        )
        callstatic = reg_state.get("callstatic")
        phone_registered = reg_state.get("phone_registered", False)
        last_state = {
            **reg_state,
            "phone_registered": phone_registered,
            "instrument_registered": instrument_registered,
            "callstatic": callstatic,
        }
        if phone_registered and instrument_registered:
            preflight_steps: list[dict[str, Any]] = []
            try:
                await runner._start_measurement_call(inst, cfg, preflight_steps, phone)
                callstatic, _ = await inst.query_callstatic()
                last_state.update(
                    {
                        "callstatic": callstatic,
                        "start_call": True,
                        "preflight_steps": preflight_steps,
                    }
                )
                if test_run_id:
                    registration_log(
                        f"Start Call 完成 CALLSTATIC={callstatic}",
                        last_state,
                    )
                return callstatic == 6, last_state
            except Exception as exc:
                last_state.update(
                    {
                        "start_call": False,
                        "error": str(exc),
                        "preflight_steps": preflight_steps,
                    }
                )
                if test_run_id:
                    registration_log(
                        f"Start Call 未完成: {exc}",
                        last_state,
                        level="warning",
                    )
                await asyncio.sleep(2.0)
                continue
        await asyncio.sleep(2.0)
    return False, last_state


async def _run_scenario_channel_batch_bg(
    name: str,
    req: ScenarioChannelBatchRequest,
    test_run_id: str,
) -> None:
    """后台依次执行 screen_off 基准态与所选手机场景，全部归入同一 TestRun。"""
    runner = SingleChannelRunner()
    base_cfg = request_to_channel_config(name, req)
    base_cfg.test_run_id = test_run_id
    base_cfg.finalize_run = False
    base_cfg.recovery_profile = req.recovery_profile
    base_cfg.stabilisation_delay_s = max(0.0, float(req.stabilisation_delay_s))
    base_cfg.scenario_phone_states = {
        scenario.name: dict(scenario.phone_state)
        for scenario in req.scenarios
    }
    base_cfg.run_notes = f"scenario-channel batch {base_cfg.band} DL{req.dl_channel}"
    results: list[dict[str, Any]] = []

    try:
        # S0：每个新的场景批次先释放旧 Raw Socket，再建立干净会话。
        await inst_manager.disconnect(name)
        await asyncio.sleep(0.5)
        inst = await inst_manager.connect(name)
        db = SessionLocal()
        try:
            log_run_event(
                db,
                test_run_id,
                "instrument",
                "s0_raw_socket_reconnected",
                payload={"instrument_id": resolve_instrument_id(name)},
            )
        finally:
            db.close()

        connected, connection_state = await _wait_for_initial_cell_connection(
            inst,
            runner,
            base_cfg,
            timeout_s=INITIAL_HANDSHAKE_TIMEOUT_S,
            test_run_id=test_run_id,
        )
        if not connected:
            db = SessionLocal()
            try:
                log_run_event(
                    db,
                    test_run_id,
                    "system",
                    "initial_cell_connection_timeout",
                    level="warning",
                    payload=connection_state,
                )
            finally:
                db.close()
        if not connected:
            raise RuntimeError(
                "手机与仪表在 300 秒驻网 + Start Call 握手后仍未连接；未开始任何场景测试"
            )
        db = SessionLocal()
        try:
            log_run_event(
                db,
                test_run_id,
                "system",
                "initial_cell_connection_ready",
                payload=connection_state,
            )
        finally:
            db.close()

        for scenario in req.scenarios:
            await lab_run_control.checkpoint(test_run_id)
            cfg = replace(
                base_cfg,
                scenario=scenario.name,
                is_reference=bool(scenario.reference),
                iteration=0,
                phone_state=dict(scenario.phone_state),
                # 首个场景前已完成全配置、驻网与 Start Call，所有场景均复用业务连接。
                reuse_registered_cell=True,
                reuse_connected_call=True,
            )
            result = await runner.run(inst, cfg)
            results.append(
                {
                    "scenario": scenario.name,
                    "iteration": 0,
                    "task_record_id": result.task_record_id,
                    "ok": result.ok,
                    "sensitivity": result.sensitivity,
                    "bler": result.bler,
                    "error": result.error,
                }
            )
            await asyncio.sleep(0.5)
    except asyncio.CancelledError:
        results.append({"ok": False, "error": "用户中止测试"})
        raise
    except Exception as exc:
        results.append({"ok": False, "error": str(exc)})
    finally:
        await _finalize_lab_batch_run(
            test_run_id,
            base_cfg.phone_serial,
            results,
            done_event="scenario_channel_batch_done",
        )


async def _soft_reconfigure_cell(inst, setup) -> None:
    """信道/频段切换：恢复 OLVL，重配 Band/Channel/带宽，尽量不做 PRESET。"""
    if hasattr(inst, "set_cell_power") and setup.output_level_dbm is not None:
        await inst.set_cell_power(float(setup.output_level_dbm))
    if hasattr(inst, "set_band"):
        await inst.set_band(setup.band, int(setup.dl_channel), int(setup.ul_channel))
    if hasattr(inst, "set_bandwidth") and setup.bandwidth_mhz:
        await inst.set_bandwidth(float(setup.bandwidth_mhz))
    if hasattr(inst, "set_cell_power") and setup.output_level_dbm is not None:
        await inst.set_cell_power(float(setup.output_level_dbm))


async def _ensure_matrix_channel_connected(
    inst,
    runner: SingleChannelRunner,
    cfg: ChannelRunConfig,
    *,
    first_channel: bool,
    timeout_s: float,
    test_run_id: str | None = None,
) -> tuple[bool, dict[str, Any]]:
    """矩阵换信道：先恢复 OLVL 并软重配，再按 CALLSTATIC 决定是否 Start Call / 重驻网。"""
    if first_channel:
        return await _wait_for_initial_cell_connection(
            inst, runner, cfg, timeout_s=timeout_s, test_run_id=test_run_id
        )

    def registration_log(message: str, payload: dict[str, Any] | None, level: str = "info") -> None:
        if not test_run_id:
            return
        if not lab_run_control.should_persist_logs(test_run_id):
            return
        db = SessionLocal()
        try:
            log_run_event(
                db,
                test_run_id,
                "instrument",
                message,
                level=level,
                payload=payload,
            )
        finally:
            db.close()

    setup = runner._build_setup(cfg)
    phone = PhoneController(cfg.phone_serial) if cfg.phone_serial else None
    await _soft_reconfigure_cell(inst, setup)
    await asyncio.sleep(1.0)

    static = None
    if hasattr(inst, "query_callstatic"):
        static, _ = await inst.query_callstatic()
    state: dict[str, Any] = {
        "band": cfg.band,
        "dl_channel": cfg.dl_channel,
        "ul_channel": cfg.ul_channel,
        "callstatic": static,
        "action": "soft_reconfig",
    }

    if static == 6:
        state["action"] = "keep_connected"
        return True, state

    if static == 2:
        steps: list[dict[str, Any]] = []
        try:
            await runner._start_measurement_call(inst, cfg, steps, phone)
            if hasattr(inst, "query_callstatic"):
                static, _ = await inst.query_callstatic()
            state.update(
                {
                    "action": "start_call_only",
                    "callstatic": static,
                    "steps": steps,
                }
            )
            if test_run_id:
                registration_log(f"换信道 Start Call 完成 CALLSTATIC={static}", state)
            return static == 6, state
        except Exception as exc:
            state.update({"action": "start_call_only", "error": str(exc), "steps": steps})

    # Idle/其它态：在当前 Band/Channel 上重新起小区并等待驻网 + Start Call（不做 PRESET）
    if hasattr(inst, "start_cell"):
        await inst.start_cell()
        await asyncio.sleep(2.0)
    elif hasattr(inst, "apply_full_setup"):
        await inst.apply_full_setup(setup, reset=False)

    deadline = asyncio.get_running_loop().time() + timeout_s
    last_state = dict(state)
    while asyncio.get_running_loop().time() < deadline:
        remaining = max(1.0, deadline - asyncio.get_running_loop().time())
        reg_timeout = min(float(cfg.wait_registration_s), remaining)
        instrument_registered, reg_state = await wait_for_cell_registration(
            inst,
            phone,
            timeout_s=reg_timeout,
            require_phone=True,
            band=cfg.band,
            dl_channel=cfg.dl_channel,
            ul_channel=cfg.ul_channel,
            log=registration_log if test_run_id else None,
            test_run_id=test_run_id,
        )
        callstatic = reg_state.get("callstatic")
        if callstatic == 6:
            last_state.update(
                {
                    "action": "reregister_already_connected",
                    "callstatic": 6,
                    "instrument_registered": True,
                    **reg_state,
                }
            )
            return True, last_state
        phone_registered = reg_state.get("phone_registered", False)
        last_state = {
            **state,
            **reg_state,
            "action": "reregister_and_start_call",
            "phone_registered": phone_registered,
            "instrument_registered": instrument_registered,
            "callstatic": callstatic,
        }
        if phone_registered and instrument_registered:
            steps = []
            try:
                await runner._start_measurement_call(inst, cfg, steps, phone)
                if hasattr(inst, "query_callstatic"):
                    callstatic, _ = await inst.query_callstatic()
                last_state.update(
                    {
                        "callstatic": callstatic,
                        "start_call": True,
                        "steps": steps,
                    }
                )
                if test_run_id:
                    registration_log(
                        f"换信道驻网后 Start Call 完成 CALLSTATIC={callstatic}",
                        last_state,
                    )
                return callstatic == 6, last_state
            except Exception as exc:
                last_state.update({"start_call": False, "error": str(exc), "steps": steps})
                if test_run_id:
                    registration_log(f"换信道 Start Call 失败: {exc}", last_state, level="warning")
                await asyncio.sleep(2.0)
                continue
        await asyncio.sleep(2.0)
    return False, last_state


async def _run_matrix_channel_batch_bg(
    name: str,
    req: MatrixChannelBatchRequest,
    test_run_id: str,
    matrix_tasks: list[dict[str, Any]],
) -> None:
    """后台按 Band → Channel → Scenario 顺序执行矩阵探底。"""
    runner = SingleChannelRunner()
    results: list[dict[str, Any]] = []
    phone_serial = req.phone_serial.strip()

    try:
        await inst_manager.disconnect(name)
        await asyncio.sleep(0.5)
        inst = await inst_manager.connect(name)
        db = SessionLocal()
        try:
            log_run_event(
                db,
                test_run_id,
                "instrument",
                "s0_raw_socket_reconnected",
                payload={"instrument_id": resolve_instrument_id(name)},
            )
        finally:
            db.close()

        current_key: tuple[str, int, int] | None = None
        force_reconnect = True
        for task in matrix_tasks:
            await lab_run_control.checkpoint(test_run_id)
            channel_key = (
                str(task["band"]),
                int(task["dl_channel"]),
                int(task["ul_channel"]),
            )
            cfg = ChannelRunConfig(
                instrument_id=name,
                band=str(task["band"]),
                phone_serial=phone_serial,
                output_level_dbm=float(req.instrument.output_level_dbm),
                ext_loss_ul_db=float((req.instrument.ext_loss or {}).get("ul_db", 25.0)),
                ext_loss_dl_db=float((req.instrument.ext_loss or {}).get("dl_db", 25.0)),
                dl_channel=int(task["dl_channel"]),
                ul_channel=int(task["ul_channel"]),
                bandwidth_mhz=float(task["bandwidth_mhz"]),
                target_bler=float(req.target_bler),
                sweep_start_dbm=float(req.sweep_start_dbm),
                sweep_stop_dbm=float(req.sweep_stop_dbm or -120.0),
                sweep_step_db=float(req.sweep_step_db),
                measurements_per_step=int(req.measurements_per_step),
                debounce_repeat_count=int(req.debounce_repeat_count),
                wait_registration_s=float(req.wait_registration_s),
                recovery_profile=req.recovery_profile,
                stabilisation_delay_s=max(0.0, float(req.stabilisation_delay_s)),
                scenario=str(task["scenario"]),
                is_reference=bool(task.get("is_reference")),
                phone_state=dict(task.get("phone_state") or {}),
                channel_label=task.get("channel_label"),
                iteration=0,
                test_run_id=test_run_id,
                finalize_run=False,
                reuse_registered_cell=True,
                reuse_connected_call=True,
                run_notes=(
                    f"matrix {task['band']} DL{task['dl_channel']} "
                    f"UL{task['ul_channel']} {task['scenario']}"
                ),
            )

            if force_reconnect or current_key != channel_key:
                connected, connection_state = await _ensure_matrix_channel_connected(
                    inst,
                    runner,
                    cfg,
                    first_channel=current_key is None and force_reconnect,
                    timeout_s=(
                        INITIAL_HANDSHAKE_TIMEOUT_S
                        if current_key is None
                        else CHANNEL_SWITCH_TIMEOUT_S
                    ),
                    test_run_id=test_run_id,
                )
                db = SessionLocal()
                try:
                    log_run_event(
                        db,
                        test_run_id,
                        "system",
                        "matrix_channel_ready" if connected else "matrix_channel_connect_failed",
                        level="info" if connected else "error",
                        payload=connection_state,
                    )
                finally:
                    db.close()
                if not connected:
                    raise RuntimeError(
                        "换信道后未能建立业务连接："
                        f"{task['band']} DL{task['dl_channel']} UL{task['ul_channel']} "
                        f"state={connection_state}"
                    )
                current_key = channel_key
                force_reconnect = False

            result = await runner.run(inst, cfg)
            results.append(
                {
                    "band": task["band"],
                    "dl_channel": task["dl_channel"],
                    "ul_channel": task["ul_channel"],
                    "scenario": task["scenario"],
                    "task_record_id": result.task_record_id,
                    "ok": result.ok,
                    "sensitivity": result.sensitivity,
                    "bler": result.bler,
                    "error": result.error,
                }
            )
            if not result.ok:
                # 单任务失败后强制下一任务重握手，避免 CALLSTATIC=2 连锁失败。
                force_reconnect = True
                db = SessionLocal()
                try:
                    log_run_event(
                        db,
                        test_run_id,
                        "system",
                        "matrix_task_failed",
                        level="warning",
                        payload=results[-1],
                    )
                finally:
                    db.close()
            await asyncio.sleep(0.5)
    except asyncio.CancelledError:
        results.append({"ok": False, "error": "用户中止测试"})
        raise
    except Exception as exc:
        results.append({"ok": False, "error": str(exc)})
    finally:
        await _finalize_lab_batch_run(
            test_run_id,
            phone_serial,
            results,
            done_event="matrix_channel_batch_done",
        )


async def _run_phase3_acceptance_bg(
    name: str, req: Phase3AcceptanceRequest, session_id: str
) -> None:
    """后台连续 N 次单信道 E2E，增量落盘。"""
    import statistics
    import time

    inst = await inst_manager.get_or_connect(name)
    runner = SingleChannelRunner()
    cfg = request_to_channel_config(name, req)
    runs = max(1, int(req.runs))
    run_rows: list[dict] = []
    t_batch = time.monotonic()

    db = SessionLocal()
    try:
        test_run_id = create_lab_test_run(
            db,
            instrument_id=resolve_instrument_id(name),
            phone_serial=cfg.phone_serial or "",
            notes=f"Phase3 acceptance {session_id}",
        )
        save_run_channel_config(db, test_run_id, cfg)
    finally:
        db.close()
    cfg.test_run_id = test_run_id
    cfg.run_notes = f"phase3_acceptance {session_id}"
    update_session(session_id, {"test_run_id": test_run_id})

    for idx in range(1, runs + 1):
        t0 = time.monotonic()
        cfg.iteration = idx
        result = await runner.run(inst, cfg)
        row: dict = {
            "run": idx,
            "ok": result.ok,
            "test_run_id": result.test_run_id,
            "task_record_id": result.task_record_id,
        }
        if result.ok:
            child = save_session(
                {
                    "kind": "bler_sweep",
                    "title": f"Phase3 第 {idx}/{runs} 轮",
                    "instrument_id": resolve_instrument_id(name),
                    "band": cfg.band,
                    "phone_serial": cfg.phone_serial or None,
                    "output_level_dbm": cfg.output_level_dbm,
                    "measurements_per_step": cfg.measurements_per_step,
                    "target_bler": cfg.target_bler,
                    "sweep_start_dbm": cfg.sweep_start_dbm,
                    "sweep_step_db": cfg.sweep_step_db,
                    "sweep_stop_dbm": cfg.sweep_stop_dbm,
                    "dl_channel": result.dl_channel,
                    "ul_channel": result.ul_channel,
                    "sensitivity_dbm": result.sensitivity,
                    "sensitivity_rsrp_report": result.sensitivity_rsrp_report,
                    "achieved_bler": result.bler,
                    "sweep_data": result.sweep_data,
                    "measurement_time_s": result.measurement_time_s,
                    "steps": result.steps,
                    "summary": (
                        f"Phase3 #{idx}: {{sensitivity: {result.sensitivity}, bler: {result.bler}}}"
                    ),
                }
            )
            row.update(
                {
                    "sensitivity": result.sensitivity,
                    "bler": result.bler,
                    "measurement_time_s": round(time.monotonic() - t0, 1),
                    "child_session_id": child["id"],
                    "point_count": len(result.sweep_data),
                }
            )
        else:
            row["error"] = result.error
            row["steps"] = result.steps
        run_rows.append(row)

        ok_count = sum(1 for r in run_rows if r.get("ok"))
        update_session(
            session_id,
            {
                "run_results": list(run_rows),
                "stats": {
                    "runs": runs,
                    "success_count": ok_count,
                    "max_spread_db": float(req.max_spread_db),
                },
                "summary": f"Phase3 运行中 {idx}/{runs}（成功 {ok_count}）",
            },
        )
        await asyncio.sleep(2.0)

    ok_rows = [r for r in run_rows if r.get("ok")]
    stats: dict = {
        "runs": runs,
        "success_count": len(ok_rows),
        "max_spread_db": float(req.max_spread_db),
    }
    if ok_rows:
        values = [float(r["sensitivity"]) for r in ok_rows]
        spread = max(values) - min(values)
        stats.update(
            {
                "min_dbm": round(min(values), 2),
                "max_dbm": round(max(values), 2),
                "spread_db": round(spread, 2),
                "stdev_db": round(statistics.pstdev(values), 3) if len(values) > 1 else 0.0,
                "avg_time_s": round(
                    sum(float(r.get("measurement_time_s") or 0) for r in ok_rows) / len(ok_rows),
                    1,
                ),
            }
        )
        passed = len(ok_rows) == runs and spread <= float(req.max_spread_db)
    else:
        passed = False
        stats["spread_db"] = None

    batch_elapsed = round(time.monotonic() - t_batch, 1)
    summary = (
        f"Phase3 {'PASS' if passed else 'FAIL'}: "
        f"{len(ok_rows)}/{runs} 成功"
        + (
            f"，spread={stats['spread_db']} dB（门限 {req.max_spread_db} dB）"
            if stats.get("spread_db") is not None
            else ""
        )
        + f"，总耗时 {batch_elapsed}s"
    )
    update_session(
        session_id,
        {
            "status": "done",
            "run_results": run_rows,
            "stats": stats,
            "passed": passed,
            "batch_time_s": batch_elapsed,
            "summary": summary,
            "test_run_id": test_run_id,
        },
    )
    db = SessionLocal()
    try:
        finalize_lab_run(db, test_run_id)
    finally:
        db.close()


def _resolve_channel_scan_plan(req: LabStepRequest, base_dl: int, base_ul: int) -> tuple[int, int, int, str]:
    base_start, base_end, default_step, channel_kind = get_checklist_scan_range(
        req.band,
        base_dl,
        base_ul,
        step_fallback=50,
    )
    start = int(req.channel_scan_start_ul if req.channel_scan_start_ul is not None else base_start)
    end = int(req.channel_scan_end_ul if req.channel_scan_end_ul is not None else base_end)
    step = int(req.channel_scan_step if req.channel_scan_step is not None else default_step)
    if step <= 0:
        raise HTTPException(status_code=400, detail="channel_scan_step 必须 > 0")
    if end < start:
        raise HTTPException(status_code=400, detail="channel_scan_end_ul 必须 >= channel_scan_start_ul")
    return start, end, step, channel_kind


async def _run_band_scan(name: str, req: LabStepRequest) -> dict:
    inst = await _get_lab_inst(name)
    if not hasattr(inst, "apply_full_setup") or not hasattr(inst, "measure_sensitivity"):
        raise HTTPException(status_code=400, detail="当前仪表不支持频段全信道扫描")

    setup = build_instrument_setup(
        name,
        req.band,
        {
            "output_level_dbm": req.instrument.output_level_dbm,
            "ext_loss": req.instrument.ext_loss,
        },
    )
    scan_start, scan_end, scan_step, channel_kind = _resolve_channel_scan_plan(
        req,
        int(setup.dl_channel),
        int(setup.ul_channel),
    )
    ul_offset = int(setup.ul_channel) - int(setup.dl_channel)
    channel_results: list[dict] = []

    for scan_chan in range(scan_start, scan_end + 1, scan_step):
        if channel_kind == "ul":
            ul_chan = scan_chan
            dl_chan = ul_chan - ul_offset
        else:
            dl_chan = scan_chan
            ul_chan = dl_chan + ul_offset
        channel_setup = build_instrument_setup(
            name,
            req.band,
            {
                "output_level_dbm": req.instrument.output_level_dbm,
                "ext_loss": req.instrument.ext_loss,
                "dl_channel": dl_chan,
                "ul_channel": ul_chan,
            },
        )
        callstat_code: int | None = None
        try:
            # 每个信道：完整起小区 → 等驻网 → Start Call → BLER 准备 → 扫功率
            await inst.apply_full_setup(channel_setup)
            registered = True
            if hasattr(inst, "wait_for_connection"):
                registered = await inst.wait_for_connection(timeout=req.wait_registration_s)
            if hasattr(inst, "query_callstat"):
                callstat_code, _ = await inst.query_callstat()
            if not registered:
                channel_results.append(
                    {
                        "dl_channel": dl_chan,
                        "ul_channel": ul_chan,
                        "ok": False,
                        "registered": False,
                        "callstat": callstat_code,
                        "error": (
                            f"驻网超时（{req.wait_registration_s:.0f}s），"
                            f"CALLSTAT={callstat_code if callstat_code is not None else '?'}"
                        ),
                    }
                )
                continue
            if hasattr(inst, "start_call"):
                await inst.start_call()
            if hasattr(inst, "prepare_bler_measurement"):
                await inst.prepare_bler_measurement(req.measurements_per_step)
            result = await inst.measure_sensitivity(
                target_bler=req.target_bler,
                start_power=req.sweep_start_dbm,
                stop_power=req.sweep_stop_dbm if req.sweep_stop_dbm is not None else -120.0,
                step=req.sweep_step_db,
                measurements_per_step=req.measurements_per_step,
                debounce_repeat_count=req.debounce_repeat_count,
            )
            channel_results.append(
                {
                    "dl_channel": dl_chan,
                    "ul_channel": ul_chan,
                    "ok": True,
                    "registered": True,
                    "callstat": callstat_code,
                    "sensitivity_dbm": result.sensitivity_dbm,
                    "sensitivity_rsrp_report": getattr(result, "sensitivity_rsrp_report", None),
                    "achieved_bler": result.achieved_bler,
                    "points": len(result.sweep_data or []),
                    "measurement_time_s": result.measurement_time_s,
                    "sweep_data": result.sweep_data,
                }
            )
        except Exception as exc:
            channel_results.append(
                {
                    "dl_channel": dl_chan,
                    "ul_channel": ul_chan,
                    "ok": False,
                    "registered": False,
                    "callstat": callstat_code,
                    "error": str(exc),
                }
            )

    success_count = sum(1 for r in channel_results if r.get("ok"))
    session = save_session(
        {
            "kind": "band_channel_scan",
            "title": "S14 频段全信道扫描",
            "instrument_id": resolve_instrument_id(name),
            "band": req.band,
            "output_level_dbm": req.instrument.output_level_dbm,
            "target_bler": req.target_bler,
            "measurements_per_step": req.measurements_per_step,
            "debounce_repeat_count": req.debounce_repeat_count,
            "sweep_start_dbm": req.sweep_start_dbm,
            "sweep_step_db": req.sweep_step_db,
            "channel_scan_kind": channel_kind,
            "channel_scan_start_ul": scan_start if channel_kind == "ul" else scan_start + ul_offset,
            "channel_scan_end_ul": scan_end if channel_kind == "ul" else scan_end + ul_offset,
            "channel_scan_step": scan_step,
            "channel_results": channel_results,
            "summary": (
                f"{req.band} 全信道扫描完成：成功 {success_count}/{len(channel_results)}，"
                f"TX(UL) {scan_start if channel_kind == 'ul' else scan_start + ul_offset}"
                f"->{scan_end if channel_kind == 'ul' else scan_end + ul_offset} step {scan_step}"
            ),
        }
    )
    return {
        "step_id": "band_scan",
        "title": "S14 频段全信道扫描",
        "ok": success_count > 0,
        "band": req.band,
        "channel_scan_kind": channel_kind,
        "channel_scan_start_ul": scan_start if channel_kind == "ul" else scan_start + ul_offset,
        "channel_scan_end_ul": scan_end if channel_kind == "ul" else scan_end + ul_offset,
        "channel_scan_step": scan_step,
        "channel_results": channel_results,
        "session_id": session["id"],
        "summary": session["summary"],
    }


def _render_step_commands(inst, meta: dict, setup) -> list[str]:
    if not hasattr(inst, "_render_commands"):
        return []

    kwargs = {
        "band_num": _band_num(setup.band),
        "ul_channel": setup.ul_channel,
        "dl_channel": setup.dl_channel,
        "bandwidth_label": f"{int(setup.bandwidth_mhz)}MHZ",
        "power_dbm": float(setup.output_level_dbm or -55.0),
        "sim_model": setup.sim_model or "",
        "ext_loss_ul_db": setup.ext_loss_ul_db or 0,
        "ext_loss_dl_db": setup.ext_loss_dl_db or 0,
    }

    commands: list[str] = []
    keys = meta.get("profile_keys")
    if keys:
        for key in keys:
            if key == "set_bandwidth" and not setup.bandwidth_mhz:
                continue
            commands.extend(inst._render_commands(key, **kwargs))
        return commands

    key = meta.get("profile_key")
    if not key:
        return []

    if key == "set_sim_model" and not setup.sim_model:
        return []
    if key == "set_ext_loss" and (
        setup.ext_loss_ul_db is None or setup.ext_loss_dl_db is None
    ):
        return []

    return inst._render_commands(key, **kwargs)


def _band_num(band: str) -> int:
    import re

    m = re.match(r"^[BN](\d+)$", band.upper().strip())
    if not m:
        raise ValueError(f"无法解析频段: {band}")
    return int(m.group(1))


async def _execute_commands(
    inst, commands: list[str], timeout_s: float, query_only: bool = False
) -> list[dict]:
    import asyncio

    if hasattr(inst, "_profile") and isinstance(inst._profile, dict):
        inst._profile["per_query_timeout_s"] = timeout_s

    results: list[dict] = []
    for cmd in commands:
        is_query = cmd.strip().endswith("?") or query_only
        try:
            if is_query:
                resp = await asyncio.wait_for(inst.scpi_query(cmd), timeout=timeout_s)
                results.append(
                    {
                        "command": cmd,
                        "response": (resp or "").strip(),
                        "ok": True,
                    }
                )
            else:
                await inst.scpi_write(cmd)
                results.append(
                    {"command": cmd, "response": "(write ok)", "ok": True}
                )
        except Exception as exc:
            results.append(
                {"command": cmd, "response": str(exc), "ok": False}
            )
    return results


def _registration_codes() -> set[int]:
    snap = load_yaml_config("lab_registration_snapshot.yaml")
    rule = snap.get("registration_rule") or {}
    codes = rule.get("callstat_registered_codes") or [2, 6]
    return {int(c) for c in codes}


async def _read_phone_snapshot(phone_serial: str | None) -> dict:
    if not phone_serial:
        return {"available": False}
    import re

    from app.phone.controller import PhoneController

    phone = PhoneController(serial=phone_serial)
    try:
        registered = await phone.is_network_registered()
        operator = (await phone._adb("shell", "getprop", "gsm.operator.alpha")).strip()
        earfcn = ""
        reg = await phone._adb("shell", "dumpsys", "telephony.registry")
        for line in reg.splitlines():
            if "mEarfcn=" in line and "CellIdentityLte" in line:
                m = re.search(r"mEarfcn=(\d+)", line)
                if m:
                    earfcn = m.group(1)
                    break
            if "mChannelNumber=" in line and "IN_SERVICE" in line:
                m = re.search(r"mChannelNumber=(\d+)", line)
                if m and m.group(1) != "2147483647":
                    earfcn = m.group(1)
        return {
            "available": True,
            "registered": registered,
            "operator": operator.strip('"'),
            "earfcn": earfcn or None,
        }
    except Exception as exc:
        return {"available": True, "error": str(exc), "registered": False}


@router.get("/{name}/snapshot")
async def read_instrument_snapshot(name: str, phone_serial: str | None = None):
    """一键读取仪表 SCPI 状态，并与实验室注网成功快照对照。"""
    try:
        inst = await inst_manager.get_or_connect(name)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"连接失败: {exc}") from exc

    reg_codes = _registration_codes()
    queries = await _execute_commands(inst, SNAPSHOT_QUERIES, 5.0, query_only=True)

    callstat_code = None
    callstat_registered = False
    for row in queries:
        if row["command"] == "CALLSTAT?" and row["ok"]:
            if hasattr(inst, "_parse_callstat"):
                callstat_code = inst._parse_callstat(row["response"])
                callstat_registered = (
                    inst._is_registered_callstat(callstat_code)
                    if hasattr(inst, "_is_registered_callstat")
                    else callstat_code in reg_codes
                )
            row["parsed_code"] = callstat_code
            row["registered"] = callstat_registered

    reference = load_yaml_config("lab_registration_snapshot.yaml")
    ref_queries = reference.get("instrument_queries") or {}

    for row in queries:
        ref = ref_queries.get(row["command"])
        row["reference"] = ref
        if ref is not None and row["ok"]:
            row["matches_reference"] = (
                str(row["response"]).strip().upper() == str(ref).strip().upper()
            )

    phone = await _read_phone_snapshot(phone_serial)
    snap_phone = reference.get("phone_side") or {}

    return {
        "instrument_id": resolve_instrument_id(name),
        "connected": True,
        "callstat_code": callstat_code,
        "instrument_registered": callstat_registered,
        "registration_codes": sorted(reg_codes),
        "queries": queries,
        "phone": phone,
        "reference": {
            "instrument_queries": ref_queries,
            "phone_side": snap_phone,
            "note": (reference.get("registration_rule") or {}).get("note"),
        },
        "summary": _snapshot_summary(callstat_code, callstat_registered, phone),
    }


def _snapshot_summary(code: int | None, inst_ok: bool, phone: dict) -> str:
    parts = []
    if code is not None:
        parts.append(f"CALLSTAT={code}")
    parts.append("仪表判定: 已驻网" if inst_ok else "仪表判定: 未驻网")
    if phone.get("available"):
        if phone.get("registered"):
            parts.append(f"手机: 已驻网 ({phone.get('operator') or '?'})")
        elif phone.get("error"):
            parts.append(f"手机: 查询失败")
        else:
            parts.append("手机: 未驻网")
    return "；".join(parts)
