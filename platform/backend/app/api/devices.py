"""Phone device management and APK scenario-debug endpoints."""

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.phone.manager import PhoneManager
from app.phone.controller import APK_TEST_MODULE_IDS, PhoneController, PhoneState
from app.runtime_paths import emc_apk_path

router = APIRouter()
phone_manager = PhoneManager()
EMC_TEST_APK_PATH = emc_apk_path()


class ScenarioDebugRequest(BaseModel):
    """Run one APK TestModule selected from the test-configuration page."""

    phone_serial: str
    module_id: str
    screen: Literal["on", "off"] = "off"


class ScenarioStopRequest(BaseModel):
    phone_serial: str


class DeviceActionRequest(BaseModel):
    phone_serial: str


@router.get("/")
async def list_devices():
    """List ADB-connected devices."""
    devices = await phone_manager.list_devices()
    return devices


@router.post("/emc-apk/install")
async def install_emc_test_apk(request: DeviceActionRequest):
    """Install the repository's EMC_Test.apk to the selected ADB device."""
    phone = PhoneController(request.phone_serial)
    try:
        output = await phone.install_apk(EMC_TEST_APK_PATH)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=f"APK 安装失败: {exc}") from exc
    return {
        "status": "installed",
        "phone_serial": request.phone_serial,
        "apk_name": EMC_TEST_APK_PATH.name,
        "output": output.strip(),
    }


@router.post("/emc-apk/verify")
async def verify_emc_test_apk(request: DeviceActionRequest):
    """Grant the Glyph secure-setting permission required by the installed APK."""
    phone = PhoneController(request.phone_serial)
    try:
        output = await phone.grant_glyph_permission()
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=f"APK 校验失败: {exc}") from exc
    return {
        "status": "verified",
        "phone_serial": request.phone_serial,
        "permission": "android.permission.WRITE_SECURE_SETTINGS",
        "output": output.strip(),
    }


@router.post("/disable-temperature-warning")
async def disable_temperature_warning(request: DeviceActionRequest):
    """关闭手机系统高温告警弹窗：settings put global show_temperature_warning 0。"""
    phone = PhoneController(request.phone_serial)
    try:
        output = await phone.disable_temperature_warning()
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=f"关闭高温告警失败: {exc}") from exc
    return {
        "status": "ok",
        "phone_serial": request.phone_serial,
        "command": "settings put global show_temperature_warning 0",
        "output": (output or "").strip(),
    }


@router.post("/sync-time")
async def sync_phone_time(request: DeviceActionRequest):
    """将手机时间与时区同步为当前 PC 本地时间。"""
    phone = PhoneController(request.phone_serial)
    try:
        result = await phone.sync_time_from_pc()
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {
        "status": "ok",
        "phone_serial": request.phone_serial,
        **result,
    }


@router.post("/scenario-debug")
async def debug_apk_scenario(request: ScenarioDebugRequest):
    """Stop the prior scenario and run one exact APK TestModule through ADB."""
    if request.module_id not in APK_TEST_MODULE_IDS:
        raise HTTPException(
            status_code=422,
            detail=f"不支持的 APK 场景: {request.module_id}",
        )

    phone = PhoneController(request.phone_serial)
    try:
        await phone.apply_state(
            PhoneState(screen=request.screen, emc_module=request.module_id)
        )
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=f"场景调试启动失败: {exc}") from exc

    return {
        "status": "started",
        "phone_serial": request.phone_serial,
        "module_id": request.module_id,
        "screen": request.screen,
    }


@router.post("/scenario-debug/stop")
async def stop_debug_apk_scenario(request: ScenarioStopRequest):
    """Stop every active APK scenario on the selected phone."""
    phone = PhoneController(request.phone_serial)
    try:
        await phone.stop_all_scenarios()
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=f"场景停止失败: {exc}") from exc
    return {"status": "stopped", "phone_serial": request.phone_serial}


@router.get("/{serial}")
async def get_device(serial: str):
    """Get device info by serial."""
    info = await phone_manager.get_device_info(serial)
    return info
