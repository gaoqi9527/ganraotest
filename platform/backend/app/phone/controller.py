"""Phone controller via EMC Test Tool APK (ADB broadcast).

手机控制统一走 com.emc.testtool 的 AdbControlReceiver，不再使用旧版 shell/坐标点击方案。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import re
import time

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
CAMERA_READY_MODULE_IDS = frozenset(
    {"front_camera", "rear_camera", "wide_preview", "tele_preview"}
)
CAMERA_STATUS_URI = "content://com.emc.testtool.camera-status/status"


def _local_timezone_name() -> str:
    now = datetime.now().astimezone()
    tzinfo = now.tzinfo
    if tzinfo is None:
        return "UTC"
    key = getattr(tzinfo, "key", None)
    if isinstance(key, str) and "/" in key:
        return key
    return "Asia/Shanghai"


@dataclass
class PhoneState:
    screen: str = "off"       # "off", "on"
    brightness: int = 100     # 保留 payload 兼容；亮屏场景统一强制最大亮度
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
            "shell",
            "am",
            "start",
            "--activity-clear-top",
            "-n",
            f"{self.package}/.MainActivity",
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
        if module_id in CAMERA_READY_MODULE_IDS:
            await self._adb("shell", "content", "delete", "--uri", CAMERA_STATUS_URI)
        await self._broadcast(
            ACTION_START,
            ["--es", EXTRA_MODULE, module_id],
        )

    async def wait_for_module_ready(self, module_id: str, timeout_s: float = 30.0) -> None:
        """等待四个相机场景完成首帧/录像启动的 APK 就绪回执。"""
        if module_id not in CAMERA_READY_MODULE_IDS:
            return

        deadline = time.monotonic() + timeout_s
        last_state = "未收到状态"
        while time.monotonic() < deadline:
            output = await self._adb("shell", "content", "query", "--uri", CAMERA_STATUS_URI)
            module_match = re.search(r"module_id=([^,\s]+)", output)
            state_match = re.search(r"state=([^,\s]+)", output)
            detail_match = re.search(r"detail=([^,\n]*)", output)
            reported_module = module_match.group(1) if module_match else ""
            state = state_match.group(1) if state_match else ""
            detail = detail_match.group(1).strip() if detail_match else ""
            last_state = f"module={reported_module or '-'}, state={state or '-'}, detail={detail or '-'}"

            if reported_module == module_id and state == "ready":
                return
            if reported_module == module_id and state == "error":
                raise RuntimeError(f"相机场景 {module_id} 启动失败: {detail or 'APK 返回 error'}")
            await asyncio.sleep(0.5)

        raise RuntimeError(
            f"相机场景 {module_id} 在 {timeout_s:.0f} 秒内未就绪（{last_state}）"
        )

    async def stop_all_scenarios(self) -> None:
        await self._broadcast(ACTION_STOP)

    async def disable_temperature_warning(self) -> str:
        """关闭系统高温告警弹窗（Nothing/OEM：show_temperature_warning=0）。"""
        return await self._adb(
            "shell",
            "settings",
            "put",
            "global",
            "show_temperature_warning",
            "0",
        )

    async def sync_time_from_pc(self) -> dict[str, str]:
        """将手机日期/时间/时区同步为当前 PC 本地时间。"""
        now = datetime.now().astimezone()
        unix_ms = int(now.timestamp() * 1000)
        date_cmd = now.strftime("%m%d%H%M%Y.%S")
        tz_name = _local_timezone_name()
        pc_time = now.strftime("%Y-%m-%d %H:%M:%S %z")

        try:
            phone_time_before = (await self._adb("shell", "date")).strip()
        except RuntimeError:
            phone_time_before = ""

        await self._adb_ok("shell", "settings", "put", "global", "auto_time", "0")
        await self._adb_ok("shell", "settings", "put", "global", "auto_time_zone", "0")
        await self._adb_ok("shell", "cmd", "alarm", "set-timezone", tz_name)
        await self._adb_ok("shell", "setprop", "persist.sys.timezone", tz_name)

        set_ok = False
        last_error = ""
        for args in (
            ("shell", "cmd", "alarm", "set-time", str(unix_ms)),
            ("shell", "date", "-s", date_cmd),
            ("shell", "su", "0", "cmd", "alarm", "set-time", str(unix_ms)),
            ("shell", "su", "0", "date", "-s", date_cmd),
        ):
            try:
                await self._adb(*args)
                set_ok = True
                break
            except RuntimeError as exc:
                last_error = str(exc)

        if not set_ok:
            raise RuntimeError(
                "无法设置手机时间。请确认 USB 调试已开启；部分机型需 root 或工程版系统。"
                f" 详情: {last_error}"
            )

        await self._adb_ok("shell", "am", "broadcast", "-a", "android.intent.action.TIME_SET")
        await self._adb_ok(
            "shell", "am", "broadcast", "-a", "android.intent.action.TIMEZONE_CHANGED"
        )

        try:
            phone_time_after = (await self._adb("shell", "date")).strip()
        except RuntimeError:
            phone_time_after = ""

        return {
            "pc_time": pc_time,
            "timezone": tz_name,
            "phone_time_before": phone_time_before,
            "phone_time_after": phone_time_after,
        }

    async def screen_off(self) -> None:
        """Force display sleep without toggling the current screen state."""
        # 亮屏场景开启的 USB 保持唤醒必须先撤销，否则 KEYCODE_SLEEP 可能被忽略。
        await self._adb_ok("shell", "svc", "power", "stayon", "false")
        await self._adb("shell", "input", "keyevent", "223")  # KEYCODE_SLEEP

    async def screen_on(self, *, force_unlock_desktop: bool = False) -> None:
        """点亮可交互屏幕，并始终保持最大亮度和 USB 唤醒。"""
        brightness_value = 255
        await self._adb_ok("shell", "settings", "put", "system", "screen_brightness_mode", "0")
        await self._adb_ok(
            "shell", "settings", "put", "system", "screen_brightness", str(brightness_value)
        )
        await self._adb_ok("shell", "svc", "power", "stayon", "true")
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
        if force_unlock_desktop:
            # GSM 通话过程中系统常回到锁屏层；额外模拟人工连续上划，确保
            # 从锁屏/通话界面进入可交互桌面。默认关闭，避免改变 LTE/WCDMA。
            for _ in range(2):
                await self._adb(
                    "shell",
                    "input",
                    "swipe",
                    str(width // 2),
                    str(round(height * 0.88)),
                    str(width // 2),
                    str(round(height * 0.18)),
                    "350",
                )
                await asyncio.sleep(0.35)
        await self._adb("shell", "input", "keyevent", "3")  # KEYCODE_HOME

    async def is_screen_on(self) -> bool:
        """读取屏幕可交互状态；AOD/Dreaming 不属于亮屏测试的 ``on``。"""
        power = await self._adb("shell", "dumpsys", "power")
        text = power.lower()
        if "mwakefulness=awake" in text:
            return True
        if (
            "mwakefulness=asleep" in text
            or "mwakefulness=dozing" in text
            or "mwakefulness=dreaming" in text
        ):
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

    async def enable_wifi(self) -> None:
        await self._adb_ok("shell", "svc", "wifi", "enable")
        await asyncio.sleep(1.0)

    async def connect_wifi_network(
        self,
        ssid: str,
        *,
        security: str = "open",
        password: str = "",
    ) -> dict:
        """ADB 连接指定 WiFi（Android 10+ cmd wifi connect-network）。"""
        target = str(ssid or "").strip()
        if not target:
            raise ValueError("SSID 不能为空")
        sec = str(security or "open").strip().lower()
        await self.enable_wifi()

        actions: list[str] = []
        if sec in {"open", "owe", "nopass"}:
            ok = await self._adb_ok("shell", "cmd", "wifi", "connect-network", target, "open")
            actions.append(f"cmd wifi connect-network {target} open")
        elif sec in {"wpa2", "wpa", "psk", "wpa2_psk"}:
            if not str(password or "").strip():
                raise ValueError("WPA2 网络需要 wifi_ap_password")
            ok = await self._adb_ok(
                "shell",
                "cmd",
                "wifi",
                "connect-network",
                target,
                "wpa2",
                str(password),
            )
            actions.append(f"cmd wifi connect-network {target} wpa2 ****")
        else:
            raise ValueError(f"不支持的 WiFi 加密类型: {security}")

        await asyncio.sleep(2.0)
        return {"adb_ok": ok, "actions": actions, "ssid": target, "security": sec}

    async def get_wifi_link_status(self) -> dict:
        """读取当前 WiFi 连接摘要（dumpsys wifi + wlan0 IP）。"""
        text = await self._adb("shell", "dumpsys", "wifi")
        ssid: str | None = None
        supplicant: str | None = None
        for line in text.splitlines():
            stripped = line.strip()
            if "Supplicant state:" in stripped:
                supplicant = stripped.split(":", 1)[1].strip()
            if "SSID:" in stripped and "BSSID" not in stripped:
                match = re.search(r'SSID:\s*"([^"]*)"', stripped)
                if not match:
                    match = re.search(r"SSID:\s*([^,\s]+)", stripped)
                if match:
                    ssid = match.group(1).strip('"')

        ip_addr: str | None = None
        if await self._adb_ok("shell", "ip", "-o", "addr", "show", "wlan0"):
            try:
                ip_out = await self._adb("shell", "ip", "-o", "addr", "show", "wlan0")
                ip_match = re.search(r"inet (\S+)", ip_out)
                if ip_match:
                    ip_addr = ip_match.group(1).split("/")[0]
            except RuntimeError:
                pass

        return {
            "ssid": ssid,
            "supplicant_state": supplicant,
            "ip_address": ip_addr,
        }

    async def is_wifi_connected_to(self, ssid: str) -> tuple[bool, dict]:
        info = await self.get_wifi_link_status()
        target = str(ssid or "").strip()
        current = str(info.get("ssid") or "").strip().strip('"')
        state = str(info.get("supplicant_state") or "").upper()
        has_ip = bool(info.get("ip_address"))
        connected = current == target and ("COMPLETED" in state or has_ip)
        info["target_ssid"] = target
        info["connected"] = connected
        return connected, info

    async def wait_wifi_connected_to(
        self,
        ssid: str,
        *,
        timeout_s: float = 30.0,
        poll_s: float = 1.0,
    ) -> dict:
        deadline = time.monotonic() + max(5.0, float(timeout_s))
        poll_s = max(0.4, float(poll_s))
        attempts: list[dict] = []
        while time.monotonic() < deadline:
            ok, info = await self.is_wifi_connected_to(ssid)
            attempts.append(dict(info))
            if ok:
                return {"ok": True, "info": info, "attempts": attempts[-5:]}
            await asyncio.sleep(poll_s)
        last = attempts[-1] if attempts else {}
        return {"ok": False, "info": last, "attempts": attempts[-5:]}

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

    async def get_voice_call_state(self) -> str:
        """读取手机语音呼叫状态：ringing / active / idle / unknown。

        优先 telephony.registry 的 mCallState（0=idle, 1=ringing, 2=offhook），
        再用 dumpsys telecom 的 Call state 兜底。
        """
        # telephony.registry：多卡时任一路 ringing/active 即视为有呼叫
        try:
            reg = await self._adb("shell", "dumpsys", "telephony.registry")
        except RuntimeError:
            reg = ""
        codes: list[int] = []
        for line in reg.splitlines():
            text = line.strip()
            if text.startswith("mCallState="):
                try:
                    codes.append(int(text.split("=", 1)[1].strip().split()[0]))
                except ValueError:
                    pass
        if 1 in codes:
            return "ringing"
        if 2 in codes:
            return "active"

        try:
            telecom = await self._adb("shell", "dumpsys", "telecom")
        except RuntimeError:
            telecom = ""
        # 当前呼叫列表常见形态：[Call id=TC@N, state=RINGING|ACTIVE, ...]
        if re.search(r"\[Call id=TC@\d+, state=RINGING\b", telecom):
            return "ringing"
        if re.search(r"\[Call id=TC@\d+, state=ACTIVE\b", telecom):
            return "active"
        # 兼容部分机型 dumpsys 格式差异
        if re.search(r"\bstate\s*=\s*RINGING\b", telecom, re.I):
            return "ringing"
        if re.search(r"\bstate\s*=\s*ACTIVE\b", telecom, re.I):
            return "active"
        if "mCallState=" in reg or "Call id=TC@" in telecom:
            return "idle"
        return "unknown"

    async def answer_incoming_call_once(self, *, wake: bool = True) -> list[str]:
        """尝试接听一次来电（WCDMA/GSM Termination：仪表 CALLSA 后手机需接听）。

        每轮最多下发一个接听动作。前一版连续下发 CALL、HEADSETHOOK、telecom、
        phone service；前一个动作已接通时，后续动作可能再次切换呼叫状态。
        """
        actions: list[str] = []
        if wake:
            if await self._adb_ok("shell", "input", "keyevent", "224"):  # KEYCODE_WAKEUP
                actions.append("wakeup")
            await asyncio.sleep(0.25)
        # KEYCODE_CALL — 本机实测对响铃来电有效
        if await self._adb_ok("shell", "input", "keyevent", "5"):
            actions.append("keyevent_call")
            return actions

        # 仅在首选命令本身失败时才尝试一个备用动作；绝不在同一轮叠加多个动作。
        if await self._adb_ok("shell", "cmd", "telecom", "answer-call"):
            actions.append("cmd_telecom_answer")
            return actions
        if await self._adb_ok("shell", "service", "call", "phone", "5"):
            actions.append("service_call_phone_5")
        return actions

    async def wait_ringing_and_answer(
        self,
        *,
        timeout_s: float = 30.0,
        poll_s: float = 1.0,
        aggressive: bool = False,
    ) -> dict:
        """等待手机进入 ringing，再 ADB 接听，直到 active 或超时。

        若已是 active（已接通）直接成功。
        aggressive=True：即使 dumpsys 未报 ringing（仪表已寻呼时）也周期性发接听键。
        """
        timeout_s = max(5.0, float(timeout_s))
        poll_s = max(0.4, float(poll_s))
        deadline = asyncio.get_running_loop().time() + timeout_s
        saw_ringing = False
        answer_actions: list[str] = []
        states: list[str] = []
        answer_round = 0

        while asyncio.get_running_loop().time() < deadline:
            state = await self.get_voice_call_state()
            states.append(state)
            if state == "active":
                return {
                    "ok": True,
                    "phone_state": state,
                    "saw_ringing": saw_ringing or True,
                    "answer_actions": answer_actions,
                    "states": states[-12:],
                }
            if state == "ringing":
                saw_ringing = True
                answer_round += 1
                batch = await self.answer_incoming_call_once(wake=(answer_round == 1))
                answer_actions.extend(f"{a}#{answer_round}" for a in batch)
            elif saw_ringing or aggressive:
                # 刚发过接听，或仪表侧已寻呼但手机状态未知：继续补发接听
                answer_round += 1
                batch = await self.answer_incoming_call_once(wake=(answer_round == 1))
                answer_actions.extend(f"{a}#{answer_round}" for a in batch)
            await asyncio.sleep(poll_s)

        return {
            "ok": False,
            "phone_state": states[-1] if states else "unknown",
            "saw_ringing": saw_ringing,
            "answer_actions": answer_actions,
            "states": states[-12:],
        }

    async def answer_incoming_call(
        self,
        *,
        attempts: int = 10,
        interval_s: float = 1.5,
        wake_first: bool = True,
    ) -> dict:
        """在超时窗口内重复尝试接听来电（不先判断 ringing，兼容旧调用）。"""
        attempts = max(1, int(attempts))
        interval_s = max(0.3, float(interval_s))
        all_actions: list[str] = []
        for i in range(attempts):
            batch = await self.answer_incoming_call_once(wake=(wake_first and i == 0) or False)
            all_actions.extend(f"{a}#{i + 1}" for a in batch)
            if i + 1 < attempts:
                await asyncio.sleep(interval_s)
        return {"attempts": attempts, "actions": all_actions}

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

    async def apply_state(
        self, state: PhoneState, *, force_unlock_desktop: bool = False
    ) -> None:
        """应用场景：先 STOP；屏幕场景走 ADB，其余场景走 APK module。"""
        module_id = self._resolve_module(state)
        await self.stop_all_scenarios()
        # CameraX 释放旧 CameraProvider/Recorder 需要明显长于普通模块的 STOP 广播。
        await asyncio.sleep(2.0 if module_id in CAMERA_READY_MODULE_IDS else 0.3)

        # 基准 / 屏幕场景：直接通过 ADB 控制，不依赖 APK 的 screen_on/screen_off。
        if module_id in PLATFORM_SCREEN_SCENARIO_IDS:
            if module_id == "screen_off":
                await self.screen_off()
            else:
                await self.screen_on(force_unlock_desktop=force_unlock_desktop)
            return

        # 无 APK module 的屏幕状态：直接通过 ADB 控制。
        if module_id is None:
            if state.screen == "off":
                await self.screen_off()
            else:
                await self.screen_on(force_unlock_desktop=force_unlock_desktop)
            return

        # APK 模块（尤其 CPU 满载）从锁屏界面启动时可能仅停留在锁屏页，
        # 导致应用进程被系统限制。要求亮屏的场景先完整唤醒和解锁再启动模块。
        if state.screen == "on":
            await self.screen_on(force_unlock_desktop=force_unlock_desktop)

        await self.launch_emc_app()
        # 等待 MainActivity.onStart() 绑定 CameraActivityLauncher，避免广播先到而相机页被后台启动限制拦截。
        await asyncio.sleep(2.0)
        await self.start_module(module_id)
        await self.wait_for_module_ready(module_id)
        await asyncio.sleep(0.5)
        # 对“灭屏场景”（如振动/灯带）强制回到黑屏，避免与 APK 常亮策略冲突。
        # music 播放期间不强制灭屏，保留 APK/系统自身的显示策略。
        if state.screen == "off" and module_id != "music":
            await self.screen_off()

    async def get_current_state(self) -> PhoneState:
        return PhoneState(charging=await self.is_charging())
