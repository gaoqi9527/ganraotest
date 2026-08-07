"""Rohde & Schwarz CMW500 driver — profile-driven (WiFi SIGN / PER 优先)."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

from app.instruments.registry import register
from app.instruments.drivers.callbox.base import BaseCallBox, SensitivityResult
from app.instruments.setup import InstrumentSetup
from app.test_engine.search import SearchConfig, SearchEngine

logger = logging.getLogger(__name__)

_WIFI_STANDARD_KEYS = {
    "802.11A": "set_standard_11a",
    "802.11B": "set_standard_11b",
    "802.11G": "set_standard_11g",
}


@register("cmw500")
class CMW500(BaseCallBox):
    """CMW500 — 通过 instruments.yaml scpi_profile 下发 WLAN SIGN 命令。"""

    def __init__(self, name: str, transport):
        super().__init__(name, transport)
        self._profile: dict[str, Any] = {
            "sensitivity_mode": "per",
            "connection_state_query": ["FETCh:WLAN:SIGN:PSWitched:STATe?"],
            "connected_tokens": ["ASS"],
            "callstat_registered_codes": [],
            "bler_query": ["FETCh:WLAN:SIGN:PER?"],
            "olvl_floor_dbm": -85.0,
            "sensitivity_settle_s": 0.5,
            "sensitivity_fine_step_db": 0.5,
            "sensitivity_max_fine_steps": 5,
            "per_query_timeout_s": 15.0,
        }
        self._lab_trace: list[dict] | None = None
        self._bler_session_ready = False
        self._last_bler_raw: str | None = None
        self._wifi_standard: str | None = None
        self._wifi_channel: int | None = None
        self._per_packet_count: int | None = None
        self._wlan_scpi_legacy: bool | None = None

    async def initialize(self) -> None:
        await super().initialize()
        self._wlan_scpi_legacy = None
        legacy = self._is_legacy_wlan_scpi()
        logger.info(
            "CMW500 %s firmware=%s wlan_scpi=%s",
            self.name,
            self._firmware_label(),
            "legacy" if legacy else "modern",
        )

    @staticmethod
    def _parse_firmware_tuple(idn: str | None) -> tuple[int, int, int]:
        if not idn:
            return (99, 99, 99)
        parts = str(idn).split(",")
        if len(parts) < 4:
            return (99, 99, 99)
        match = re.match(r"(\d+)\.(\d+)\.(\d+)", parts[3].strip())
        if not match:
            return (99, 99, 99)
        return tuple(int(x) for x in match.groups())

    def _firmware_label(self) -> str:
        parts = (self._idn or "").split(",")
        return parts[3].strip() if len(parts) >= 4 else "unknown"

    def _is_legacy_wlan_scpi(self) -> bool:
        """CMW WLAN 旧语法：无 :ANTenna<n>；ROUTe 为 SCELl RF…（无 FLEXible SUA012）。"""
        if self._wlan_scpi_legacy is not None:
            return self._wlan_scpi_legacy
        explicit = str(self._profile.get("wlan_scpi") or "").strip().lower()
        if explicit in {"legacy", "modern"}:
            self._wlan_scpi_legacy = explicit == "legacy"
            return self._wlan_scpi_legacy
        major, minor, patch = self._parse_firmware_tuple(self._idn)
        # 实测 3.5.137 与手册 V3.7.60+ 语法不兼容
        if (major, minor, patch) == (99, 99, 99):
            # *IDN? 解析失败时：有 *_legacy 成对键则默认走 legacy，避免误发 SYNC ON 等 modern 命令
            self._wlan_scpi_legacy = bool(self._profile.get("bler_prepare_legacy"))
        else:
            self._wlan_scpi_legacy = (major, minor, patch) < (3, 7, 60)
        return self._wlan_scpi_legacy

    def _resolve_profile_key(self, key: str) -> str:
        """legacy 固件仅替换存在 *_legacy 成对键的项；其余键（preset 等）两版共用。"""
        if not self._is_legacy_wlan_scpi():
            return key
        legacy_key = f"{key}_legacy"
        if self._profile.get(legacy_key):
            return legacy_key
        return key

    def wlan_scpi_info(self) -> dict[str, str]:
        legacy = self._is_legacy_wlan_scpi()
        return {
            "wlan_scpi": "legacy" if legacy else "modern",
            "firmware": self._firmware_label(),
            "idn": str(self._idn or ""),
            "threshold": "< 3.7.60 → legacy；≥ 3.7.60 → modern",
        }

    async def configure(self, config: dict) -> None:
        profile = config.get("scpi_profile") or {}
        if isinstance(profile, dict):
            self._profile.update(profile)
        self._bler_session_ready = False
        self._per_packet_count = None
        self._wlan_scpi_legacy = None

    def is_wifi_profile(self) -> bool:
        mode = str(self._profile.get("sensitivity_mode", "")).lower()
        if mode in {"per", "wifi"}:
            return True
        return bool(self._profile.get("select_wifi"))

    def _wifi_standard_key(self, standard: str | None) -> str:
        token = str(standard or self._wifi_standard or "802.11a").strip().upper()
        return _WIFI_STANDARD_KEYS.get(token, "set_standard_11a")

    def render_wifi_standard_commands(self, standard: str) -> list[str]:
        key = self._wifi_standard_key(standard)
        return self._render_commands(key)

    def _render_commands(self, key: str, **kwargs) -> list[str]:
        resolved = self._resolve_profile_key(key)
        raw = self._profile.get(resolved)
        if not raw:
            raise RuntimeError(f"SCPI profile 键 {resolved} 未配置或为空")
        commands: list[str] = []
        for cmd in raw:
            if not isinstance(cmd, str):
                continue
            try:
                commands.append(cmd.format(**kwargs))
            except Exception:
                commands.append(cmd)
        return commands

    def _render_profile_commands(self, templates: list[str], **kwargs) -> list[str]:
        commands: list[str] = []
        for cmd in templates:
            if not isinstance(cmd, str):
                continue
            try:
                commands.append(cmd.format(**kwargs))
            except Exception:
                commands.append(cmd)
        return commands

    async def _check_scpi_error(self, context: str = "") -> str | None:
        """R&S 仪表：write 后查 SYST:ERR?，非 0 视为失败。"""
        try:
            err = (await self.scpi_query("SYST:ERR?") or "").strip()
        except Exception as exc:
            return f"SYST:ERR? 查询失败: {exc}"
        if not err:
            return None
        code = err.split(",", 1)[0].strip()
        if code in {"0", "+0", "0.0"}:
            return None
        label = f" ({context})" if context else ""
        return f"{err}{label}"

    async def _write_checked(self, cmd: str, *, label: str = "") -> tuple[bool, str | None]:
        try:
            await self.scpi_write(cmd)
        except Exception as exc:
            return False, str(exc)
        err = await self._check_scpi_error(label or cmd)
        if err:
            return False, err
        return True, None

    async def _clear_scpi_errors(self) -> None:
        try:
            await self.scpi_write("*CLS")
        except Exception:
            pass

    async def _write_checked_optional(self, cmd: str, *, label: str = "") -> tuple[bool, str | None]:
        success, detail = await self._write_checked(cmd, label=label)
        return success, detail

    async def _try_write_many(
        self,
        commands: list[str],
        label: str = "",
        *,
        optional: bool = False,
    ) -> bool:
        ok = False
        for cmd in commands:
            success, detail = await self._write_checked(cmd, label=label or cmd)
            if success:
                ok = True
                if self._lab_trace is not None:
                    self._lab_trace.append({"command": cmd, "response": "(write ok)", "ok": True})
                continue
            logger.warning("CMW500 write fail [%s]: %s (%s)", label, cmd, detail)
            if self._lab_trace is not None:
                self._lab_trace.append({"command": cmd, "response": detail or "(failed)", "ok": False})
            if not optional:
                return ok
        return ok

    async def _try_write_all(
        self,
        commands: list[str],
        label: str = "",
        *,
        required_prefixes: tuple[str, ...] | None = None,
    ) -> tuple[bool, list[dict]]:
        """逐条写入；required_prefixes 匹配到的命令失败则整体失败。"""
        await self._clear_scpi_errors()
        results: list[dict] = []
        batch_ok = True
        for cmd in commands:
            success, detail = await self._write_checked(cmd, label=label or cmd)
            item = {
                "command": cmd,
                "response": detail or "(write ok)",
                "ok": success,
            }
            results.append(item)
            if self._lab_trace is not None:
                self._lab_trace.append(
                    {"command": cmd, "response": item["response"], "ok": success}
                )
            if not success:
                required = required_prefixes is None or any(
                    cmd.startswith(prefix) for prefix in required_prefixes
                )
                if required:
                    batch_ok = False
        return batch_ok, results

    async def _query_checked(self, cmd: str, timeout_s: float = 5.0) -> dict:
        import asyncio

        try:
            resp = await asyncio.wait_for(self.scpi_query(cmd), timeout=timeout_s)
            err = await self._check_scpi_error(cmd)
            text = (resp or "").strip()
            return {
                "command": cmd,
                "response": text,
                "ok": err is None,
                "scpi_error": err,
            }
        except Exception as exc:
            return {"command": cmd, "response": str(exc), "ok": False}

    async def _apply_profile_write_and_verify(
        self,
        write_key: str,
        verify_key: str,
        **kwargs,
    ) -> dict:
        profile_used = self._resolve_profile_key(write_key)
        write_cmds = self._render_commands(write_key, **kwargs)
        required = (
            ("CONFigure:WLAN:SIGN:RFSettings:EATTenuation",)
            if "ext_loss" in write_key
            else ("CONFigure:WLAN:SIGN:RFSettings:EPEPower",)
            if "expected_pep" in write_key
            else None
        )
        ok, results = await self._try_write_all(
            write_cmds,
            label=profile_used,
            required_prefixes=required,
        )

        verify_cmds = self._render_commands(verify_key, **kwargs) if ok else []
        if ok and verify_cmds:
            for query in verify_cmds:
                item = await self._query_checked(query)
                results.append(item)
                if not item.get("ok"):
                    ok = False

        return {
            "ok": ok,
            "profile": profile_used,
            "firmware": self._firmware_label(),
            "wlan_scpi": "legacy" if self._is_legacy_wlan_scpi() else "modern",
            "results": results,
        }

    async def apply_wifi_ext_loss(
        self,
        *,
        ext_loss_ul_db: float,
        ext_loss_dl_db: float,
    ) -> dict:
        kwargs = {
            "ext_loss_ul_db": float(ext_loss_ul_db),
            "ext_loss_dl_db": float(ext_loss_dl_db),
        }
        outcome = await self._apply_profile_write_and_verify(
            "set_ext_loss",
            "ext_loss_verify",
            **kwargs,
        )
        if outcome["ok"]:
            dl_read = None
            ul_read = None
            for item in outcome.get("results") or []:
                cmd = str(item.get("command") or "")
                if "OUTPut?" in cmd:
                    dl_read = item.get("response")
                if "INPut?" in cmd:
                    ul_read = item.get("response")
            outcome["hint"] = (
                f"线损回读：DL={dl_read or '?'} dB，UL={ul_read or '?'} dB "
                f"(目标 DL={ext_loss_dl_db}, UL={ext_loss_ul_db})"
            )
        return outcome

    async def apply_wifi_standard_and_pep(
        self,
        standard: str,
        *,
        expected_pep_dbm: float,
    ) -> dict:
        await self._clear_scpi_errors()
        results: list[dict] = []
        std_cmds = self.render_wifi_standard_commands(standard)
        std_ok = True
        for cmd in std_cmds:
            success, detail = await self._write_checked(cmd, label="set_standard")
            results.append({"command": cmd, "response": detail or "(write ok)", "ok": success})
            if not success:
                if "CONNection:STANdard" in cmd:
                    logger.warning("CMW500 STANdard optional fail: %s (%s)", cmd, detail)
                    continue
                std_ok = False

        pep_kwargs = {"expected_pep_dbm": float(expected_pep_dbm)}
        pep_outcome = await self._apply_profile_write_and_verify(
            "set_expected_pep",
            "expected_pep_verify",
            **pep_kwargs,
        )
        ok = std_ok and bool(pep_outcome.get("ok"))
        results.extend(pep_outcome.get("results") or [])
        profile = pep_outcome.get("profile")

        if ok:
            self._wifi_standard = str(standard or "802.11a").strip()

        return {
            "ok": ok,
            "expected_pep_dbm": float(expected_pep_dbm),
            "profile": profile,
            "firmware": self._firmware_label(),
            "wlan_scpi": "legacy" if self._is_legacy_wlan_scpi() else "modern",
            "results": results,
        }

    async def _try_query_many(self, commands: list[str]) -> str | None:
        for cmd in commands:
            try:
                text = await self.scpi_query(cmd)
                if text is not None and str(text).strip():
                    return str(text).strip()
            except Exception as exc:
                logger.warning("CMW500 query fail [%s]: %s", cmd, exc)
        return None

    async def _write_profile(self, key: str, **kwargs) -> bool:
        cmds = self._render_commands(key, **kwargs)
        return await self._try_write_many(cmds, label=key)

    @staticmethod
    def _parse_first_float(text: str | None, default: float = 1.0) -> float:
        if not text:
            return default
        match = re.search(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?", str(text))
        if not match:
            return default
        try:
            return float(match.group(0))
        except ValueError:
            return default

    def _parse_connection_state(self, text: str | None) -> str | None:
        if text is None:
            return None
        return str(text).strip().upper()

    def _is_associated_state(self, text: str | None) -> bool:
        state = self._parse_connection_state(text)
        if not state:
            return False
        tokens = [str(t).upper() for t in (self._profile.get("connected_tokens") or [])]
        return any(token in state for token in tokens)

    def _parse_per_reliability(self, text: str | None) -> float:
        if not text:
            return 0.0
        parts = [p.strip() for p in str(text).replace(";", ",").split(",") if p.strip()]
        if not parts:
            return 0.0
        return self._parse_first_float(parts[0], default=0.0)

    def _parse_per_value(self, text: str | None) -> float:
        if text is None:
            return 1.0
        raw = str(text).strip()
        # FETCh:WLAN:SIGN:PER? → <Reliability>,<PER %>,<CurrentNoPackets>,...
        parts = [p.strip() for p in raw.replace(";", ",").split(",") if p.strip()]
        if len(parts) >= 2:
            reliability = self._parse_first_float(parts[0], default=0.0)
            if reliability not in {0.0, 0}:
                logger.warning("CMW500 PER reliability=%s raw=%r", parts[0], raw)
            value = self._parse_first_float(parts[1], default=100.0)
        else:
            value = self._parse_first_float(raw, default=100.0)
        # CMW500 PER 字段单位为 %（0~100），含科学计数法：5E-01 = 0.5%
        return min(1.0, max(0.0, value / 100.0))

    async def set_technology(self, tech: str) -> None:
        token = str(tech or "WIFI").strip().upper()
        if token in {"WIFI", "WLAN"}:
            await self._activate_wifi_module()
            return
        # 蜂窝暂不在 CMW500 页启用；保留最小 LTE 兼容供旧代码路径
        if token == "LTE":
            await self.scpi_write("CONFigure:LTE:SIGN:STATe ON")
            await self.scpi_write("CONFigure:NR:SIGN:STATe OFF")
        elif token == "NR":
            await self.scpi_write("CONFigure:LTE:SIGN:STATe OFF")
            await self.scpi_write("CONFigure:NR:SIGN:STATe ON")

    async def run_lab_profile_writes(
        self,
        key: str,
        *,
        optional: bool = False,
        **kwargs,
    ) -> tuple[bool, list[dict]]:
        """分步调试：下发 profile 命令并检查 SYST:ERR?。"""
        profile_key = self._resolve_profile_key(key)
        commands = self._render_commands(key, **kwargs)
        results: list[dict] = []
        ok = True
        await self._clear_scpi_errors()
        for cmd in commands:
            success, detail = await self._write_checked(cmd, label=profile_key)
            entry: dict = {
                "command": cmd,
                "response": detail or "(write ok)",
                "ok": success,
            }
            if not success and optional:
                entry["optional"] = True
                entry["ok"] = True
                entry["response"] = f"{detail or 'failed'} (optional, ignored)"
            results.append(entry)
            if not success and not optional:
                ok = False
                break
        return ok, results

    async def activate_wifi_module_step(self) -> dict:
        """W2：关蜂窝（可选）+ 选 WLAN 路由/带宽。"""
        results: list[dict] = []
        optional = bool(self._profile.get("deselect_cellular_optional"))
        deselect = self._render_commands("deselect_cellular")
        legacy = self._is_legacy_wlan_scpi()
        if deselect and legacy and optional:
            results.append(
                {
                    "command": "(deselect_cellular)",
                    "response": "跳过：legacy 固件无 LTE/WCDMA/GSM SIGN 选件",
                    "ok": True,
                    "optional": True,
                }
            )
        elif deselect:
            _, batch = await self.run_lab_profile_writes(
                "deselect_cellular",
                optional=optional,
            )
            results.extend(batch)

        ok, batch = await self.run_lab_profile_writes("select_wifi")
        results.extend(batch)
        return {
            "ok": ok,
            "profile": self._resolve_profile_key("select_wifi"),
            "firmware": self._firmware_label(),
            "wlan_scpi": "legacy" if self._is_legacy_wlan_scpi() else "modern",
            "results": results,
        }

    async def _activate_wifi_module(self) -> None:
        outcome = await self.activate_wifi_module_step()
        if not outcome.get("ok"):
            raise RuntimeError("激活 WLAN 模块失败")

    async def apply_wifi_standard(self, standard: str) -> None:
        self._wifi_standard = str(standard or "802.11a").strip()
        cmds = self.render_wifi_standard_commands(self._wifi_standard)
        if not cmds:
            raise RuntimeError(f"未配置 WiFi 标准 {self._wifi_standard} 的 SCPI 模板")
        if not await self._try_write_many(cmds, label="set_standard"):
            raise RuntimeError(f"设置 WiFi 标准 {self._wifi_standard} 失败")

    async def set_wifi_channel(self, channel: int) -> None:
        self._wifi_channel = int(channel)
        if not await self._write_profile("set_channel", channel=int(channel)):
            raise RuntimeError(f"设置 WiFi 信道 {channel} 失败")

    async def set_band(self, band: str, dl_channel: int, ul_channel: int) -> None:
        if self.is_wifi_profile():
            await self.apply_wifi_standard(band)
            await self.set_wifi_channel(int(dl_channel))
            return
        await self.scpi_write(f"CONFigure:LTE:SIGN:CHANnel:DL {dl_channel}")
        await self.scpi_write(f"CONFigure:LTE:SIGN:CHANnel:UL {ul_channel}")

    async def set_cell_power(self, power_dbm: float, *, for_sweep: bool = False) -> None:
        key = "set_cell_power_sweep" if for_sweep and self._profile.get("set_cell_power_sweep") else "set_cell_power"
        cmds = self._render_commands(key, power_dbm=float(power_dbm))
        if not cmds:
            cmds = self._render_commands("set_cell_power", power_dbm=float(power_dbm))
        ok = await self._try_write_many(cmds, label=key)
        if self._lab_trace is not None:
            self._lab_trace.append(
                {
                    "command": f"# BOPower {float(power_dbm):.1f} dBm",
                    "response": "(write ok)" if ok else "(failed)",
                    "ok": ok,
                }
            )
        if not ok:
            raise RuntimeError(f"设置 WLAN BOPower {power_dbm:.1f} dBm 失败")

    async def apply_registration_power(self, power_dbm: float, **_) -> None:
        await self.set_cell_power(float(power_dbm))

    async def start_cell(self) -> None:
        if not await self._write_profile("activate_cell"):
            raise RuntimeError("启动 WLAN SoftAP / Application 失败")

    async def stop_cell(self) -> None:
        await self._write_profile("stop_cell")

    async def enable_wifi_packet_generators(self) -> None:
        """恢复 WLAN Packet Generator PG1~PG3 的 On 状态，保留仪表已有参数。"""
        if not self.is_wifi_profile():
            return
        indexes = self._profile.get("packet_generator_indexes") or []
        for raw_index in indexes:
            index = int(raw_index)
            command_base = f"CONFigure:WLAN:SIGN:PGEN{index}:CONFig"
            try:
                current = (await self.scpi_query(f"{command_base}?") or "").strip()
            except Exception as exc:
                raise RuntimeError(f"读取 Packet Generator PG{index} 配置失败: {exc}") from exc

            parts = [part.strip() for part in current.split(",")]
            if len(parts) < 2:
                raise RuntimeError(
                    f"Packet Generator PG{index} 配置格式无效: {current!r}"
                )
            if parts[0].upper() == "ON":
                logger.info("CMW500 Packet Generator PG%s 已开启: %s", index, current)
                continue

            # CMW 4.x 返回格式：OFF,interval,payload_size,payload_type,TID。
            # 只替换首字段为 ON，保留用户在仪表 GUI 中配置的其余参数。
            enable_command = f"{command_base} ON,{','.join(parts[1:])}"
            try:
                # WLAN Signaling 刚启动时，CMW 4.x 可能暂不响应 SYST:ERR?；
                # 直接回读 PGEN 配置确认，比 _write_checked 的错误队列查询更可靠。
                await self.scpi_write(enable_command)
                await asyncio.sleep(0.1)
                verified = (await self.scpi_query(f"{command_base}?") or "").strip()
            except Exception as exc:
                raise RuntimeError(
                    f"开启 Packet Generator PG{index} 失败: {exc}"
                ) from exc
            if not verified.upper().startswith("ON,"):
                raise RuntimeError(
                    f"Packet Generator PG{index} 未能开启，回读: {verified!r}"
                )
            logger.info("CMW500 Packet Generator PG%s 已恢复开启: %s", index, enable_command)

    async def set_wifi_ap_ssid(self, ssid: str) -> tuple[bool, str | None]:
        token = str(ssid or self._profile.get("wifi_ap_ssid") or "CMW-AP").strip()
        await self._clear_scpi_errors()
        cmds = self._render_profile_commands(
            list(self._profile.get("set_ap_ssid") or []),
            wifi_ap_ssid=token,
        )
        if not cmds:
            return await self._write_checked(
                f'CONFigure:WLAN:SIGN:CONNection:SSID "{token}"',
                label="set_ap_ssid",
            )
        last_detail: str | None = None
        for cmd in cmds:
            success, detail = await self._write_checked(cmd, label="set_ap_ssid")
            if success:
                return True, None
            last_detail = detail
        return False, last_detail

    async def apply_full_setup(self, setup: InstrumentSetup, *, reset: bool = False) -> None:
        if not self.is_wifi_profile():
            await self.set_technology(setup.technology)
            await self.set_band(setup.band, setup.dl_channel, setup.ul_channel)
            if setup.output_level_dbm is not None:
                await self.set_cell_power(float(setup.output_level_dbm))
            return

        if reset:
            await self._write_profile("preset")
            await asyncio.sleep(0.3)
        await self._activate_wifi_module()
        if setup.ext_loss_dl_db is not None or setup.ext_loss_ul_db is not None:
            await self.apply_wifi_ext_loss(
                ext_loss_ul_db=float(setup.ext_loss_ul_db or 0),
                ext_loss_dl_db=float(setup.ext_loss_dl_db or 0),
            )
        await self.apply_wifi_standard_and_pep(
            setup.band,
            expected_pep_dbm=float(self._profile.get("expected_pep_dbm", 30)),
        )
        await self.set_wifi_channel(int(setup.dl_channel))
        if setup.output_level_dbm is not None:
            await self.set_cell_power(float(setup.output_level_dbm))
        await self.set_wifi_ap_ssid(str(self._profile.get("wifi_ap_ssid") or "CMW-AP"))
        # Packet Generator 必须在 WLAN Signaling 尚未启动时配置；启用后 CMW 4.x
        # 可能拒绝 PGEN 配置写入。这里位于线损、标准、信道和 SSID 配置之后。
        await self.enable_wifi_packet_generators()
        await self.start_cell()

    async def wait_for_connection(self, timeout: float = 30.0) -> bool:
        queries = self._render_commands("connection_state_query")
        if not queries:
            return False
        start = time.monotonic()
        while time.monotonic() - start < timeout:
            text = await self._try_query_many(queries)
            if self._is_associated_state(text):
                return True
            await asyncio.sleep(0.5)
        return False

    async def query_association_state(self) -> tuple[str | None, str | None]:
        queries = self._render_commands("connection_state_query")
        text = await self._try_query_many(queries)
        return self._parse_connection_state(text), text

    async def prepare_bler_measurement(self, measurements_per_step: int = 1000, **_) -> None:
        await self._ensure_per_session(measurements_per_step)
        self._bler_session_ready = True

    async def _ensure_per_session(self, measurements_per_step: int) -> None:
        packet_count = int(measurements_per_step)
        if self._per_packet_count == packet_count and self._bler_session_ready:
            return
        cmds = self._render_commands(
            "bler_prepare",
            measurements_per_step=packet_count,
            packet_count=packet_count,
        )
        if not cmds:
            return
        logger.info(
            "CMW500 bler_prepare (%s): %s",
            "legacy" if self._is_legacy_wlan_scpi() else "modern",
            cmds,
        )
        await self._clear_scpi_errors()
        await self._try_write_many(cmds, label="bler_prepare")
        self._per_packet_count = packet_count

    async def _wait_per_ready(self) -> None:
        queries = self._render_commands("per_state_query")
        if not queries:
            return
        tokens = [str(t).upper() for t in (self._profile.get("per_ready_tokens") or ["RDY", "OFF"])]
        timeout_s = float(self._profile.get("per_query_timeout_s", 15.0))
        start = time.monotonic()
        while time.monotonic() - start < timeout_s:
            text = await self._try_query_many(queries)
            state = str(text or "").upper()
            if state and any(token in state for token in tokens):
                if self._lab_trace is not None:
                    self._lab_trace.append(
                        {"command": queries[0], "response": str(text), "ok": True},
                    )
                return
            await asyncio.sleep(0.2)
        logger.warning("CMW500 PER 等待 RDY 超时 (%.1fs)", timeout_s)

    async def read_bler(self, measurements_per_step: int = 100) -> tuple[float, str | None]:
        await self._ensure_per_session(measurements_per_step)
        measure_cmds = self._render_commands(
            "bler_measure",
            measurements_per_step=int(measurements_per_step),
            packet_count=int(measurements_per_step),
        )
        if measure_cmds:
            await self._try_write_many(measure_cmds, label="bler_measure")
        await self._wait_per_ready()
        queries = self._render_commands(
            "bler_query",
            measurements_per_step=int(measurements_per_step),
            packet_count=int(measurements_per_step),
        ) or ["FETCh:WLAN:SIGN:PER?"]
        text = await self._try_query_many(queries)
        self._last_bler_raw = text
        per = self._parse_per_value(text)
        logger.info("CMW500 PER -> %r (per=%.4f)", text, per)
        return per, text

    async def _annotate_wifi_link_state(self, point: dict) -> dict:
        """PER 测点后复核 WiFi 关联；断链则标 link_lost 供 SearchEngine 触发 Recovery。"""
        if not self.is_wifi_profile():
            return point
        parsed, raw = await self.query_association_state()
        associated = self._is_associated_state(raw)
        annotated = {
            **point,
            "registered": associated,
            "parsed_state": parsed,
        }
        if not associated:
            annotated["link_lost"] = True
            annotated["link_abort_reason"] = (
                f"WiFi 关联丢失 STAT={parsed or raw or 'unknown'}"
            )
        return annotated

    async def _measure_point(
        self,
        power_dbm: float,
        measurements_per_step: int,
        settle_s: float,
    ) -> dict:
        await self.set_cell_power(float(power_dbm), for_sweep=True)
        if settle_s > 0:
            await asyncio.sleep(settle_s)
        per, raw = None, None
        reliability = 0.0
        for attempt in range(2):
            per, raw = await self.read_bler(measurements_per_step)
            reliability = self._parse_per_reliability(raw)
            if reliability in {0.0, 0} or attempt == 1:
                break
            logger.warning(
                "CMW500 PER reliability=%s at %.1f dBm, retry",
                reliability,
                power_dbm,
            )
            await asyncio.sleep(0.3)
        point = {
            "power_dbm": round(float(power_dbm), 2),
            "bler": per,
            "subframes": measurements_per_step,
            "raw": raw,
            "per_reliability": reliability,
        }
        return await self._annotate_wifi_link_state(point)

    async def measure_sensitivity(
        self,
        target_bler: float = 0.10,
        start_power: float = -50.0,
        stop_power: float = -85.0,
        step: float = 1.0,
        measurements_per_step: int = 1000,
        debounce_repeat_count: int = 1,
        progress_callback=None,
        on_point_recorded=None,
        before_step=None,
        skip_fine_on_first_fail_no_pass: bool = False,
    ) -> SensitivityResult:
        if not self.is_wifi_profile():
            return await self._measure_sensitivity_lte_legacy(
                target_bler=target_bler,
                start_power=start_power,
                stop_power=stop_power,
                step=step,
                measurements_per_step=measurements_per_step,
                progress_callback=progress_callback,
                on_point_recorded=on_point_recorded,
                before_step=before_step,
            )

        self._lab_trace = []
        instr_floor = float(self._profile.get("olvl_floor_dbm", stop_power))
        floor_dbm = min(float(stop_power), instr_floor)
        coarse_step = float(step or 1.0)
        fine_step = float(self._profile.get("sensitivity_fine_step_db", 0.5))
        max_fine_steps = int(self._profile.get("sensitivity_max_fine_steps", 5))
        repeat_count = max(1, min(3, int(debounce_repeat_count or 1)))
        settle_s = float(self._profile.get("sensitivity_settle_s", 0.5))
        gray_low = float(self._profile.get("bler_gray_low", target_bler * 0.8))
        gray_high = float(self._profile.get("bler_gray_high", target_bler * 1.2))

        async def measure_at(power: float) -> dict:
            if before_step:
                await before_step()
            return await self._measure_point(power, measurements_per_step, settle_s)

        async def measure_debounced(power: float) -> dict:
            if repeat_count <= 1:
                return await measure_at(power)
            if before_step:
                await before_step()
            samples = []
            for _ in range(repeat_count):
                samples.append(await self._measure_point(power, measurements_per_step, settle_s))
            per_values = [item["bler"] for item in samples]
            median = sorted(per_values)[len(per_values) // 2]
            last = samples[-1]
            last["bler"] = median
            return last

        engine = SearchEngine()
        search_result = await engine.search(
            measure_at,
            measure_debounced=measure_debounced,
            pass_condition=lambda b: b < target_bler,
            upper_limit=float(start_power),
            lower_limit=float(floor_dbm),
            config=SearchConfig(
                target_bler=target_bler,
                upper_limit=float(start_power),
                lower_limit=float(floor_dbm),
                coarse_step=coarse_step,
                fine_step=fine_step,
                debounce_repeat_count=repeat_count,
                max_fine_steps=max_fine_steps,
                gray_low=gray_low,
                gray_high=gray_high,
                first_fail_retest=True,
                spike_probe_enabled=bool(self._profile.get("spike_probe_enabled", True)),
                spike_pass_max=float(self._profile.get("spike_pass_max", 0.05)),
                spike_fail_min=float(self._profile.get("spike_fail_min", 0.35)),
                spike_jump_min=float(self._profile.get("spike_jump_min", 0.30)),
                spike_same_power_retries=int(self._profile.get("spike_same_power_retries", 2)),
                skip_fine_on_first_fail_no_pass=skip_fine_on_first_fail_no_pass,
            ),
            progress_callback=progress_callback,
            on_point_recorded=on_point_recorded,
        )
        trace = list(self._lab_trace or [])
        self._lab_trace = None
        return SensitivityResult(
            sensitivity_dbm=search_result.sensitivity,
            target_bler=search_result.target_bler,
            achieved_bler=search_result.bler,
            sweep_data=search_result.sweep_data,
            measurement_time_s=search_result.measurement_time_s,
            scpi_trace=trace,
        )

    async def _measure_sensitivity_lte_legacy(
        self,
        *,
        target_bler: float,
        start_power: float,
        stop_power: float,
        step: float,
        measurements_per_step: int,
        progress_callback=None,
        on_point_recorded=None,
        before_step=None,
    ) -> SensitivityResult:
        """旧 LTE 硬编码扫功率（非 WiFi 页使用）。"""
        sweep_data: list[dict] = []
        t0 = time.monotonic()
        last_bler = 1.0
        power = start_power
        while power >= stop_power:
            if before_step:
                await before_step()
            await self.set_cell_power(power)
            await asyncio.sleep(0.1)
            bler_str = await self.scpi_query(f"FETCh:LTE:SIGN:BLER? {measurements_per_step}")
            bler = self._parse_first_float(bler_str, default=1.0)
            point = {"power_dbm": round(power, 1), "bler": bler, "subframes": measurements_per_step}
            sweep_data.append(point)
            if on_point_recorded:
                on_point_recorded(point)
            if progress_callback:
                progress_callback(power, bler)
            last_bler = bler
            if len(sweep_data) >= 2:
                prev = sweep_data[-2]["bler"]
                if prev <= target_bler < bler:
                    break
            if len(sweep_data) == 1 and bler > target_bler:
                break
            power -= step
        fail_idx = next((i for i, pt in enumerate(sweep_data) if pt["bler"] > target_bler), None)
        if fail_idx is None:
            sensitivity = sweep_data[-1]["power_dbm"] if sweep_data else stop_power
        elif fail_idx == 0:
            sensitivity = sweep_data[0]["power_dbm"]
        else:
            p_good = sweep_data[fail_idx - 1]
            p_fail = sweep_data[fail_idx]
            denom = p_fail["bler"] - p_good["bler"]
            sensitivity = (
                p_good["power_dbm"]
                if abs(denom) < 1e-12
                else p_good["power_dbm"]
                + (target_bler - p_good["bler"]) / denom * (p_fail["power_dbm"] - p_good["power_dbm"])
            )
        return SensitivityResult(
            sensitivity_dbm=round(float(sensitivity), 2),
            target_bler=target_bler,
            achieved_bler=last_bler,
            sweep_data=sweep_data,
            measurement_time_s=time.monotonic() - t0,
        )
