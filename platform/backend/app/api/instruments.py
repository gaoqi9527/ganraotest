"""Instrument status and discovery endpoints."""

from dataclasses import asdict

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.instruments.manager import InstrumentManager
from app.instruments.setup import build_instrument_setup

router = APIRouter()
inst_manager = InstrumentManager()


@router.get("/")
def list_instruments():
    """List all configured instruments and their status."""
    configs = inst_manager.list_configs()
    return [
        {
            "id": c["id"],
            "name": c["name"],
            "type": c["instrument_type"],
            "transport": c.get("transport", {}),
            "online": inst_manager.is_online(c["id"]),
        }
        for c in configs
    ]


@router.get("/{name}")
def get_instrument(name: str):
    """Check a specific instrument's status."""
    online = inst_manager.is_online(name)
    return {"name": name, "online": online}


@router.post("/{name}/connect")
async def connect_instrument(name: str):
    await inst_manager.connect(name)
    return {"name": name, "status": "connected"}


@router.post("/{name}/disconnect")
async def disconnect_instrument(name: str):
    await inst_manager.disconnect(name)
    return {"name": name, "status": "disconnected"}


class ProbeRequest(BaseModel):
    command: str
    timeout_s: float = 2.0
    write_only: bool = False


class ApplySetupRequest(BaseModel):
    band: str = "B3"
    instrument: dict = Field(default_factory=dict)
    wait_registration_s: float = 8.0


@router.get("/{name}/setup-preview")
def setup_preview(name: str, band: str = "B3"):
    """预览合并后的仪表配置（不连接仪表）。"""
    try:
        setup = build_instrument_setup(name, band, {})
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "instrument_id": name,
        "band": band,
        "setup": asdict(setup),
        "hint": "固定项(sim/mcc/mnc/auth)来自 lab_system.yaml；Band/EARFCN/Loss/功率来自测试计划 instrument 段",
    }


@router.post("/{name}/apply-setup")
async def apply_setup(name: str, req: ApplySetupRequest):
    """连接仪表并下发完整配置，用于验证 lab_system 是否生效。"""
    try:
        setup = build_instrument_setup(name, req.band, req.instrument)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    inst = await inst_manager.connect(name)
    try:
        if not hasattr(inst, "apply_full_setup"):
            raise HTTPException(
                status_code=400,
                detail=f"仪表 {name} 不支持 apply_full_setup",
            )
        await inst.apply_full_setup(setup)
        registered = await inst.wait_for_connection(timeout=req.wait_registration_s)
        return {
            "name": name,
            "band": req.band,
            "applied": asdict(setup),
            "registration": "ok" if registered else "pending_or_unknown",
            "hint": "请到 MT8821C 面板核对 SIM Model / Loss 等与 applied 一致",
        }
    finally:
        await inst_manager.disconnect(name)


@router.post("/{name}/probe")
async def probe_instrument(name: str, req: ProbeRequest):
    """发送 SCPI 查询或写入命令（写入命令设 write_only=true 或命令不以 ? 结尾）。"""
    inst = await inst_manager.connect(name)
    try:
        if hasattr(inst, "_profile") and isinstance(inst._profile, dict):
            inst._profile["per_query_timeout_s"] = req.timeout_s
        is_query = req.command.strip().endswith("?") and not req.write_only
        if is_query:
            resp = await inst.scpi_query(req.command)
            return {"name": name, "command": req.command, "response": (resp or "").strip()}
        await inst.scpi_write(req.command)
        return {"name": name, "command": req.command, "response": "(write ok)"}
    finally:
        await inst_manager.disconnect(name)
