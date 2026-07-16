"""Phone controller via EMC Test Tool APK (ADB broadcast).

手机控制统一走 com.emc.testtool 的 AdbControlReceiver，不再使用旧版 shell/坐标点击方案。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
import re

# EMC Test Tool APK（与 EMCTestTool 工程一致）
EMC_PACKAGE = "com.emc.testtool"
EMC_RECEIVER = "com.emc.automation.adb.AdbControlReceiver"
ACTION_START = "com.emc.test.START"
ACTION_STOP = "com.emc.test.STOP"
EXTRA_MODULE = "module"
# 与 APK 各 feature 的 @StringKey(...) 保持一致。新增 APK 模块时需同步更新。
APK_TEST_MODULE_IDS = frozenset(
    {
        "screen_on",
        "screen_off",
        "cpu_stress",
        "music",
        "front_camera",
        "rear_camera",
        "wide_preview",
        "tele_preview",
        "flashlight",
        "glyph_torch",
        "vibrator",
        "wifi_scan",
        "bluetooth_scan",
        "gps",
        "sensor",
        "charging",
    }
)
# 屏幕控制由测试平台直接通过 ADB 执行，不依赖 APK 的同名 TestModule。
PLATFORM_SCREEN_SCENARIO_IDS = frozenset({"screen_off", "screen_on"})


@dataclass
class PhoneState:
    screen: str = "off"       # "off", "on"
    brightness: int = 50
    camera: str = "off"       # "off", "preview", "recording"
    vibration: bool = False
    audio: bool = False
    cpu_load: bool = False
    glyph: bool = False
    charging: bool = False
    usb_data: bool = False
    emc_module: str = ""      # APK TestModule ID；YAML 场景 name 应与该值完全一致


class PhoneController:
    """通过 EMC APK 广播控制 Desense 干扰场景。"""

    def __init__(self, serial: str, package: str = EMC_PACKAGE):
        self.serial = serial
        self.package = package

    async def _adb(self, *args: str) -> str:
        proc = await asyncio.create_subprocess_exec(
            "adb", "-s", self.serial, *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(f"ADB error: {stderr.decode()}")
        return stdout.decode()

    async def _adb_ok(self, *args: str) -> bool:
        try:
            await self._adb(*args)
            return True
        except RuntimeError:
            return False

    async def install_apk(self, apk_path: Path) -> str:
        """Install or update an APK on the configured ADB device."""
        if not apk_path.is_file():
            raise RuntimeError(f"APK 文件不存在: {apk_path}")
        return await self._adb("install", "-r", str(apk_path))

    async def grant_glyph_permission(self) -> str:
        """Grant the developer secure-setting permission required by glyph_torch."""
        return await self._adb(
            "shell",
            "pm",
            "grant",
            self.package,
            "android.permission.WRITE_SECURE_SETTINGS",
        )

    async def launch_emc_app(self) -> None:
        await self._adb(
            "shell", "am", "start", "-n", f"{self.package}/.MainActivity",
        )

    async def _broadcast(self, action: str, extras: list[str] | None = None) -> None:
        cmd = [
            "shell", "am", "broadcast",
            "-a", action,
            "-n", f"{self.package}/{EMC_RECEIVER}",
        ]
        if extras:
            cmd.extend(extras)
        await self._adb(*cmd)

    async def start_module(self, module_id: str) -> None:
        if module_id not in APK_TEST_MODULE_IDS:
            raise ValueError(
                f"未知 APK 场景模块: {module_id}；"
                f"可用模块: {', '.join(sorted(APK_TEST_MODULE_IDS))}"
            )
        if module_id == "screen_off":
            await self.screen_off()
            return
        if module_id == "screen_on":
            await self.screen_on()
            return
        await self._broadcast(
            ACTION_START,
            ["--es", EXTRA_MODULE, module_id],
        )

    async def stop_all_scenarios(self) -> None:
        await self._broadcast(ACTION_STOP)

    async def screen_off(self) -> None:
        """Force display sleep without toggling the current screen state."""
        await self._adb("shell", "input", "keyevent", "223")  # KEYCODE_SLEEP

    async def screen_on(self) -> None:
        """Wake, dismiss the lock screen, leave the foreground app, and return Home."""
        await self._adb("shell", "input", "keyevent", "224")  # KEYCODE_WAKEUP
        await asyncio.sleep(0.3)

        size_output = await self._adb("shell", "wm", "size")
        sizes = re.findall(r"(\d+)x(\d+)", size_output)
        width, height = (int(sizes[-1][0]), int(sizes[-1][1])) if sizes else (1080, 2400)

        # Dismiss a swipe-only lock screen.
        await self._adb(
            "shell",
            "input",
            "swipe",
            str(width // 2),
            str(round(height * 0.82)),
            str(width // 2),
            str(round(height * 0.25)),
            "250",
        )
        await asyncio.sleep(0.2)

        # Bottom-up gesture exits a foreground APK under gesture navigation.
        await self._adb(
            "shell",
            "input",
            "swipe",
            str(width // 2),
            str(round(height * 0.94)),
            str(width // 2),
            str(round(height * 0.15)),
            "250",
        )
        await asyncio.sleep(0.2)

        # Left-edge swipe to the right maps to the Android Back gesture.
        await self._adb(
            "shell",
            "input",
            "swipe",
            "5",
            str(height // 2),
            str(round(width * 0.30)),
            str(height // 2),
            "200",
        )
        # HOME is the final deterministic step; a swipe alone cannot guarantee Launcher.
        await self._adb("shell", "input", "keyevent", "3")  # KEYCODE_HOME

    async def is_screen_on(self) -> bool:
        """读取系统显示状态，用于场景切换后的亮/灭屏确认。"""
        power = await self._adb("shell", "dumpsys", "power")
        text = power.lower()
        if "mwakefulness=awake" in text or "mwakefulness=dreaming" in text:
            return True
        if "mwakefulness=asleep" in text or "mwakefulness=dozing" in text:
            return False

        display = (await self._adb("shell", "dumpsys", "display")).lower()
        if "state=on" in display:
            return True
        if "state=off" in display:
            return False
        raise RuntimeError("无法读取屏幕亮灭状态")

    async def set_airplane_mode(self, enabled: bool) -> None:
        """切换飞行模式。优先 cmd connectivity，避免系统广播权限拒绝。"""
        state = "enable" if enabled else "disable"
        if await self._adb_ok("shell", "cmd", "connectivity", "airplane-mode", state):
            return
        value = "1" if enabled else "0"
        if not await self._adb_ok(
            "shell", "settings", "put", "global", "airplane_mode_on", value
        ):
            raise RuntimeError("无法切换飞行模式（cmd connectivity 与 settings 均失败）")
        # Android 13+ 禁止 shell 发送 AIRPLANE_MODE 广播，仅写 settings 即可

    async def recover_network_registration(self) -> None:
        """注册失败后恢复动作：停场景 + 尝试飞行模式开关（失败不中断测试）。"""
        await self.stop_all_scenarios()
        await asyncio.sleep(0.5)
        try:
            await self.set_airplane_mode(True)
            await asyncio.sleep(1.0)
            await self.set_airplane_mode(False)
            await asyncio.sleep(2.0)
        except RuntimeError:
            # 部分机型禁止 ADB 控飞行模式，退化为等待自然重注册
            await asyncio.sleep(3.0)

    async def adb_reconnect(self, wait_s: float = 2.0) -> None:
        """尝试重建 ADB 链路。"""
        proc = await asyncio.create_subprocess_exec(
            "adb", "reconnect",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        await proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError("ADB reconnect 失败")
        await asyncio.sleep(wait_s)

    async def reboot_and_wait(self, boot_timeout_s: float = 180.0, poll_s: float = 3.0) -> None:
        """重启手机并等待 ADB 恢复在线。"""
        await self._adb("reboot")
        start = asyncio.get_running_loop().time()
        while asyncio.get_running_loop().time() - start < boot_timeout_s:
            try:
                text = (await self._adb("shell", "getprop", "sys.boot_completed")).strip()
                if text == "1":
                    return
            except RuntimeError:
                pass
            await asyncio.sleep(poll_s)
        raise RuntimeError(f"手机重启后超时未恢复（>{boot_timeout_s}s）")

    async def is_charging(self) -> bool:
        result = await self._adb("shell", "dumpsys", "battery")
        return "AC powered: true" in result or "USB powered: true" in result

    async def is_network_registered(self) -> bool:
        """查询手机侧是否已驻网（与仪表 CALLSTAT 交叉验证）。"""
        try:
            reg = await self._adb("shell", "dumpsys", "telephony.registry")
        except RuntimeError:
            reg = ""
        for line in reg.splitlines():
            text = line.strip()
            if "mDataRegState" in text:
                if "IN_SERVICE" in text or "=0(" in text or "=0," in text:
                    return True
                if "OUT_OF_SERVICE" in text or "=1(" in text:
                    return False
            if "mVoiceRegState" in text:
                if "IN_SERVICE" in text or "=0(" in text or "=0," in text:
                    return True
                if "OUT_OF_SERVICE" in text or "=1(" in text:
                    return False
        try:
            operator = (await self._adb("shell", "getprop", "gsm.operator.alpha")).strip()
            return bool(operator and operator not in ('', '""', "null"))
        except RuntimeError:
            return False

    def _resolve_module(self, state: PhoneState) -> str | None:
        """将 YAML phone_state 映射为 EMC TestModule id。"""
        if state.emc_module:
            return state.emc_module

        # 多字段同时开启时按干扰强度优先级取单一模块（APK 一次只跑一个场景）
        if state.camera in ("preview", "recording"):
            return "rear_camera"
        if state.emc_module in (
            "wide_preview", "tele_preview", "front_camera", "rear_camera", "charging"
        ):
            return state.emc_module
        if state.cpu_load:
            return "cpu_stress"
        if state.audio:
            return "music"
        if state.glyph:
            return "glyph_torch"
        if state.vibration:
            return "vibrator"
        return None

    async def apply_state(self, state: PhoneState) -> None:
        """应用场景：先 STOP；屏幕场景走 ADB，其余场景走 APK module。"""
        await self.stop_all_scenarios()
        await asyncio.sleep(0.3)

        module_id = self._resolve_module(state)

        # 基准 / 屏幕场景：直接通过 ADB 控制，不依赖 APK 的 screen_on/screen_off。
        if module_id in PLATFORM_SCREEN_SCENARIO_IDS:
            if module_id == "screen_off":
                await self.screen_off()
            else:
                await self.screen_on()
            return

        # 无 APK module 的屏幕状态：直接通过 ADB 控制。
        if module_id is None:
            if state.screen == "off":
                await self.screen_off()
            else:
                await self.screen_on()
            return

        await self.launch_emc_app()
        await asyncio.sleep(1.0)
        await self.start_module(module_id)
        await asyncio.sleep(0.5)
        # 对“灭屏场景”（如振动/灯带）强制回到黑屏，避免与 APK 常亮策略冲突。
        if state.screen == "off":
            await self.screen_off()

    async def get_current_state(self) -> PhoneState:
        return PhoneState(charging=await self.is_charging())
