"""Phase3 单信道端到端探底：手机 → 仪表 → SearchEngine → 结果。"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field, fields, replace
from typing import Any

from app.instruments.drivers.callbox.base import SensitivityResult
from app.instruments.setup import InstrumentSetup, build_instrument_setup, build_wifi_instrument_setup
from app.models import SessionLocal
from app.phone.controller import (
    CAMERA_READY_MODULE_IDS,
    PLATFORM_SCREEN_SCENARIO_IDS,
    PhoneController,
    PhoneState,
)
from app.services.lab_run_control import lab_run_control
from app.services.task_persistence import (
    ChannelTaskHandle,
    deserialize_channel_config,
    reopen_channel_task,
    save_run_channel_config,
    start_channel_task,
)
from app.test_engine.recovery import RecoveryContext, RecoveryEngine
from app.test_engine.registration_wait import wait_for_cell_registration
from app.test_engine.search.engine import FirstPointFailError, LinkLostError
from app.test_engine.wifi_association import (
    is_wifi_initial_association_error,
    is_wifi_link_lost_error,
    wifi_associate_dut,
    wifi_wait_association_w10,
)

# GSM：2=Paging, 3=Radio Link Establishing, 6=Termination（待接听）
GSM_PAGING_CALLSTAT = frozenset({2, 3, 6})


def default_link_lost_retries(technology: str | None) -> int:
    """掉链后额外探底次数：LTE 默认 1（共 2 轮、1 次 Recovery），其它制式 3。"""
    return 1 if str(technology or "LTE").upper() == "LTE" else 3


@dataclass
class ChannelRunConfig:
    """单信道探底参数。"""

    instrument_id: str
    band: str
    phone_serial: str = ""
    output_level_dbm: float = -55.0
    ext_loss_ul_db: float = 25.0
    ext_loss_dl_db: float = 25.0
    dl_channel: int | None = None
    ul_channel: int | None = None
    bandwidth_mhz: float | None = None
    target_bler: float = 0.05
    sweep_start_dbm: float = -85.0
    sweep_stop_dbm: float = -120.0
    sweep_step_db: float = 2.0
    measurements_per_step: int = 100
    debounce_repeat_count: int = 3
    wait_registration_s: float = 60.0
    attach_retries: int = 2
    wifi_ap_ssid: str = "CMW-AP"
    wifi_ap_security: str = "open"
    wifi_ap_password: str = ""
    # 持久化 / Task
    persist: bool = True
    scenario: str = "idle"
    is_reference: bool = True
    technology: str = "LTE"
    test_loop_mode: str = "MODE1"
    channel_label: str | None = None
    iteration: int = 0
    test_run_id: str | None = None
    run_notes: str = ""
    finalize_run: bool | None = None  # None=单任务自动收尾；批次复用 test_run_id 时由外层收尾
    resume_task_id: int | None = None  # 续测：复用已有 TaskRecord
    clear_points_on_resume: bool = False
    recovery_profile: str = "default"
    link_lost_retries: int = 1  # LTE 默认；WCDMA/GSM/WiFi 创建时显式设为 3
    # 场景化单信道批次：将 TestConfig 的 phone_state 原样带入执行与续测。
    phone_state: dict[str, Any] = field(default_factory=dict)
    scenario_phone_states: dict[str, dict[str, Any]] = field(default_factory=dict)
    stabilisation_delay_s: float = 3.0
    # 场景批次的后续任务复用已驻网的小区，避免重复 reset / 驻网。
    reuse_registered_cell: bool = False
    # 场景批次预先完成 Start Call；下探后保持 CALLSTATIC=6 供下一场景复用。
    reuse_connected_call: bool = False
    # 同一 Band + Channel 的后续场景可在安全起点保持 OLVL，避免回退到注册功率。
    inter_scenario_olvl_dbm: float | None = None
    # 同信道后续场景：首点失败重试时的起扫功率加码步长（dB）与最大加码次数。
    inter_scenario_start_offset_db: float | None = None
    inter_scenario_start_bump_max: int = 0
    # 矩阵长跑降温（持久化到 channel_config，供续测/日志引用）。
    cooldown_enabled: bool = False
    cooldown_every_channels: int = 10
    cooldown_rest_minutes: float = 5.0
    # WiFi 矩阵：换标准强制手机重连；同标准换信道且仍关联则跳过 W9。
    wifi_skip_phone_connect: bool = False
    wifi_force_phone_reconnect: bool = False
    wifi_channel_prepared: bool = False
    # 首信道 / 恢复：关联等待可长于 wait_registration_s（矩阵首握手 300s）。
    wifi_association_timeout_s: float | None = None


@dataclass
class ChannelRunResult:
    """统一输出（Phase3 关门结构）。"""

    ok: bool
    sensitivity: float | None = None
    bler: float | None = None
    band: str = ""
    dl_channel: int | None = None
    ul_channel: int | None = None
    error: str | None = None
    steps: list[dict[str, Any]] = field(default_factory=list)
    sweep_data: list[dict] = field(default_factory=list)
    measurement_time_s: float = 0.0
    sensitivity_rsrp_report: float | None = None
    phone_registered: bool | None = None
    instrument_registered: bool | None = None
    test_run_id: str | None = None
    task_record_id: int | None = None
    result_id: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "sensitivity": self.sensitivity,
            "bler": self.bler,
            "band": self.band,
            "dl_channel": self.dl_channel,
            "ul_channel": self.ul_channel,
            "error": self.error,
            "steps": self.steps,
            "measurement_time_s": round(self.measurement_time_s, 1),
            "sensitivity_rsrp_report": self.sensitivity_rsrp_report,
            "phone_registered": self.phone_registered,
            "instrument_registered": self.instrument_registered,
            "test_run_id": self.test_run_id,
            "task_record_id": self.task_record_id,
            "result_id": self.result_id,
        }


class SingleChannelRunner:
    """单信道全自动探底编排器。"""

    def _log_step(self, steps: list[dict], name: str, ok: bool, **extra) -> None:
        steps.append({"step": name, "ok": ok, **extra})

    @staticmethod
    def _step_payload(*parts: dict[str, Any] | None) -> dict[str, Any]:
        """合并 step 附加字段，后出现的键覆盖先前的同名键。"""
        merged: dict[str, Any] = {}
        for part in parts:
            if part:
                merged.update(part)
        return merged

    @staticmethod
    def _tech(cfg: ChannelRunConfig) -> str:
        return str(getattr(cfg, "technology", "LTE") or "LTE").strip().upper()

    def _connected_codes(self, inst, cfg: ChannelRunConfig) -> set[int]:
        """业务已接通判定码：LTE=Communication(6)；WCDMA=Loop Mode；GSM=Communication(7)。"""
        tech = self._tech(cfg)
        if tech == "WCDMA":
            mode = str(getattr(cfg, "test_loop_mode", None) or "MODE1")
            if hasattr(inst, "_loop_mode_callstat_codes"):
                return set(inst._loop_mode_callstat_codes(mode))
            return {7, 8, 9}
        if tech == "GSM":
            if hasattr(inst, "_connected_callstat_codes"):
                return set(inst._connected_callstat_codes())
            return {7}
        return {6}

    def _is_registered_idle(self, inst, cfg: ChannelRunConfig, code: int | None) -> bool:
        """已驻网 Idle（可起呼）：LTE/WCDMA≈2；GSM Idle=1。Connected 也算已注册但不走本分支。"""
        if code is None:
            return False
        if hasattr(inst, "_is_registered_callstat"):
            return bool(inst._is_registered_callstat(code))
        return int(code) == 2

    def _is_connected_callstat(self, inst, cfg: ChannelRunConfig, code: int | None) -> bool:
        if code is None:
            return False
        try:
            return int(code) in self._connected_codes(inst, cfg)
        except (TypeError, ValueError):
            return False

    async def _restore_cell_power_safe(
        self,
        inst,
        cfg: ChannelRunConfig,
        *,
        registration: bool = False,
    ) -> None:
        """恢复 OLVL。registration=True 时强制回到注网功率（重连/重驻网）。"""
        if not hasattr(inst, "set_cell_power"):
            return
        if registration:
            power_dbm = float(cfg.output_level_dbm)
        else:
            power_dbm = (
                float(cfg.inter_scenario_olvl_dbm)
                if cfg.inter_scenario_olvl_dbm is not None
                else float(cfg.output_level_dbm)
            )
        if self._tech(cfg) == "GSM":
            await inst.set_cell_power(power_dbm, for_sweep=not registration)
            return
        if hasattr(inst, "apply_registration_power") and (
            registration or self._tech(cfg) == "WCDMA"
        ):
            await inst.apply_registration_power(
                power_dbm,
                ber_limit_pct=round(float(cfg.target_bler) * 100.0, 4),
            )
            return
        await inst.set_cell_power(power_dbm, for_sweep=not registration)

    def _build_setup(self, cfg: ChannelRunConfig) -> InstrumentSetup:
        tech = self._tech(cfg)
        tc: dict[str, Any] = {
            "technology": tech,
            "output_level_dbm": cfg.output_level_dbm,
            "ext_loss": {"ul_db": cfg.ext_loss_ul_db, "dl_db": cfg.ext_loss_dl_db},
        }
        if cfg.dl_channel is not None:
            tc["dl_channel"] = int(cfg.dl_channel)
        if cfg.ul_channel is not None:
            tc["ul_channel"] = int(cfg.ul_channel)
        if cfg.bandwidth_mhz is not None:
            tc["bandwidth_mhz"] = float(cfg.bandwidth_mhz)
        elif tech == "WCDMA":
            tc["bandwidth_mhz"] = 5.0
        if tech == "WIFI":
            ch = int(cfg.dl_channel or cfg.ul_channel or 36)
            return build_wifi_instrument_setup(cfg.instrument_id, cfg.band, ch, tc)
        if tech == "WCDMA":
            # 对齐分步 W6：BER_LIMIT 单位 %（target_ber 0.001 → 0.1）
            tc["ber_limit_pct"] = round(float(cfg.target_bler) * 100.0, 4)
            tc["test_loop_mode"] = str(getattr(cfg, "test_loop_mode", None) or "MODE1")
        return build_instrument_setup(cfg.instrument_id, cfg.band, tc)

    async def _run_recovery(
        self,
        phone: PhoneController | None,
        inst,
        cfg: ChannelRunConfig,
        *,
        failure_type: str,
        attempt: int,
        persist: ChannelTaskHandle | None,
    ) -> dict:
        recovery = RecoveryEngine(profile=cfg.recovery_profile)
        summary = await recovery.execute(
            phone=phone,
            callbox=inst,
            ctx=RecoveryContext(
                failure_type=failure_type,
                attempt_index=attempt,
                band_name=cfg.band,
                scenario_name=cfg.scenario,
                iteration=cfg.iteration,
            ),
        )
        if persist:
            persist.log_event(
                "recovery",
                f"Recovery L{summary['level']}: {', '.join(summary.get('actions') or [])}",
                level="warning",
                payload=summary,
            )
        return summary

    async def _attach(
        self,
        inst,
        setup: InstrumentSetup,
        phone: PhoneController | None,
        cfg: ChannelRunConfig,
        steps: list[dict],
        persist: ChannelTaskHandle | None = None,
    ) -> None:
        retries = max(0, int(cfg.attach_retries))
        last_err = "驻网失败"
        for attempt in range(retries + 1):
            reuse_registration = cfg.reuse_registered_cell and attempt == 0
            if reuse_registration and hasattr(inst, "set_cell_power"):
                # 上一场景探底可能已把 OLVL 拉很低；重驻网必须回到注网功率。
                await self._restore_cell_power_safe(inst, cfg, registration=True)
                self._log_step(
                    steps,
                    "restore_registration_power",
                    True,
                    output_level_dbm=cfg.output_level_dbm,
                    olvl_only=(self._tech(cfg) == "GSM"),
                )
            elif hasattr(inst, "apply_full_setup"):
                # 仅首次或已确认掉网后的重试才重置小区。
                await inst.apply_full_setup(setup, reset=True)
            reg_log = None
            if persist:
                reg_log = lambda msg, payload, level="info": persist.log_event(
                    "instrument", msg, level=level, payload=payload
                )
            attached, reg_state = await wait_for_cell_registration(
                inst,
                phone,
                timeout_s=cfg.wait_registration_s,
                require_phone=False,
                band=cfg.band,
                dl_channel=cfg.dl_channel,
                ul_channel=cfg.ul_channel,
                log=reg_log,
                test_run_id=cfg.test_run_id,
            )
            if not attached and phone is not None:
                await phone.recover_network_registration()
                attached, reg_state = await wait_for_cell_registration(
                    inst,
                    phone,
                    timeout_s=cfg.wait_registration_s,
                    require_phone=False,
                    band=cfg.band,
                    dl_channel=cfg.dl_channel,
                    ul_channel=cfg.ul_channel,
                    log=reg_log,
                    test_run_id=cfg.test_run_id,
                )
            static = reg_state.get("callstatic")
            if static is None and hasattr(inst, "query_callstatic"):
                static, _ = await inst.query_callstatic()
            if attached and self._is_registered_idle(inst, cfg, static):
                self._log_step(
                    steps,
                    "attach",
                    True,
                    attempt=attempt + 1,
                    callstatic=static,
                )
                return
            last_err = f"驻网失败 CALLSTATIC={static}（尝试 {attempt + 1}/{retries + 1}）"
            if attempt < retries:
                phone_ok = True
                if phone is not None:
                    try:
                        phone_ok = await phone.is_network_registered()
                    except Exception:
                        phone_ok = False
                if not attached and not phone_ok:
                    ftype = "attach_fail_both"
                elif not attached:
                    ftype = "attach_fail_instrument"
                else:
                    ftype = "attach_fail_phone"
                await self._restore_cell_power_safe(inst, cfg, registration=True)
                rec = await self._run_recovery(phone, inst, cfg, failure_type=ftype, attempt=attempt, persist=persist)
                self._log_step(steps, "attach_recovery", True, level=rec.get("level"), actions=rec.get("actions"))
            await asyncio.sleep(2.0)
        self._log_step(steps, "attach", False, error=last_err)
        raise RuntimeError(last_err)

    async def _gsm_pending_incoming(
        self,
        inst,
        phone: PhoneController | None,
        cfg: ChannelRunConfig,
    ) -> tuple[bool, int | None, str | None]:
        """GSM：仪表已在 Paging/Establishing/Termination 时视为已有来电，可直接接听。

        不能仅凭手机 ringing/active 判定——换信道前 end_call 后手机态可能残留，
        若此时跳过 CALLSA，小区不会再次寻呼手机。
        """
        callstat: int | None = None
        if hasattr(inst, "query_callstat"):
            callstat, _ = await inst.query_callstat()
        phone_state: str | None = None
        if phone is not None:
            try:
                phone_state = await phone.get_voice_call_state()
            except Exception:
                phone_state = "unknown"
        if self._is_connected_callstat(inst, cfg, callstat):
            return False, callstat, phone_state
        if callstat is not None and callstat in GSM_PAGING_CALLSTAT:
            return True, callstat, phone_state
        return False, callstat, phone_state

    async def _try_gsm_answer_pending_call(
        self,
        inst,
        cfg: ChannelRunConfig,
        phone: PhoneController | None,
        steps: list[dict],
        *,
        callstat_hint: int | None = None,
        timeout_s: float = 45.0,
    ) -> tuple[bool, int | None, list[str]]:
        """GSM：不重发 CALLSA / 不重走驻网，直接接听已有来电至 Communication。"""
        connected_codes = self._connected_codes(inst, cfg)
        static = callstat_hint
        if static is None and hasattr(inst, "query_callstat"):
            static, _ = await inst.query_callstat()
        if self._is_connected_callstat(inst, cfg, static):
            self._log_step(
                steps,
                "gsm_answer_pending",
                True,
                callstatic=static,
                action="already_connected",
                technology="GSM",
            )
            if hasattr(inst, "start_bler_continuous"):
                try:
                    await inst.start_bler_continuous()
                    self._log_step(steps, "ber_cont_post_call", True, technology="GSM")
                except Exception:
                    pass
            return True, static, []

        static, answer_actions = await self._answer_gsm_to_communication(
            inst,
            phone,
            connected_codes,
            timeout_s=timeout_s,
        )
        connected = self._is_connected_callstat(inst, cfg, static)
        self._log_step(
            steps,
            "gsm_answer_pending",
            connected,
            callstatic=static,
            answer_actions=answer_actions or None,
            technology="GSM",
        )
        if connected and hasattr(inst, "start_bler_continuous"):
            try:
                await inst.start_bler_continuous()
                self._log_step(steps, "ber_cont_post_call", True, technology="GSM")
            except Exception as exc:
                self._log_step(
                    steps,
                    "ber_cont_post_call",
                    False,
                    error=str(exc),
                    technology="GSM",
                )
        return connected, static, answer_actions

    async def _answer_gsm_to_communication(
        self,
        inst,
        phone: PhoneController | None,
        connected_codes: set[int],
        *,
        timeout_s: float = 45.0,
    ) -> tuple[int | None, list[str]]:
        """GSM：CALLSA 后并行 ADB 接听，等到 CALLSTAT=Communication(7)。复用 G11 策略。"""
        paging_codes = GSM_PAGING_CALLSTAT
        answer_actions: list[str] = []
        answer_round = 0
        saw_paging = False
        last_code: int | None = None
        deadline = time.monotonic() + max(float(timeout_s), 20.0)

        while time.monotonic() < deadline:
            if hasattr(inst, "query_callstat"):
                last_code, _ = await inst.query_callstat()
            if last_code in connected_codes:
                # 与分步 G12 一致：首次 Communication 后先确认业务态稳定，
                # 再让调用方开 Continuous。避免刚接通便扰动 GSM TCH。
                stable_required = 3
                stable_codes = [last_code]
                while (
                    len(stable_codes) < stable_required
                    and time.monotonic() < deadline
                ):
                    await asyncio.sleep(1.0)
                    if hasattr(inst, "query_callstat"):
                        last_code, _ = await inst.query_callstat()
                    stable_codes.append(last_code)
                    if last_code not in connected_codes:
                        break
                if last_code not in connected_codes:
                    await asyncio.sleep(0.5)
                    continue
                # 人工流程在接听稳定后才按 Continuous；保留同样的静置窗口。
                await asyncio.sleep(3.0)
                if hasattr(inst, "query_callstat"):
                    last_code, _ = await inst.query_callstat()
                if last_code in connected_codes:
                    answer_actions.append(
                        "communication_stable="
                        + ",".join(str(code) for code in stable_codes)
                    )
                    return last_code, answer_actions
                await asyncio.sleep(0.5)
                continue
            if last_code in paging_codes:
                saw_paging = True

            phone_state = None
            if phone is not None:
                try:
                    phone_state = await phone.get_voice_call_state()
                except Exception:
                    phone_state = "unknown"
                # GSM 单次来电只发送一个自动接听动作。ADB 短暂 offline 时
                # phone_state 会是 unknown；不得因为 saw_paging 而反复触发接听。
                should_answer = answer_round == 0 and (
                    phone_state in {"ringing", "unknown"}
                    or saw_paging
                    or (last_code is not None and last_code in paging_codes)
                )
                if phone_state != "active" and should_answer:
                    answer_round += 1
                    try:
                        batch = await phone.answer_incoming_call_once(wake=(answer_round == 1))
                        answer_actions.extend(f"{a}#{answer_round}" for a in batch)
                    except Exception:
                        pass
            await asyncio.sleep(0.5)
        return last_code, answer_actions

    async def _start_measurement_call(
        self,
        inst,
        cfg: ChannelRunConfig,
        steps: list[dict],
        phone: PhoneController | None = None,
        persist: ChannelTaskHandle | None = None,
        *,
        prepare_bler: bool = False,
        allow_gsm_answer_existing: bool = False,
    ) -> None:
        retries = max(0, int(cfg.attach_retries))
        last_err = "Start Call 失败"
        tech = self._tech(cfg)
        is_loop_rat = tech in {"WCDMA", "GSM"}
        connected_codes = self._connected_codes(inst, cfg)
        for attempt in range(retries + 1):
            if hasattr(inst, "_bler_session_ready"):
                inst._bler_session_ready = False
            if hasattr(inst, "_gsm_cont_started"):
                inst._gsm_cont_started = False
            if hasattr(inst, "refresh_call_status"):
                await inst.refresh_call_status()
            # WCDMA/GSM：环回须在 Idle 设置，再 Start Call
            if is_loop_rat and hasattr(inst, "enter_loopback"):
                # 若已接通则先回 Idle
                if hasattr(inst, "query_callstat"):
                    code, _ = await inst.query_callstat()
                    # GSM Idle=1；LTE/WCDMA Idle Regist≈2。业务态需先挂断。
                    idle_ok = {0, 1, None} if tech == "GSM" else {0, 1, 2, None}
                    if code is not None and code not in idle_ok:
                        if hasattr(inst, "_write_profile"):
                            await inst._write_profile("end_call")
                        await asyncio.sleep(2.0)
                mode = str(getattr(cfg, "test_loop_mode", None) or "MODE1")
                await inst.enter_loopback(mode)
                self._log_step(steps, "enter_loopback", True, test_loop_mode=mode, technology=tech)
            # GSM：BER 测项在 Idle 配完再起呼（对齐分步 G10，不含 CONTS）；
            # CONTS 须在 Communication 后再发，见 start_bler_continuous。
            if tech == "GSM" and hasattr(inst, "prepare_bler_measurement"):
                await inst.prepare_bler_measurement(
                    cfg.measurements_per_step,
                    ber_limit_pct=round(float(cfg.target_bler) * 100.0, 4),
                )
                self._log_step(steps, "ber_prepare_idle", True, technology=tech)
            gsm_pending = False
            if tech == "GSM" and phone is not None and allow_gsm_answer_existing:
                gsm_pending, _, _ = await self._gsm_pending_incoming(inst, phone, cfg)
            if hasattr(inst, "start_call"):
                if gsm_pending:
                    self._log_step(
                        steps,
                        "start_call",
                        True,
                        action="skipped_existing_incoming",
                        technology=tech,
                    )
                else:
                    await inst.start_call()

            static = None
            answer_actions: list[str] = []
            if tech == "GSM":
                # GSM：CALLSA 后需 ADB 接听至 Communication=7
                await asyncio.sleep(0.5)
                static, answer_actions = await self._answer_gsm_to_communication(
                    inst, phone, connected_codes, timeout_s=45.0
                )
            elif tech == "WCDMA":
                # WCDMA：TESTMODE MODE1 后起呼，等 CALLSTAT=Loop Mode，不需 ADB 接听
                await asyncio.sleep(1.0)
                deadline = time.monotonic() + 45.0
                while time.monotonic() < deadline:
                    if hasattr(inst, "query_callstat"):
                        dynamic, _ = await inst.query_callstat()
                        if dynamic in connected_codes:
                            static = dynamic
                            break
                    await asyncio.sleep(1.0)
            else:
                if hasattr(inst, "wait_for_connected"):
                    await inst.wait_for_connected(30.0)
                if hasattr(inst, "query_callstat"):
                    static, _ = await inst.query_callstat()
                elif hasattr(inst, "query_callstatic"):
                    static, _ = await inst.query_callstatic()

            if static in connected_codes:
                self._log_step(
                    steps,
                    "start_call",
                    True,
                    callstatic=static,
                    attempt=attempt + 1,
                    answer_actions=answer_actions or None,
                    technology=tech,
                )
                if tech == "GSM" and hasattr(inst, "start_bler_continuous"):
                    await inst.start_bler_continuous()
                    self._log_step(steps, "ber_cont_post_call", True, technology=tech)
                if prepare_bler and hasattr(inst, "prepare_bler_measurement"):
                    await inst.prepare_bler_measurement(cfg.measurements_per_step)
                    self._log_step(steps, "bler_prepare", True)
                return

            target_name = "Communication" if tech == "GSM" else ("Loop Mode" if tech == "WCDMA" else "Connected")
            last_err = f"Start Call 未进入 {target_name}，CALLSTAT={static}"
            if attempt < retries:
                await self._restore_cell_power_safe(inst, cfg, registration=True)
                rec = await self._run_recovery(
                    phone,
                    inst,
                    cfg,
                    failure_type="measurement_fail",
                    attempt=attempt,
                    persist=persist,
                )
                self._log_step(steps, "start_call_recovery", True, level=rec.get("level"), actions=rec.get("actions"))
            await asyncio.sleep(2.0)
        self._log_step(steps, "start_call", False, callstatic=static, error=last_err)
        raise RuntimeError(last_err)

    async def _prepare_bler_measurement(
        self,
        inst,
        cfg: ChannelRunConfig,
        steps: list[dict],
    ) -> None:
        """业务接通后准备灵敏度测量（LTE: BLER；WCDMA/GSM: BER）。"""
        if not hasattr(inst, "prepare_bler_measurement"):
            return
        if hasattr(inst, "_bler_session_ready"):
            inst._bler_session_ready = False
        tech = self._tech(cfg)
        if tech == "WCDMA":
            await inst.prepare_bler_measurement(
                cfg.measurements_per_step,
                test_loop_mode=str(getattr(cfg, "test_loop_mode", None) or "MODE1"),
                ber_limit_pct=round(float(cfg.target_bler) * 100.0, 4),
            )
        elif tech == "GSM":
            await inst.prepare_bler_measurement(
                cfg.measurements_per_step,
                ber_limit_pct=round(float(cfg.target_bler) * 100.0, 4),
            )
            # 接通后 prepare 若把上行打崩，立刻失败走 Recovery，避免空转等窗。
            if hasattr(inst, "query_callstat"):
                code, _ = await inst.query_callstat()
                if not self._is_connected_callstat(inst, cfg, code):
                    raise RuntimeError(
                        f"GSM BER 准备后呼叫已断开 CALLSTAT={code}（下探前）；"
                        "请检查通话中是否被 MSPWR/ILVL/LOOPBACK/CONTS 扰动"
                    )
        else:
            await inst.prepare_bler_measurement(cfg.measurements_per_step)
        self._log_step(steps, "bler_prepare", True, technology=tech)

    async def _ensure_reuse_connected_call(
        self,
        inst,
        setup: InstrumentSetup,
        phone: PhoneController | None,
        cfg: ChannelRunConfig,
        steps: list[dict],
        persist: ChannelTaskHandle | None = None,
    ) -> None:
        """场景复用业务连接：若上一场景探底/切场景后掉到 Idle，自动回 OLVL 并重进 Connected。"""
        if hasattr(inst, "set_cell_power"):
            await self._restore_cell_power_safe(inst, cfg, registration=True)
            self._log_step(
                steps,
                "restore_registration_power",
                True,
                output_level_dbm=cfg.output_level_dbm,
                olvl_only=(self._tech(cfg) == "GSM"),
            )

        static = None
        if hasattr(inst, "query_callstatic"):
            static, _ = await inst.query_callstatic()
        if self._is_connected_callstat(inst, cfg, static):
            self._log_step(steps, "reuse_connected_call", True, callstatic=static)
            return

        if self._is_registered_idle(inst, cfg, static) and not self._is_connected_callstat(
            inst, cfg, static
        ):
            self._log_step(
                steps,
                "reuse_connected_call_reenter",
                True,
                callstatic=static,
                action="start_call_only",
            )
            await self._start_measurement_call(
                inst, cfg, steps, phone, persist, allow_gsm_answer_existing=True
            )
            return

        # 0/1/None/其它：软重配当前信道后重驻网再 Start Call（不做 PRESET）。
        self._log_step(
            steps,
            "reuse_connected_call_reenter",
            True,
            callstatic=static,
            action="reregister_and_start_call",
        )
        if hasattr(inst, "set_band"):
            await inst.set_band(setup.band, int(setup.dl_channel), int(setup.ul_channel))
        if hasattr(inst, "set_bandwidth") and setup.bandwidth_mhz:
            await inst.set_bandwidth(float(setup.bandwidth_mhz))
        if hasattr(inst, "set_cell_power"):
            await self._restore_cell_power_safe(inst, cfg, registration=True)
        if self._tech(cfg) == "GSM" and phone is not None:
            has_pending, pending_callstat, _ = await self._gsm_pending_incoming(
                inst, phone, cfg
            )
            if has_pending:
                connected, answered_stat, _ = await self._try_gsm_answer_pending_call(
                    inst,
                    cfg,
                    phone,
                    steps,
                    callstat_hint=pending_callstat or static,
                )
                if connected:
                    self._log_step(
                        steps,
                        "reuse_connected_call",
                        True,
                        callstatic=answered_stat,
                        action="gsm_answer_pending",
                    )
                    return
        if hasattr(inst, "start_cell"):
            await inst.start_cell()
            await asyncio.sleep(2.0)

        # 临时关闭 reuse_registered_cell，避免 _attach 只回 OLVL 就返回。
        attach_cfg = replace(cfg, reuse_registered_cell=False)
        reg_log = None
        if persist:
            reg_log = lambda msg, payload, level="info": persist.log_event(
                "instrument", msg, level=level, payload=payload
            )
        retries = max(0, int(cfg.attach_retries))
        last_err = f"复用连接重驻网失败 CALLSTATIC={static}"
        for attempt in range(retries + 1):
            attached, reg_state = await wait_for_cell_registration(
                inst,
                phone,
                timeout_s=cfg.wait_registration_s,
                require_phone=False,
                band=cfg.band,
                dl_channel=cfg.dl_channel,
                ul_channel=cfg.ul_channel,
                log=reg_log,
                test_run_id=cfg.test_run_id,
            )
            static = reg_state.get("callstatic")
            if static is None and hasattr(inst, "query_callstatic"):
                static, _ = await inst.query_callstatic()
            if self._is_connected_callstat(inst, cfg, static):
                self._log_step(
                    steps,
                    "reuse_connected_call",
                    True,
                    callstatic=static,
                    attempt=attempt + 1,
                )
                return
            if attached and self._is_registered_idle(inst, cfg, static):
                await self._start_measurement_call(
                    inst, cfg, steps, phone, persist, allow_gsm_answer_existing=True
                )
                return
            if not attached and phone is not None:
                await phone.recover_network_registration()
            last_err = f"复用连接重驻网失败 CALLSTATIC={static}（尝试 {attempt + 1}/{retries + 1}）"
            if attempt < retries:
                await self._restore_cell_power_safe(inst, cfg, registration=True)
                await self._run_recovery(
                    phone,
                    inst,
                    attach_cfg,
                    failure_type="call_drop",
                    attempt=attempt,
                    persist=persist,
                )
            await asyncio.sleep(2.0)
        self._log_step(steps, "reuse_connected_call", False, error=last_err)
        raise RuntimeError(last_err)

    @staticmethod
    def _is_link_lost_error(exc: BaseException) -> bool:
        if isinstance(exc, LinkLostError):
            return True
        msg = str(exc)
        return "链路失效" in msg or "link_lost" in msg.lower()

    async def _measure_sensitivity(
        self,
        inst,
        cfg: ChannelRunConfig,
        steps: list[dict],
        phone: PhoneController | None,
        persist: ChannelTaskHandle | None,
    ) -> SensitivityResult:
        """探底；掉链时走 Recovery 并整轮重测（LTE 默认 2 轮，其它制式 4 轮）。"""
        if not hasattr(inst, "measure_sensitivity"):
            raise RuntimeError("仪表不支持 measure_sensitivity")

        retries = max(0, int(cfg.link_lost_retries))
        last_err: BaseException | None = None
        base_start_dbm = float(cfg.sweep_start_dbm)
        offset_db = float(cfg.inter_scenario_start_offset_db or 0)
        bump_cfg_max = max(0, int(cfg.inter_scenario_start_bump_max or 0))
        can_bump = (
            offset_db > 0
            and bump_cfg_max > 0
            and cfg.inter_scenario_olvl_dbm is not None
        )
        bump_max = max(3, bump_cfg_max) if can_bump else 0
        bump_count = 0
        attempt = 0

        while attempt <= retries:
            bumped_start = base_start_dbm
            if can_bump and bump_count > 0:
                bumped_start = min(
                    float(cfg.output_level_dbm),
                    base_start_dbm + bump_count * offset_db,
                )
            run_cfg = (
                replace(
                    cfg,
                    sweep_start_dbm=bumped_start,
                    inter_scenario_olvl_dbm=bumped_start,
                )
                if bumped_start > base_start_dbm
                else cfg
            )
            if can_bump and bump_count > 0 and bumped_start > base_start_dbm:
                self._log_step(
                    steps,
                    "search_start_power_bumped",
                    True,
                    bump_count=bump_count,
                    base_start_dbm=base_start_dbm,
                    start_power_dbm=bumped_start,
                    offset_db=offset_db,
                )
                if persist:
                    persist.log_event(
                        "system",
                        "search_start_power_bumped",
                        payload={
                            "bump_count": bump_count,
                            "base_start_dbm": base_start_dbm,
                            "start_power_dbm": bumped_start,
                            "offset_db": offset_db,
                        },
                    )

            on_point = persist.record_point if persist else None

            async def before_step() -> None:
                await lab_run_control.checkpoint(cfg.test_run_id)

            try:
                return await inst.measure_sensitivity(
                    target_bler=run_cfg.target_bler,
                    start_power=run_cfg.sweep_start_dbm,
                    stop_power=run_cfg.sweep_stop_dbm,
                    step=run_cfg.sweep_step_db,
                    measurements_per_step=run_cfg.measurements_per_step,
                    debounce_repeat_count=run_cfg.debounce_repeat_count,
                    on_point_recorded=on_point,
                    before_step=before_step if cfg.test_run_id else None,
                    skip_fine_on_first_fail_no_pass=can_bump,
                )
            except asyncio.CancelledError:
                raise
            except FirstPointFailError as exc:
                last_err = exc
                self._log_step(
                    steps,
                    "search_first_point_fail",
                    False,
                    bump_count=bump_count,
                    error=str(exc),
                )
                if persist:
                    persist.log_event(
                        "system",
                        "search_first_point_fail",
                        level="warning",
                        payload={
                            "bump_count": bump_count,
                            "fail_power_dbm": (exc.fail_point or {}).get("power_dbm"),
                            "fail_bler": (exc.fail_point or {}).get("bler"),
                        },
                    )
                if can_bump and bump_count < bump_max:
                    bump_count += 1
                    if persist:
                        persist.clear_search_points()
                        persist.log_event(
                            "system",
                            "search_first_point_fail_bump",
                            payload={
                                "bump_count": bump_count,
                                "offset_db": offset_db,
                                "next_start_dbm": min(
                                    float(cfg.output_level_dbm),
                                    base_start_dbm + bump_count * offset_db,
                                ),
                            },
                        )
                    if hasattr(inst, "set_cell_power"):
                        next_start = min(
                            float(cfg.output_level_dbm),
                            base_start_dbm + bump_count * offset_db,
                        )
                        bump_cfg = replace(
                            cfg,
                            sweep_start_dbm=next_start,
                            inter_scenario_olvl_dbm=next_start,
                        )
                        await self._restore_cell_power_safe(inst, bump_cfg)
                    continue
                raise RuntimeError(str(exc)) from exc
            except Exception as exc:
                if not self._is_link_lost_error(exc):
                    if persist and "超时" in str(exc):
                        persist.log_event(
                            "instrument",
                            str(exc),
                            level="error",
                            payload={"failure_type": "instrument_timeout"},
                        )
                    raise
                last_err = exc
                self._log_step(
                    steps,
                    "search_link_lost",
                    False,
                    attempt=attempt + 1,
                    error=str(exc),
                )
                if persist:
                    persist.log_event(
                        "recovery",
                        str(exc),
                        level="warning",
                        payload={"failure_type": "link_lost", "attempt": attempt},
                    )
                if attempt >= retries:
                    raise
                attempt += 1
                if persist:
                    persist.clear_search_points()
                    persist.log_event(
                        "system",
                        "search_retry_after_link_lost",
                        payload={"attempt": attempt + 1, "max_attempts": retries + 1},
                    )
                if hasattr(inst, "set_cell_power"):
                    await self._restore_cell_power_safe(inst, cfg, registration=True)
                rec = await self._run_recovery(
                    phone,
                    inst,
                    cfg,
                    failure_type="call_drop",
                    attempt=attempt - 1,
                    persist=persist,
                )
                self._log_step(
                    steps,
                    "search_link_lost_recovery",
                    True,
                    level=rec.get("level"),
                    actions=rec.get("actions"),
                )
                if self._tech(cfg) == "WIFI":
                    setup = self._build_setup(run_cfg)
                    assoc_timeout = float(
                        run_cfg.wifi_association_timeout_s or run_cfg.wait_registration_s
                    )
                    ap_ssid = str(
                        run_cfg.wifi_ap_ssid
                        or getattr(inst, "_profile", {}).get("wifi_ap_ssid")
                        or "CMW-AP"
                    )
                    ap_sec = str(
                        run_cfg.wifi_ap_security
                        or getattr(inst, "_profile", {}).get("wifi_ap_security")
                        or "open"
                    )
                    ap_pwd = str(
                        run_cfg.wifi_ap_password
                        or getattr(inst, "_profile", {}).get("wifi_ap_password")
                        or ""
                    )
                    assoc_ok, _ = await self._ensure_wifi_association(
                        inst,
                        phone,
                        run_cfg,
                        setup,
                        steps,
                        ap_ssid=ap_ssid,
                        ap_sec=ap_sec,
                        ap_pwd=ap_pwd,
                        timeout_s=assoc_timeout,
                        skip_phone_connect=False,
                        label="search_recovery",
                    )
                    if not assoc_ok:
                        raise RuntimeError("WiFi 关联超时：请确认 DUT 已连接 CMW500 SoftAP")
                    if phone is not None:
                        await lab_run_control.checkpoint(cfg.test_run_id)
                        await self._apply_phone_scenario(
                            phone,
                            run_cfg,
                            steps,
                            persist,
                            verify_before_sweep=True,
                        )
                        await self._ensure_wifi_association_after_scenario(
                            inst,
                            phone,
                            run_cfg,
                            setup,
                            steps,
                            ap_ssid=ap_ssid,
                            ap_sec=ap_sec,
                            ap_pwd=ap_pwd,
                            timeout_s=assoc_timeout,
                        )
                    await self._prepare_bler_measurement(inst, run_cfg, steps)
                else:
                    await self._start_measurement_call(inst, cfg, steps, phone, persist)
                    # GSM prepare 已在 Idle 完成；其它制式仍在接通后准备
                    if self._tech(cfg) != "GSM":
                        await self._prepare_bler_measurement(inst, cfg, steps)

        raise RuntimeError(str(last_err or "探底失败"))

    async def _teardown(self, inst, cfg: ChannelRunConfig, steps: list[dict]) -> None:
        if cfg.test_run_id and lab_run_control.is_stop_requested(cfg.test_run_id):
            self._log_step(
                steps,
                "teardown",
                True,
                skipped=True,
                reason="user_stop",
            )
            return
        try:
            if hasattr(inst, "set_cell_power"):
                await self._restore_cell_power_safe(inst, cfg)
            if cfg.reuse_connected_call:
                self._log_step(
                    steps,
                    "teardown",
                    True,
                    output_level_dbm=(
                        cfg.inter_scenario_olvl_dbm
                        if cfg.inter_scenario_olvl_dbm is not None
                        else cfg.output_level_dbm
                    ),
                    keep_connected=True,
                )
                return
            if hasattr(inst, "end_call"):
                await inst.end_call()
            if hasattr(inst, "teardown_round"):
                await inst.teardown_round()
            self._log_step(
                steps,
                "teardown",
                True,
                output_level_dbm=cfg.output_level_dbm,
                keep_registered=True,
            )
        except Exception as exc:
            self._log_step(steps, "teardown", False, error=str(exc))

    def _build_phone_state(self, cfg: ChannelRunConfig) -> tuple[dict[str, Any], PhoneState]:
        raw_phone_state = cfg.phone_state or {"screen": "off", "camera": "off"}
        valid_phone_fields = {item.name for item in fields(PhoneState)}
        phone_state = PhoneState(
            **{
                key: value
                for key, value in raw_phone_state.items()
                if key in valid_phone_fields
            }
        )
        return raw_phone_state, phone_state

    async def _verify_phone_scenario_ready(
        self,
        phone: PhoneController,
        cfg: ChannelRunConfig,
        raw_phone_state: dict[str, Any],
        phone_state: PhoneState,
        steps: list[dict],
    ) -> None:
        """下探前确认场景已切换到位（屏幕 / APK 模块就绪）。"""
        expected_screen = raw_phone_state.get("screen")
        if expected_screen in {"on", "off"} and hasattr(phone, "is_screen_on"):
            screen_on = await phone.is_screen_on()
            screen_matches = screen_on == (expected_screen == "on")
            self._log_step(
                steps,
                "phone_scenario_check",
                True,
                screen=expected_screen,
                screen_on=screen_on,
                matched=screen_matches,
            )
            if not screen_matches:
                raise RuntimeError(f"场景切换校验失败：屏幕未处于 {expected_screen} 状态")

        expected_module = phone._resolve_module(phone_state)
        if (
            expected_module
            and expected_module not in PLATFORM_SCREEN_SCENARIO_IDS
            and expected_module in CAMERA_READY_MODULE_IDS
        ):
            await phone.wait_for_module_ready(expected_module, timeout_s=15.0)
            self._log_step(
                steps,
                "phone_scenario_module_check",
                True,
                module=expected_module,
            )
        elif expected_module and expected_module not in PLATFORM_SCREEN_SCENARIO_IDS:
            self._log_step(
                steps,
                "phone_scenario_module_check",
                True,
                module=expected_module,
                verified="apply_state",
            )

        self._log_step(
            steps,
            "phone_scenario_pre_sweep",
            True,
            scenario=cfg.scenario,
            phone_state=raw_phone_state,
            module=expected_module,
        )

    async def _apply_phone_scenario(
        self,
        phone: PhoneController,
        cfg: ChannelRunConfig,
        steps: list[dict],
        persist: ChannelTaskHandle | None = None,
        *,
        verify_before_sweep: bool = True,
    ) -> bool | None:
        """应用手机场景并做亮灭屏 / 模块校验。返回 phone_registered（失败则抛错）。"""
        raw_phone_state, phone_state = self._build_phone_state(cfg)
        try:
            await phone.apply_state(
                phone_state,
                # 仅 GSM 通话场景在亮屏时追加人工上划解锁；LTE/WCDMA
                # 仍使用原有场景切换流程。
                force_unlock_desktop=self._tech(cfg) == "GSM"
                and raw_phone_state.get("screen") == "on",
            )
            await asyncio.sleep(max(0.0, float(cfg.stabilisation_delay_s)))
            if verify_before_sweep:
                await self._verify_phone_scenario_ready(
                    phone, cfg, raw_phone_state, phone_state, steps
                )
            phone_reg = await phone.is_network_registered()
            self._log_step(
                steps,
                "phone_scenario",
                True,
                scenario=cfg.scenario,
                phone_state=raw_phone_state,
                registered=phone_reg,
            )
            return phone_reg
        except Exception as exc:
            self._log_step(steps, "phone_scenario", False, error=str(exc))
            if persist:
                persist.log_event(
                    "system",
                    f"手机控制失败: {exc}",
                    level="error",
                    payload={"failure_type": "adb_error"},
                )
            raise RuntimeError(f"手机控制失败: {exc}") from exc

    async def _ensure_wifi_association(
        self,
        inst,
        phone: PhoneController | None,
        cfg: ChannelRunConfig,
        setup: InstrumentSetup,
        steps: list[dict],
        *,
        ap_ssid: str,
        ap_sec: str,
        ap_pwd: str,
        timeout_s: float,
        skip_phone_connect: bool,
        label: str,
    ) -> tuple[bool, dict[str, Any]]:
        """W9+W10 关联；失败时按 attach_retries 重走连网流程。"""
        retries = max(0, int(cfg.attach_retries))
        last_state: dict[str, Any] = {}
        for attempt in range(retries + 1):
            assoc_ok, assoc_state = await wifi_associate_dut(
                inst,
                phone,
                ap_ssid=ap_ssid,
                ap_security=ap_sec,
                ap_password=ap_pwd,
                timeout_s=timeout_s,
                poll_interval_s=1.0,
                skip_phone_connect=skip_phone_connect and attempt == 0,
            )
            last_state = assoc_state
            self._log_step(
                steps,
                f"wifi_association_{label}",
                assoc_ok,
                attempt=attempt,
                **self._step_payload(
                    assoc_state,
                    {
                        "band": setup.band,
                        "channel": setup.dl_channel,
                        "timeout_s": timeout_s,
                        "label": label,
                    },
                ),
            )
            if assoc_ok:
                return True, assoc_state
            if attempt < retries:
                skip_phone_connect = False
                self._log_step(
                    steps,
                    "wifi_association_retry",
                    True,
                    attempt=attempt + 1,
                    reason=f"{label}_reconnect",
                )
        return False, last_state

    async def _ensure_wifi_association_after_scenario(
        self,
        inst,
        phone: PhoneController,
        cfg: ChannelRunConfig,
        setup: InstrumentSetup,
        steps: list[dict],
        *,
        ap_ssid: str,
        ap_sec: str,
        ap_pwd: str,
        timeout_s: float,
    ) -> None:
        """场景切换后复核关联；丢失则重走 W9+W10，而非直接失败。"""
        post_ok, post_state = await wifi_wait_association_w10(
            inst,
            phone,
            ap_ssid=ap_ssid,
            timeout_s=min(15.0, timeout_s),
            poll_interval_s=0.5,
            skip_phone_connect=False,
        )
        if post_ok:
            self._log_step(
                steps,
                "wifi_association_post_scenario",
                True,
                **self._step_payload(post_state, {"phase": "verify"}),
            )
            return

        self._log_step(
            steps,
            "wifi_association_post_scenario",
            False,
            **self._step_payload(post_state, {"phase": "verify", "action": "recover"}),
        )
        recovered, recover_state = await self._ensure_wifi_association(
            inst,
            phone,
            cfg,
            setup,
            steps,
            ap_ssid=ap_ssid,
            ap_sec=ap_sec,
            ap_pwd=ap_pwd,
            timeout_s=timeout_s,
            skip_phone_connect=False,
            label="post_scenario_recover",
        )
        if not recovered:
            raise RuntimeError(
                "WiFi 关联丢失：场景切换后重连失败，请确认 DUT 仍连接 CMW500 SoftAP"
            )
        self._log_step(
            steps,
            "wifi_association_post_scenario_recovered",
            True,
            **self._step_payload(recover_state, {"phase": "recover"}),
        )

    async def _gsm_read_ber_before_scenario(
        self,
        inst,
        cfg: ChannelRunConfig,
        steps: list[dict],
        persist: ChannelTaskHandle | None = None,
    ) -> None:
        """GSM 矩阵对齐分步 G13：接通后先读一次 BER，再切场景，再 G14 探底。"""
        if not hasattr(inst, "read_bler"):
            self._log_step(steps, "gsm_read_ber_pre_scenario", True, skipped=True)
            return
        try:
            ber, raw = await inst.read_bler(int(cfg.measurements_per_step))
            self._log_step(
                steps,
                "gsm_read_ber_pre_scenario",
                True,
                ber=ber,
                raw=(raw or "").strip() if raw is not None else None,
            )
            if persist:
                persist.log_event(
                    "instrument",
                    "gsm_g13_read_ber_before_scenario",
                    payload={
                        "ber": ber,
                        "raw": (raw or "").strip() if raw else None,
                    },
                )
        except Exception as exc:
            self._log_step(steps, "gsm_read_ber_pre_scenario", False, error=str(exc))
            raise RuntimeError(f"GSM G13 读 BER 失败（切场景前）: {exc}") from exc

    async def run(self, inst, cfg: ChannelRunConfig) -> ChannelRunResult:
        """执行单信道端到端探底。"""
        steps: list[dict] = []
        t0 = time.monotonic()
        setup = self._build_setup(cfg)
        phone: PhoneController | None = None
        phone_reg: bool | None = None
        inst_reg: bool | None = None
        db = None
        persist: ChannelTaskHandle | None = None
        sens: SensitivityResult | None = None
        result_id: int | None = None
        finalize_run = cfg.finalize_run
        if finalize_run is None:
            finalize_run = cfg.test_run_id is None

        try:
            await lab_run_control.checkpoint(cfg.test_run_id)
            if cfg.persist:
                db = SessionLocal()
                if cfg.resume_task_id and cfg.test_run_id:
                    persist = reopen_channel_task(
                        db,
                        cfg.test_run_id,
                        int(cfg.resume_task_id),
                        clear_points=cfg.clear_points_on_resume,
                    )
                else:
                    is_new_run = cfg.test_run_id is None
                    persist = start_channel_task(
                        db,
                        instrument_id=cfg.instrument_id,
                        phone_serial=cfg.phone_serial,
                        band=cfg.band,
                        setup=setup,
                        scenario=cfg.scenario,
                        is_reference=cfg.is_reference,
                        technology=cfg.technology,
                        channel_label=cfg.channel_label,
                        iteration=cfg.iteration,
                        test_run_id=cfg.test_run_id,
                        run_notes=cfg.run_notes,
                    )
                    if is_new_run:
                        save_run_channel_config(db, persist.test_run_id, cfg)

            tech = self._tech(cfg)
            is_gsm = tech == "GSM"
            is_wifi = tech == "WIFI"

            if cfg.phone_serial:
                phone = PhoneController(serial=cfg.phone_serial)

            if is_wifi:
                phone_reg = None
                assoc_timeout = float(
                    cfg.wifi_association_timeout_s or cfg.wait_registration_s
                )
                await lab_run_control.checkpoint(cfg.test_run_id)
                if cfg.wifi_channel_prepared:
                    if cfg.inter_scenario_olvl_dbm is not None:
                        await self._restore_cell_power_safe(inst, cfg)
                else:
                    await inst.apply_full_setup(setup, reset=True)
                ap_ssid = str(cfg.wifi_ap_ssid or getattr(inst, "_profile", {}).get("wifi_ap_ssid") or "CMW-AP")
                ap_sec = str(cfg.wifi_ap_security or getattr(inst, "_profile", {}).get("wifi_ap_security") or "open")
                ap_pwd = str(cfg.wifi_ap_password or getattr(inst, "_profile", {}).get("wifi_ap_password") or "")
                await lab_run_control.checkpoint(cfg.test_run_id)
                assoc_ok, assoc_state = await self._ensure_wifi_association(
                    inst,
                    phone,
                    cfg,
                    setup,
                    steps,
                    ap_ssid=ap_ssid,
                    ap_sec=ap_sec,
                    ap_pwd=ap_pwd,
                    timeout_s=assoc_timeout,
                    skip_phone_connect=bool(cfg.wifi_skip_phone_connect),
                    label="initial",
                )
                inst_reg = bool(assoc_state.get("instrument_associated"))
                phone_wifi_ok = assoc_state.get("phone_wifi_connected")
                self._log_step(
                    steps,
                    "phone_wifi_connect",
                    bool(phone_wifi_ok) if phone is not None else True,
                    **self._step_payload(
                        assoc_state.get("phone_wifi"),
                        {
                            "skipped": bool(cfg.wifi_skip_phone_connect),
                            "ssid": ap_ssid,
                            "forced": cfg.wifi_force_phone_reconnect,
                        },
                    ),
                )
                if not assoc_ok:
                    raise RuntimeError("WiFi 关联超时：请确认 DUT 已连接 CMW500 SoftAP")
                if phone is not None:
                    await lab_run_control.checkpoint(cfg.test_run_id)
                    phone_reg = await self._apply_phone_scenario(
                        phone, cfg, steps, persist, verify_before_sweep=True
                    )
                    await self._ensure_wifi_association_after_scenario(
                        inst,
                        phone,
                        cfg,
                        setup,
                        steps,
                        ap_ssid=ap_ssid,
                        ap_sec=ap_sec,
                        ap_pwd=ap_pwd,
                        timeout_s=assoc_timeout,
                    )
                await self._prepare_bler_measurement(inst, cfg, steps)
                sens = await self._measure_sensitivity(inst, cfg, steps, phone, persist)
                payload = {
                    "sensitivity": round(float(sens.sensitivity_dbm), 2),
                    "bler": round(float(sens.achieved_bler), 4),
                    "points": len(sens.sweep_data),
                }
                self._log_step(steps, "search", True, **payload)
                if persist:
                    result_id = persist.complete(sens, setup, finalize_run=finalize_run)
                    persist.log_event("system", "channel_task_done", payload=payload)
                await self._teardown(inst, cfg, steps)
                return ChannelRunResult(
                    ok=True,
                    sensitivity=payload["sensitivity"],
                    bler=payload["bler"],
                    band=setup.band,
                    dl_channel=int(setup.dl_channel),
                    ul_channel=int(setup.ul_channel),
                    steps=steps,
                    sweep_data=sens.sweep_data,
                    measurement_time_s=time.monotonic() - t0,
                    sensitivity_rsrp_report=sens.sensitivity_rsrp_report,
                    phone_registered=phone_reg if cfg.phone_serial else None,
                    instrument_registered=inst_reg,
                    test_run_id=persist.test_run_id if persist else None,
                    task_record_id=persist.task_record_id if persist else None,
                    result_id=result_id if persist else None,
                )

            # LTE/WCDMA：保持原顺序——先切场景，再驻网/起呼/准备/探底。
            # GSM：先起呼（Idle 已 LOOPBACK+BER 准备）→ G13 读 BER → 再切场景 → G14 探底。
            if cfg.phone_serial and not is_gsm:
                await lab_run_control.checkpoint(cfg.test_run_id)
                phone_reg = await self._apply_phone_scenario(phone, cfg, steps, persist)

            await lab_run_control.checkpoint(cfg.test_run_id)
            if cfg.reuse_connected_call:
                await self._ensure_reuse_connected_call(
                    inst, setup, phone, cfg, steps, persist
                )
                inst_reg = True
            else:
                await self._attach(inst, setup, phone, cfg, steps, persist)
                if hasattr(inst, "query_callstatic"):
                    static, _ = await inst.query_callstatic()
                    inst_reg = self._is_registered_idle(inst, cfg, static)
            self._log_step(
                steps,
                "instrument_setup",
                True,
                band=setup.band,
                dl_channel=setup.dl_channel,
                ul_channel=setup.ul_channel,
            )

            if not cfg.reuse_connected_call:
                await self._start_measurement_call(inst, cfg, steps, phone, persist)

            await lab_run_control.checkpoint(cfg.test_run_id)
            if is_gsm:
                # 若握手/复用后仍未接通，补一次起呼（内部 Idle prepare）
                if cfg.reuse_connected_call:
                    static = None
                    if hasattr(inst, "query_callstat"):
                        static, _ = await inst.query_callstat()
                    if not self._is_connected_callstat(inst, cfg, static):
                        await self._start_measurement_call(
                            inst,
                            cfg,
                            steps,
                            phone,
                            persist,
                            allow_gsm_answer_existing=True,
                        )
                await self._gsm_read_ber_before_scenario(inst, cfg, steps, persist)
                if phone is not None:
                    phone_reg = await self._apply_phone_scenario(
                        phone, cfg, steps, persist
                    )
                if getattr(inst, "_bler_session_ready", False):
                    self._log_step(
                        steps,
                        "bler_prepare",
                        True,
                        skipped=True,
                        reason="already_prepared_at_idle",
                    )
                else:
                    self._log_step(
                        steps,
                        "bler_prepare",
                        True,
                        skipped=True,
                        reason="gsm_skip_mid_call_prepare",
                    )
            else:
                await self._prepare_bler_measurement(inst, cfg, steps)

            sens = await self._measure_sensitivity(inst, cfg, steps, phone, persist)
            payload = {
                "sensitivity": round(float(sens.sensitivity_dbm), 2),
                "bler": round(float(sens.achieved_bler), 4),
                "points": len(sens.sweep_data),
            }
            self._log_step(steps, "search", True, **payload)
            if persist:
                result_id = persist.complete(sens, setup, finalize_run=finalize_run)
                persist.log_event("system", "channel_task_done", payload=payload)

            if phone is not None:
                try:
                    phone_reg = await phone.is_network_registered()
                except Exception:
                    pass

            return ChannelRunResult(
                ok=True,
                sensitivity=payload["sensitivity"],
                bler=payload["bler"],
                band=setup.band,
                dl_channel=int(setup.dl_channel),
                ul_channel=int(setup.ul_channel),
                steps=steps,
                sweep_data=sens.sweep_data,
                measurement_time_s=time.monotonic() - t0,
                sensitivity_rsrp_report=sens.sensitivity_rsrp_report,
                phone_registered=phone_reg,
                instrument_registered=inst_reg,
                test_run_id=persist.test_run_id if persist else None,
                task_record_id=persist.task_record_id if persist else None,
                result_id=result_id,
            )
        except asyncio.CancelledError:
            self._log_step(steps, "cancelled", False, reason="用户停止测试")
            if persist:
                persist.fail("用户停止测试", finalize_run=finalize_run)
            raise
        except Exception as exc:
            self._log_step(steps, "failed", False, error=str(exc))
            if persist:
                persist.fail(str(exc), finalize_run=finalize_run)
            sweep_data = sens.sweep_data if sens is not None else []
            return ChannelRunResult(
                ok=False,
                band=setup.band,
                dl_channel=int(setup.dl_channel),
                ul_channel=int(setup.ul_channel),
                error=str(exc),
                steps=steps,
                sweep_data=sweep_data,
                measurement_time_s=time.monotonic() - t0,
                phone_registered=phone_reg,
                instrument_registered=inst_reg,
                test_run_id=persist.test_run_id if persist else None,
                task_record_id=persist.task_record_id if persist else None,
            )
        finally:
            if db is not None:
                db.close()
            await self._teardown(inst, cfg, steps)


def request_to_channel_config(name: str, req) -> ChannelRunConfig:
    """Lab API 请求体 → ChannelRunConfig。"""
    inst = req.instrument
    ext = inst.ext_loss if isinstance(inst.ext_loss, dict) else {}
    tech = str(getattr(req, "technology", None) or "LTE").strip().upper()
    return ChannelRunConfig(
        instrument_id=name,
        band=str(req.band).upper(),
        phone_serial=str(getattr(req, "phone_serial", "") or ""),
        output_level_dbm=float(inst.output_level_dbm),
        ext_loss_ul_db=float(ext.get("ul_db", 25.0)),
        ext_loss_dl_db=float(ext.get("dl_db", 25.0)),
        dl_channel=getattr(req, "dl_channel", None),
        ul_channel=getattr(req, "ul_channel", None),
        bandwidth_mhz=(
            float(getattr(req, "bandwidth_mhz"))
            if getattr(req, "bandwidth_mhz", None) is not None
            else (5.0 if tech == "WCDMA" else None)
        ),
        target_bler=float(req.target_bler),
        sweep_start_dbm=float(req.sweep_start_dbm),
        sweep_stop_dbm=float(req.sweep_stop_dbm or -120.0),
        sweep_step_db=float(req.sweep_step_db),
        measurements_per_step=int(req.measurements_per_step),
        debounce_repeat_count=int(req.debounce_repeat_count),
        wait_registration_s=float(req.wait_registration_s),
        technology=tech,
        test_loop_mode=str(getattr(req, "test_loop_mode", None) or "MODE1").strip().upper(),
        wifi_ap_ssid=str(getattr(req, "wifi_ap_ssid", None) or "CMW-AP"),
        wifi_ap_security=str(getattr(req, "wifi_ap_security", None) or "open"),
        wifi_ap_password=str(getattr(req, "wifi_ap_password", None) or ""),
        link_lost_retries=default_link_lost_retries(tech),
    )
