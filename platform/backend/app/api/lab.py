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
from app.instruments.setup import build_instrument_setup, build_wifi_instrument_setup, resolve_instrument_id
from app.config import load_yaml_config
from app.test_engine.band_checklist import get_checklist_scan_range
from app.lab_sessions import get_session, list_sessions, save_session, update_session
from app.models import SessionLocal, TaskRecord, TestRun, now_utc, get_db
from app.services.band_index import (
    build_matrix_tasks,
    load_band_index,
    normalize_technology,
    workbook_for,
)
from app.services.wifi_matrix import build_wifi_matrix_tasks, normalize_wifi_standard
from app.services.lab_run_control import lab_run_control
from app.services.active_run_store import (
    clear_active_run,
    format_run_progress_line,
    read_active_run,
    set_active_run,
)
from app.services.shutdown_flush import collect_flush_run_ids, flush_active_runs_to_excel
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
    default_link_lost_retries,
    request_to_channel_config,
)
from app.test_engine.wifi_association import (
    is_wifi_initial_association_error,
    is_wifi_link_lost_error,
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
        "description": "DLEXTLOSSW/ULEXTLOSSW ON + DLEXTLOSS + ULEXTLOSS",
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

# WCDMA 分步：固定先打通 B1 Mid（UL 9750 / DL 10700）
WCDMA_DEFAULT_BAND = "B1"
WCDMA_DEFAULT_UL = 9750
WCDMA_DEFAULT_DL = 10700

# GSM 分步：固定先打通 GSM850 ARFCN 128（CCH=TCH），OLVL=-55
GSM_DEFAULT_BAND = "GSM850"
GSM_DEFAULT_CHANNEL = 128

WCDMA_LAB_STEPS = [
    {
        "id": "connect",
        "title": "W0 连接",
        "description": "TCP 连接 MT8821（WCDMA）",
        "special": "connect",
    },
    {
        "id": "preset",
        "title": "W1 PRESET",
        "description": "PRESET",
        "profile_key": "preset",
    },
    {
        "id": "select_rat",
        "title": "W2 STDSEL WCDMA",
        "description": "STDSEL WCDMA（需 MX882100C）",
        "profile_key": "select_wcdma",
    },
    {
        "id": "sim_model",
        "title": "W3 白卡 SIM",
        "description": "SIMMODELNUM + INTEGRITY ON",
        "profile_key": "set_sim_model",
    },
    {
        "id": "ext_loss",
        "title": "W4 线损",
        "description": "DLEXTLOSSW/ULEXTLOSSW ON + DLEXTLOSS + ULEXTLOSS",
        "profile_key": "set_ext_loss",
    },
    {
        "id": "band",
        "title": "W5 B1 Mid 信道",
        "description": "BANDIND AUTO + DLCHAN 10700 + ULCHAN 9750",
        "profile_key": "set_band",
    },
    {
        "id": "power",
        "title": "W6 下行功率 / BER Limit",
        "description": "OLVL + ILVL 30 + BER_LIMIT（默认 0.1%，对应目标 BER=0.001）",
        "profile_keys": ["set_cell_power", "set_ber_limit"],
    },
    {
        "id": "activate",
        "title": "W7 起小区",
        "description": "CALLPROC ON + CALLSO",
        "profile_key": "activate_cell",
    },
    {
        "id": "callstat",
        "title": "W8 驻网状态",
        "description": "CALLSTAT?（2=Idle Regist）",
        "profile_key": "connection_state_query",
        "query_only": True,
    },
    {
        "id": "wait_registration",
        "title": "W9 等待驻网",
        "description": "轮询 CALLSTAT? 至已注册",
        "special": "wait_registration",
    },
    {
        "id": "enter_loopback",
        "title": "W10 Test Loop",
        "description": "Idle 下 TESTMODE MODE1（OFF=语音；MODE1=Loop Mode1）",
        "special": "enter_loopback",
    },
    {
        "id": "start_call",
        "title": "W11 Start Call",
        "description": "CALLSA（仪表寻呼；须已设 TESTMODE MODE1）",
        "profile_key": "start_call",
    },
    {
        "id": "answer_call",
        "title": "W12 等待 Loop Mode1",
        "description": "轮询 CALLSTAT? 至 7（Loop Mode 1；无需 ADB 接听）",
        "special": "answer_call",
    },
    {
        "id": "ber_prepare",
        "title": "W13 BER 准备",
        "description": "BER_SAMPLE + BER_MEASINPUT RF + CONTS + BER_MEAS ON",
        "special": "bler_prepare",
    },
    {
        "id": "read_ber",
        "title": "W14 读 BER",
        "description": "BER?（当前 OLVL）",
        "special": "read_bler",
    },
    {
        "id": "ber_sweep",
        "title": "W15 BER 扫功率",
        "description": "逐点 OLVL↓ → CONTS + BER_MEAS OFF→ON → 采样中快查 BER?（超门限即 fail）",
        "special": "bler_sweep",
    },
]

GSM_LAB_STEPS = [
    {
        "id": "connect",
        "title": "G0 连接",
        "description": "TCP 连接 MT8821（GSM）",
        "special": "connect",
    },
    {
        "id": "preset",
        "title": "G1 PRESET",
        "description": "PRESET",
        "profile_key": "preset",
    },
    {
        "id": "select_rat",
        "title": "G2 STDSEL GSM",
        "description": "STDSEL GSM（需 MX882101C）",
        "profile_key": "select_gsm",
    },
    {
        "id": "ext_loss",
        "title": "G3 线损",
        "description": "EXTLOSSW ON + DLEXTLOSS/ULEXTLOSS BAND1/2/3=25",
        "profile_key": "set_ext_loss",
    },
    {
        "id": "band",
        "title": "G4 GSM850 CH128",
        "description": "FREQSETMODE BAND + CTRLBAND/BAND GSM850 + CTRLCH/CHAN 128",
        "profile_key": "set_band",
    },
    {
        "id": "power",
        "title": "G5 功率 / LAC",
        "description": "OLVL -55 + MSPWR 15 + ILVL + ILVLCTRL PCL（按 MSPWR 联动 Input Level）+ LAC 003E（仅此步写 LAC）",
        "profile_keys": ["set_cell_power", "set_lac"],
    },
    {
        "id": "activate",
        "title": "G6 起小区",
        "description": "ILVLCTRL PCL + CALLPROC ON + CALLSO",
        "profile_key": "activate_cell",
    },
    {
        "id": "callstat",
        "title": "G7 驻网状态",
        "description": "CALLSTAT?（GSM：1=Idle，7=Communication）",
        "profile_key": "connection_state_query",
        "query_only": True,
    },
    {
        "id": "wait_registration",
        "title": "G8 等待驻网",
        "description": "轮询 CALLSTAT? 至 Idle(1)（手机搜网驻留）",
        "special": "wait_registration",
    },
    {
        "id": "enter_loopback",
        "title": "G9 Loop Back ON",
        "description": "Idle：LOOPBACK ON（供 RF BER 环回；须在起呼前）",
        "special": "enter_loopback",
    },
    {
        "id": "ber_prepare",
        "title": "G10 BER 准备",
        "description": "Idle：BER_MEASINPUT RF + LBTYPE FAST + BER_SAMPLE FAST + BER_MEAS ON（不开 CONTS；接通后由 G12 开）",
        "special": "bler_prepare",
    },
    {
        "id": "start_call",
        "title": "G11 Start Call",
        "description": "CALLSA（网络寻呼；手机需接听）",
        "profile_key": "start_call",
    },
    {
        "id": "answer_call",
        "title": "G12 接听并等 Communication",
        "description": "ADB 接听 + CALLSTAT=7 后发 CONTS（Continuous 须在接通后开，勿在 Idle）",
        "special": "answer_call",
    },
    {
        "id": "read_ber",
        "title": "G13 读 BER",
        "description": "仅 BER? FAST（不重发 prepare；请先 G10 Idle + G12 接通后 CONTS）",
        "special": "read_bler",
    },
    {
        "id": "ber_sweep",
        "title": "G14 BER 扫功率",
        "description": "逐点 OLVL↓ → settle 2.5s → BER? FAST（Continuous 须已在接通后启动）",
        "special": "bler_sweep",
    },
]

WIFI_DEFAULT_STANDARD = "802.11a"
WIFI_DEFAULT_CHANNEL = 36
WIFI_DEFAULT_AP_SSID = "CMW-AP"
WIFI_DEFAULT_PACKET_COUNT = 100
WIFI_DEFAULT_DEBOUNCE = 1

WIFI_LAB_STEPS = [
    {
        "id": "connect",
        "title": "W0 连接",
        "description": "TCP 5025 + *IDN?（CMW500 WiFi）",
        "special": "connect",
    },
    {
        "id": "preset",
        "title": "W1 复位",
        "description": "*RST",
        "profile_key": "preset",
    },
    {
        "id": "select_wifi",
        "title": "W2 WLAN 模块",
        "description": "关蜂窝 RAT + SOURce:WLAN:SIGN:STATe ON",
        "profile_keys": ["deselect_cellular", "select_wifi"],
    },
    {
        "id": "ext_loss",
        "title": "W3 线损",
        "description": "ROUTe → EATTenuation → OMODe AP（手册顺序）",
        "special": "wifi_ext_loss",
    },
    {
        "id": "standard",
        "title": "W4 标准 + RX PEP",
        "description": "802.11a/b/g + DFDef/PER:FDEF + Expected PEP",
        "special": "wifi_standard_pep",
    },
    {
        "id": "channel",
        "title": "W5 信道",
        "description": "CONFigure:WLAN:SIGN:RFSettings:FREQuency:CHANnel",
        "profile_key": "set_channel",
    },
    {
        "id": "power",
        "title": "W6 AP 功率",
        "description": "CONFigure:WLAN:SIGN:RFSettings:LEVel",
        "profile_key": "set_cell_power",
    },
    {
        "id": "activate",
        "title": "W7 SoftAP",
        "description": "CONFigure:WLAN:SIGN:APPLication:STATe ON",
        "profile_key": "activate_cell",
    },
    {
        "id": "association_state",
        "title": "W8 关联状态",
        "description": "FETCh:WLAN:SIGN:STATe?",
        "profile_key": "connection_state_query",
        "query_only": True,
    },
    {
        "id": "phone_connect_wifi",
        "title": "W9 手机连 CMW-AP",
        "description": "ADB 连接 WiFi（默认 SSID=CMW-AP）",
        "special": "phone_connect_wifi",
    },
    {
        "id": "wait_association",
        "title": "W10 连接完成检测",
        "description": "手机已连 CMW-AP + 仪表 PSWitched ASS",
        "special": "wait_association",
    },
    {
        "id": "per_prepare",
        "title": "W11 PER 准备",
        "description": "CONFigure PER + INITiate:WLAN:SIGN:PER",
        "special": "bler_prepare",
    },
    {
        "id": "read_per",
        "title": "W12 读 PER",
        "description": "FETCh:WLAN:SIGN:PER:PERCent?",
        "special": "read_bler",
    },
    {
        "id": "per_sweep",
        "title": "W13 PER 扫功率",
        "description": "扫 AP Level 找目标 PER 灵敏度点",
        "special": "bler_sweep",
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
    technology: str = "LTE"
    wifi_standard: str = WIFI_DEFAULT_STANDARD
    wifi_channel: int = WIFI_DEFAULT_CHANNEL
    instrument: LabInstrumentConfig = Field(default_factory=LabInstrumentConfig)
    timeout_s: float = 3.0
    wait_registration_s: float = 30.0
    poll_interval_s: float = 2.0
    measurements_per_step: int | None = None
    debounce_repeat_count: int | None = None  # WiFi 建议 1；LTE 建议 2~3
    target_bler: float = 0.05
    # S13 只需起始功率与步进；下限固定仪表能力约 -120，跨越 5% 即停
    sweep_start_dbm: float = -85.0
    sweep_step_db: float = 2.0
    sweep_stop_dbm: float = -120.0  # 兼容旧前端；实际按 olvl_floor 使用
    channel_scan_start_ul: int | None = None
    channel_scan_end_ul: int | None = None
    channel_scan_step: int | None = None
    dl_channel: int | None = None
    ul_channel: int | None = None
    test_loop_mode: str = "MODE1"
    # WCDMA/GSM Start Call（Termination）后需手机接听；分步调试与正式链路共用
    phone_serial: str = ""
    answer_call_timeout_s: float = 30.0
    wifi_ap_ssid: str = WIFI_DEFAULT_AP_SSID
    wifi_ap_security: str = "open"  # open | wpa2
    wifi_ap_password: str = ""

    @model_validator(mode="after")
    def _apply_step_defaults(self):
        tech = str(self.technology or "LTE").strip().upper()
        if self.measurements_per_step is None:
            self.measurements_per_step = (
                WIFI_DEFAULT_PACKET_COUNT if tech == "WIFI" else 100
            )
        if self.debounce_repeat_count is None:
            self.debounce_repeat_count = (
                WIFI_DEFAULT_DEBOUNCE if tech == "WIFI" else 3
            )
        elif tech == "WIFI" and int(self.debounce_repeat_count) == 3:
            # LTE 页遗留默认 3，WiFi 灵敏度探底默认 1
            self.debounce_repeat_count = WIFI_DEFAULT_DEBOUNCE
        return self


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


class WifiChannelItem(BaseModel):
    """WiFi 矩阵：标准 + 信道。"""

    standard: str
    channel: int


class ScenarioChannelBatchRequest(ChannelSensitivityRequest):
    """同一信道下，按场景顺序执行单信道灵敏度探底。"""

    scenarios: list[ScenarioChannelItem] = Field(default_factory=list)
    iterations: int = 1
    stabilisation_delay_s: float = 3.0
    recovery_profile: str = "default"


class MatrixChannelBatchRequest(BaseModel):
    """多 Band × 多信道 × 多场景矩阵探底。"""

    technology: str = "LTE"  # LTE | WCDMA | GSM | WIFI
    bands: list[str] = Field(default_factory=list)
    wifi_channels: list[WifiChannelItem] = Field(default_factory=list)
    channel_mode: str  # scan | top3
    phone_serial: str = ""
    instrument: LabInstrumentConfig = Field(default_factory=LabInstrumentConfig)
    scenarios: list[ScenarioChannelItem] = Field(default_factory=list)
    target_bler: float = 0.05
    sweep_start_dbm: float = -85.0
    sweep_step_db: float = 2.0
    sweep_stop_dbm: float = -120.0
    measurements_per_step: int | None = None
    debounce_repeat_count: int | None = None
    wait_registration_s: float = 60.0
    stabilisation_delay_s: float = 3.0
    recovery_profile: str = "default"
    iterations: int = 1
    test_loop_mode: str = "MODE1"  # WCDMA only; LTE ignored
    # 某场景灵敏度探底失败时，在同一场景上复测的最大次数（含首次）。
    matrix_scenario_retries: int = 10
    # 同信道切换场景时，下一场景起始下探功率 = min(输出电平, 上一场景灵敏度 + 本偏移)。
    inter_scenario_start_offset_db: float = 10.0
    # 重连后首点仍失败时，起扫功率每次再 + 偏移；0 表示不加码。
    inter_scenario_start_bump_max: int = 3
    # 长跑降温：每完成 N 个信道的全部场景后，进入下一信道前灭屏休息若干分钟。
    cooldown_enabled: bool = False
    cooldown_every_channels: int = 10
    cooldown_rest_minutes: float = 5.0

    @model_validator(mode="after")
    def _validate_matrix(self):
        tech = str(self.technology or "LTE").strip().upper()
        if tech not in {"LTE", "WCDMA", "GSM", "WIFI"}:
            raise ValueError(f"不支持的制式: {self.technology}")
        self.technology = tech
        mode = str(self.channel_mode or "").strip().lower()
        if mode not in {"scan", "top3", "custom"}:
            raise ValueError("channel_mode 必须为 scan 或 custom")
        if tech == "WCDMA" and mode != "top3":
            raise ValueError("WCDMA 仅支持 3 信道测试")
        self.channel_mode = mode
        self.test_loop_mode = str(self.test_loop_mode or "MODE1").strip().upper()
        if self.test_loop_mode not in {"MODE1", "MODE2", "OFF"}:
            self.test_loop_mode = "MODE1"
        if tech == "WIFI":
            if not self.wifi_channels:
                raise ValueError("WiFi 矩阵请至少选择一个标准/信道")
        elif not self.bands:
            raise ValueError(f"请至少选择一个 {tech} 频段")
        if not self.scenarios:
            raise ValueError("请至少选择一个测试场景")
        if self.measurements_per_step is None:
            self.measurements_per_step = (
                WIFI_DEFAULT_PACKET_COUNT if tech == "WIFI" else 100
            )
        if self.debounce_repeat_count is None:
            self.debounce_repeat_count = (
                WIFI_DEFAULT_DEBOUNCE if tech == "WIFI" else 3
            )
        elif tech == "WIFI" and int(self.debounce_repeat_count) == 3:
            self.debounce_repeat_count = WIFI_DEFAULT_DEBOUNCE
        references = [scenario for scenario in self.scenarios if scenario.reference]
        if len(references) != 1 or references[0].name != "screen_off":
            raise ValueError("矩阵测试必须且只能包含 screen_off 作为基准态")
        self.matrix_scenario_retries = max(1, int(self.matrix_scenario_retries))
        bump_max = max(0, int(self.inter_scenario_start_bump_max))
        if bump_max > 0 and float(self.inter_scenario_start_offset_db or 0) > 0:
            bump_max = max(3, bump_max)
        self.inter_scenario_start_bump_max = bump_max
        if self.cooldown_enabled:
            self.cooldown_every_channels = max(1, int(self.cooldown_every_channels))
            self.cooldown_rest_minutes = max(1.0, float(self.cooldown_rest_minutes))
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
def list_lab_steps(technology: str = "LTE"):
    tech = str(technology or "LTE").strip().upper()
    if tech == "WIFI":
        return WIFI_LAB_STEPS
    if tech == "WCDMA":
        return WCDMA_LAB_STEPS
    if tech == "GSM":
        return GSM_LAB_STEPS
    return LAB_STEPS


@router.get("/band-index")
def get_band_index_api(technology: str = "LTE"):
    """从 Band/Channel Excel 读取可在测试配置页选择的频段。"""
    try:
        tech = normalize_technology(technology)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    path = workbook_for(tech)
    if not path.exists():
        raise HTTPException(
            status_code=404,
            detail=f"未找到 {tech} Band 索引表: {path.name}",
        )
    try:
        bands = load_band_index(tech)
        return {
            "technology": tech,
            "source": path.name,
            "bands": bands,
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"读取 {tech} Band 索引表失败: {exc}") from exc


@router.get("/tasks/{task_id}/search-log")
def get_task_search_log(
    task_id: int,
    since_seq: int = 0,
    db: Session = Depends(get_db),
):
    """查询单个 Task 已落库的探底点（边测边存，可轮询）。"""
    points = search_log_to_points(db, task_id, since_seq=max(0, int(since_seq)))
    return {
        "task_record_id": task_id,
        "count": len(points),
        "since_seq": max(0, int(since_seq)),
        "points": points,
    }


@router.get("/tasks/{task_id}/events")
def get_task_events(task_id: int, limit: int = 200, db: Session = Depends(get_db)):
    """查询 Task 级 event_log（recovery / system / instrument）。"""
    events = list_events(db, task_record_id=task_id, limit=limit)
    return {"task_record_id": task_id, "count": len(events), "events": events}


@router.get("/runs/{test_run_id}/events")
def get_run_events(
    test_run_id: str,
    limit: int = 200,
    since_id: int = 0,
    db: Session = Depends(get_db),
):
    """查询 TestRun 级 event_log。"""
    events = list_events(
        db,
        test_run_id=test_run_id,
        limit=limit,
        since_id=max(0, int(since_id)),
    )
    return {
        "test_run_id": test_run_id,
        "count": len(events),
        "since_id": max(0, int(since_id)),
        "events": events,
    }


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


@router.get("/runs/active")
def get_active_lab_run(db: Session = Depends(get_db)):
    """返回当前进行中的 lab 批次（active_run.txt + 控制状态）。"""
    stored = read_active_run()
    if not stored:
        return {"active": False, "test_run_id": None}
    test_run_id = str(stored.get("test_run_id") or "")
    if not test_run_id:
        return {"active": False, "test_run_id": None}
    try:
        status = get_run_status(db, test_run_id)
    except ValueError:
        clear_active_run(test_run_id)
        return {"active": False, "test_run_id": None}
    control = lab_run_control.get_control_state(test_run_id)
    # TestRun.status 可能在进程被关闭后仍保留为 running；只有当前进程仍持有
    # 未完成的 asyncio batch task 才是真正“正在执行”，否则应视为可续测批次。
    is_active = bool(control.get("active"))
    if not is_active:
        clear_active_run(test_run_id)
        return {"active": False, "test_run_id": test_run_id, "status": status.get("status")}
    progress_line = format_run_progress_line(
        {
            **status,
            "paused": control.get("paused"),
        }
    )
    return {
        "active": True,
        "test_run_id": test_run_id,
        "instrument_id": stored.get("instrument_id") or status.get("instrument_id"),
        "phone_serial": stored.get("phone_serial") or status.get("phone_serial"),
        "started_at": stored.get("started_at") or status.get("started_at"),
        "status": status.get("status"),
        "paused": control.get("paused"),
        "task_summary": status.get("task_summary"),
        "incomplete_count": status.get("incomplete_count"),
        "progress_line": progress_line,
        "poll_url": f"/api/lab/runs/{test_run_id}/status",
        "stop_url": f"/api/lab/runs/{test_run_id}/stop",
    }


@router.post("/shutdown-flush")
def shutdown_flush_lab_exports(db: Session = Depends(get_db)):
    """进程退出前：将进行中批次当前数据快照保存为 Excel（不停止测试）。"""
    run_ids = collect_flush_run_ids()
    saved_paths = flush_active_runs_to_excel(db)
    return {
        "ok": True,
        "run_ids": run_ids,
        "saved_paths": saved_paths,
        "saved_count": len(saved_paths),
    }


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
        phone_serial = run.phone_serial or ""
    finally:
        db.close()

    set_active_run(
        test_run_id,
        instrument_id=instrument_id or "",
        phone_serial=phone_serial,
        source="resume",
    )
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
    scpi_info = inst.wlan_scpi_info() if inst is not None and hasattr(inst, "wlan_scpi_info") else {}
    return {
        "name": resolve_instrument_id(name),
        "connected": inst_manager.is_online(name),
        "host": transport.get("host"),
        "port": transport.get("port"),
        "has_session": inst is not None,
        "idn": getattr(inst, "_idn", None) if inst is not None else None,
        "firmware": scpi_info.get("firmware"),
        "wlan_scpi": scpi_info.get("wlan_scpi"),
        "wlan_scpi_threshold": scpi_info.get("threshold"),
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
        scpi_info = inst.wlan_scpi_info() if hasattr(inst, "wlan_scpi_info") else {}
        return {
            "step_id": "connect",
            "title": "连接仪表",
            "ok": True,
            "name": resolve_instrument_id(name),
            "connected": True,
            "host": host,
            "port": port,
            "idn": idn,
            "firmware": scpi_info.get("firmware"),
            "wlan_scpi": scpi_info.get("wlan_scpi"),
            "wlan_scpi_threshold": scpi_info.get("threshold"),
            "reconnected": True,
            "message": f"已断开并重连 {host}:{port}"
            + (f"（{idn}）" if idn else "")
            + (f"；WLAN SCPI={scpi_info.get('wlan_scpi')}" if scpi_info.get("wlan_scpi") else "")
            + "，后续步骤将保持会话",
            "results": [
                {
                    "command": "CONNECT",
                    "response": f"{host}:{port}" + (f" | {idn}" if idn else ""),
                    "ok": True,
                }
            ],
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

    tech = str(req.technology or "LTE").strip().upper()
    if tech == "WIFI":
        try:
            matrix_tasks = build_wifi_matrix_tasks(
                [item.model_dump() for item in req.wifi_channels],
                [scenario.model_dump() for scenario in req.scenarios],
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    else:
        if tech not in {"LTE", "WCDMA", "GSM"}:
            raise HTTPException(
                status_code=400,
                detail=f"{tech} 频段与信道配置已就绪，灵敏度测量流程尚未接入",
            )
        try:
            matrix_tasks = build_matrix_tasks(
                [str(band).upper() for band in req.bands],
                req.channel_mode,  # type: ignore[arg-type]
                [scenario.model_dump() for scenario in req.scenarios],
                technology=tech,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"生成矩阵任务失败: {exc}") from exc

    if not matrix_tasks:
        raise HTTPException(status_code=400, detail="矩阵任务为空，请检查频段与信道模式")

    notes = (
        f"matrix-channel batch tech={tech} mode={req.channel_mode} "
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
            link_lost_retries=default_link_lost_retries(tech),
            stabilisation_delay_s=max(0.0, float(req.stabilisation_delay_s)),
            technology=tech,
            test_loop_mode=str(req.test_loop_mode or "MODE1"),
            scenario_phone_states={
                scenario.name: dict(scenario.phone_state) for scenario in req.scenarios
            },
            cooldown_enabled=bool(req.cooldown_enabled),
            cooldown_every_channels=int(req.cooldown_every_channels),
            cooldown_rest_minutes=float(req.cooldown_rest_minutes),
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
                "technology": tech,
                "channel_mode": req.channel_mode,
                "bands": [str(b).upper() for b in req.bands],
                "task_count": len(matrix_tasks),
                "scenarios": [scenario.model_dump() for scenario in req.scenarios],
                "cooldown_enabled": bool(req.cooldown_enabled),
                "cooldown_every_channels": int(req.cooldown_every_channels),
                "cooldown_rest_minutes": float(req.cooldown_rest_minutes),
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
        "technology": tech,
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
    tech = str(req.technology or "LTE").strip().upper()
    if tech == "WIFI":
        step_catalog = WIFI_LAB_STEPS
    elif tech == "WCDMA":
        step_catalog = WCDMA_LAB_STEPS
    elif tech == "GSM":
        step_catalog = GSM_LAB_STEPS
    else:
        step_catalog = LAB_STEPS
    meta = next((s for s in step_catalog if s["id"] == step_id), None)
    if not meta:
        # 兼容：未带 technology 时也可从各制式表解析
        meta = next(
            (s for s in LAB_STEPS + WCDMA_LAB_STEPS + GSM_LAB_STEPS + WIFI_LAB_STEPS if s["id"] == step_id),
            None,
        )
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

    if step_id == "wait_association":
        return await _wait_association(name, req)

    if step_id == "phone_connect_wifi":
        return await _run_phone_connect_wifi(name, req)

    if step_id == "ext_loss" and tech == "WIFI":
        return await _run_wifi_ext_loss(name, req)

    if step_id == "standard" and tech == "WIFI":
        return await _run_wifi_standard_pep(name, req)

    if step_id == "select_wifi" and tech == "WIFI":
        return await _run_wifi_select_module(name, req)

    if step_id == "answer_call":
        return await _run_answer_call(name, req)

    if step_id in {"bler_prepare", "ber_prepare", "per_prepare"}:
        return await _run_bler_prepare(name, req)

    if step_id == "enter_loopback":
        return await _run_enter_loopback(name, req)

    if step_id in {"read_bler", "read_ber", "read_per"}:
        return await _run_read_bler(name, req)

    if step_id in {"bler_sweep", "ber_sweep", "per_sweep"}:
        return await _run_bler_sweep(name, req)

    if step_id == "band_scan":
        return await _run_band_scan(name, req)

    try:
        inst = await inst_manager.get_or_connect(name)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"连接失败: {exc}") from exc

    setup = _build_lab_step_setup(name, req)

    commands = _render_step_commands(inst, meta, setup, req=req)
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
        "technology": tech,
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


async def _run_wifi_select_module(name: str, req: LabStepRequest) -> dict:
    """W2：WLAN 模块（legacy/modern 自动选型；蜂窝关闭命令可选）。"""
    try:
        inst = await inst_manager.get_or_connect(name)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"连接失败: {exc}") from exc
    if not hasattr(inst, "activate_wifi_module_step"):
        raise HTTPException(status_code=400, detail="当前仪表驱动不支持 WiFi 模块选择")

    outcome = await inst.activate_wifi_module_step()
    ok = bool(outcome.get("ok"))
    return {
        "step_id": "select_wifi",
        "title": "W2 WLAN 模块",
        "ok": ok,
        "results": list(outcome.get("results") or []),
        "profile": outcome.get("profile"),
        "firmware": outcome.get("firmware"),
        "wlan_scpi": outcome.get("wlan_scpi"),
        "hint": (
            f"WLAN 路由已配置（{outcome.get('wlan_scpi')} / {outcome.get('firmware')}）"
            if ok
            else "W2 失败：请查看 SCPI 日志中的 SYST:ERR"
        ),
    }


async def _run_wifi_ext_loss(name: str, req: LabStepRequest) -> dict:
    """W3：按手册顺序下发线损，并回读验证（兼容旧固件无 :ANTenna<n> 语法）。"""
    try:
        inst = await inst_manager.get_or_connect(name)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"连接失败: {exc}") from exc

    setup = _build_lab_step_setup(name, req)
    if not hasattr(inst, "apply_wifi_ext_loss"):
        raise HTTPException(status_code=400, detail="当前仪表驱动不支持 WiFi 线损配置")

    outcome = await inst.apply_wifi_ext_loss(
        ext_loss_ul_db=float(setup.ext_loss_ul_db or 0),
        ext_loss_dl_db=float(setup.ext_loss_dl_db or 0),
    )
    results = list(outcome.get("results") or [])
    ok = bool(outcome.get("ok"))
    hint = str(outcome.get("hint") or "")
    if ok:
        hint = hint or (
            f"线损已写入：DL={setup.ext_loss_dl_db} dB，UL={setup.ext_loss_ul_db} dB；"
            "继续 W4 设置标准 + RX Expected PEP"
        )
    else:
        hint = hint or "线损未生效：请查看 SCPI 日志中的 SYST:ERR 与回读值"

    return {
        "step_id": "ext_loss",
        "title": "W3 线损",
        "ok": ok,
        "setup": asdict(setup),
        "results": results,
        "hint": hint,
        "ext_loss_profile": outcome.get("profile"),
        "firmware": outcome.get("firmware"),
        "wlan_scpi": outcome.get("wlan_scpi"),
    }


async def _run_wifi_standard_pep(name: str, req: LabStepRequest) -> dict:
    """W4：802.11 标准 + Expected PEP（手册要求 PEP 在选标准之后）。"""
    try:
        inst = await inst_manager.get_or_connect(name)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"连接失败: {exc}") from exc

    setup = _build_lab_step_setup(name, req)
    standard = str(getattr(req, "wifi_standard", None) or setup.band or WIFI_DEFAULT_STANDARD).strip()
    if not hasattr(inst, "apply_wifi_standard_and_pep"):
        raise HTTPException(status_code=400, detail="当前仪表驱动不支持 WiFi 标准/PEP 配置")

    outcome = await inst.apply_wifi_standard_and_pep(
        standard,
        expected_pep_dbm=float((inst._profile or {}).get("expected_pep_dbm", 30)),
    )
    results = list(outcome.get("results") or [])
    ok = bool(outcome.get("ok"))
    pep = outcome.get("expected_pep_dbm")
    hint = str(outcome.get("hint") or "")
    if ok:
        hint = hint or f"标准 {standard} + RX Expected PEP {pep} dBm 已写入"
    else:
        hint = hint or "标准或 Expected PEP 未生效，请查看 SCPI 日志"

    return {
        "step_id": "standard",
        "title": "W4 标准 + RX PEP",
        "ok": ok,
        "setup": asdict(setup),
        "wifi_standard": standard,
        "expected_pep_dbm": pep,
        "results": results,
        "hint": hint,
        "firmware": outcome.get("firmware"),
        "wlan_scpi": outcome.get("wlan_scpi"),
    }


def _wifi_ap_settings(req: LabStepRequest, inst) -> dict[str, str]:
    profile = getattr(inst, "_profile", {}) or {}
    return {
        "ssid": str(getattr(req, "wifi_ap_ssid", None) or profile.get("wifi_ap_ssid") or WIFI_DEFAULT_AP_SSID).strip(),
        "security": str(getattr(req, "wifi_ap_security", None) or profile.get("wifi_ap_security") or "open").strip().lower(),
        "password": str(getattr(req, "wifi_ap_password", None) or profile.get("wifi_ap_password") or ""),
    }


async def _run_phone_connect_wifi(name: str, req: LabStepRequest) -> dict:
    """W9：ADB 连接 CMW500 SoftAP（默认 CMW-AP）。"""
    import asyncio

    serial = str(req.phone_serial or "").strip()
    if not serial:
        raise HTTPException(status_code=400, detail="W9 需要 phone_serial（ADB 设备）")

    try:
        inst = await inst_manager.get_or_connect(name)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"连接失败: {exc}") from exc

    ap = _wifi_ap_settings(req, inst)
    results: list[dict] = []

    if hasattr(inst, "set_wifi_ap_ssid"):
        try:
            ssid_ok, ssid_detail = await inst.set_wifi_ap_ssid(ap["ssid"])
            ssid_entry = {
                "command": f'CONFigure:WLAN:SIGN:CONNection:SSID "{ap["ssid"]}"',
                "response": ssid_detail or "(write ok)" if ssid_ok else (ssid_detail or "(failed)"),
                "ok": ssid_ok,
            }
            # W7 已起 SoftAP 后 SSID 可能不可改；失败不影响后续 ADB 连网
            if not ssid_ok:
                ssid_entry["optional"] = True
                ssid_entry["ok"] = True
                ssid_entry["response"] = (
                    f"{ssid_detail or 'failed'} (optional: AP 可能已是 {ap['ssid']})"
                )
            results.append(ssid_entry)
        except Exception as exc:
            results.append(
                {
                    "command": f'SSID "{ap["ssid"]}"',
                    "response": f"{exc} (optional)",
                    "ok": True,
                    "optional": True,
                }
            )

    phone = PhoneController(serial)
    try:
        connect_out = await phone.connect_wifi_network(
            ap["ssid"],
            security=ap["security"],
            password=ap["password"],
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"手机连 WiFi 失败: {exc}") from exc

    for action in connect_out.get("actions") or []:
        results.append({"command": f"ADB {action}", "response": "(sent)", "ok": True})

    wait_s = max(float(getattr(req, "poll_interval_s", 1.0) or 1.0), 1.0)
    wait_out = await phone.wait_wifi_connected_to(
        ap["ssid"],
        timeout_s=min(max(req.wait_registration_s, 5.0), 15.0),
        poll_s=wait_s,
    )
    phone_ok = bool(wait_out.get("ok"))
    phone_info = dict(wait_out.get("info") or {})
    attempts = wait_out.get("attempts") or []
    if attempts:
        last = attempts[-1]
        results.append(
            {
                "command": "ADB dumpsys wifi (poll)",
                "response": (
                    f"ssid={last.get('ssid')}, state={last.get('supplicant_state')}, "
                    f"ip={last.get('ip_address') or '-'}, attempts={len(attempts)}"
                ),
                "ok": phone_ok,
            }
        )

    adb_ok = bool(connect_out.get("adb_ok", True))
    hint = (
        f"手机已连接 {ap['ssid']}，请执行 W10 做仪表+手机双侧完成检测"
        if phone_ok
        else f"已下发连网命令，若未立即连上请点 W10 等待（SSID={ap['ssid']}）"
    )

    return {
        "step_id": "phone_connect_wifi",
        "title": "W9 手机连 CMW-AP",
        "ok": adb_ok or phone_ok,
        "phone_wifi_connected": phone_ok,
        "wifi_ap_ssid": ap["ssid"],
        "phone_wifi": phone_info,
        "results": results,
        "hint": hint,
    }


async def _wait_association(name: str, req: LabStepRequest) -> dict:
    try:
        inst = await inst_manager.get_or_connect(name)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"连接失败: {exc}") from exc

    import asyncio
    import time

    queries = []
    if hasattr(inst, "_render_commands"):
        queries = inst._render_commands("connection_state_query")
    if not queries:
        queries = ["FETCh:WLAN:SIGN:STATe?"]

    ap = _wifi_ap_settings(req, inst)
    serial = str(req.phone_serial or "").strip()
    phone: PhoneController | None = PhoneController(serial) if serial else None

    deadline = time.monotonic() + max(req.wait_registration_s, 10.0)
    interval = max(req.poll_interval_s, 0.5)
    results: list[dict] = []
    inst_associated = False
    phone_connected = False if phone else None
    last_state: str | None = None
    last_phone_info: dict = {}

    while time.monotonic() < deadline:
        for query in queries:
            batch = await _execute_commands(inst, [query], req.timeout_s, query_only=True)
            for item in batch:
                response = (item.get("response") or "").strip()
                last_state = response.upper() if response else None
                item["parsed_state"] = last_state
                if hasattr(inst, "_is_associated_state"):
                    item["registered"] = inst._is_associated_state(response)
                    if item["registered"]:
                        inst_associated = True
            results.extend(batch)

        if phone is not None:
            try:
                phone_connected, last_phone_info = await phone.is_wifi_connected_to(ap["ssid"])
                results.append(
                    {
                        "command": f"ADB wifi link → {ap['ssid']}",
                        "response": (
                            f"ssid={last_phone_info.get('ssid')}, "
                            f"state={last_phone_info.get('supplicant_state')}, "
                            f"ip={last_phone_info.get('ip_address') or '-'}"
                        ),
                        "ok": phone_connected,
                        "phone_wifi_connected": phone_connected,
                    }
                )
            except Exception as exc:
                results.append(
                    {
                        "command": f"ADB wifi link → {ap['ssid']}",
                        "response": str(exc),
                        "ok": False,
                    }
                )
                phone_connected = False

        if phone is not None:
            if inst_associated and phone_connected:
                break
        elif inst_associated:
            break
        await asyncio.sleep(interval)

    ok = inst_associated and (phone_connected if phone is not None else True)

    return {
        "step_id": "wait_association",
        "title": "W10 连接完成检测",
        "ok": ok,
        "registered": inst_associated,
        "phone_wifi_connected": phone_connected,
        "instrument_associated": inst_associated,
        "parsed_state": last_state,
        "wifi_ap_ssid": ap["ssid"],
        "phone_wifi": last_phone_info or None,
        "results": results,
        "hint": (
            f"连接完成：手机 {ap['ssid']} + 仪表 ASS；可执行 W11→W12 读 PER"
            if ok
            else (
                "超时：仪表="
                + ("ASS" if inst_associated else "未关联")
                + (
                    f"，手机={'已连' if phone_connected else '未连'} {ap['ssid']}"
                    if phone
                    else ""
                )
                + "；请先 W7 SoftAP → W9 手机连网"
            )
        ),
    }


async def _run_answer_call(name: str, req: LabStepRequest) -> dict:
    """W12：WCDMA 等 Loop Mode；G11：GSM ADB 接听并等 Communication。"""
    import asyncio
    import time

    tech = str(req.technology or "WCDMA").strip().upper()
    if tech == "GSM":
        return await _run_gsm_answer_call(name, req)

    mode = str(req.test_loop_mode or "MODE1").strip().upper()
    if mode not in {"MODE1", "MODE2", "OFF"}:
        mode = "MODE1"

    inst = await _get_lab_inst(name)
    testmode_raw = None
    try:
        testmode_raw = (await inst.scpi_query("TESTMODE?") or "").strip()
    except Exception:
        testmode_raw = None

    target_codes = (
        inst._loop_mode_callstat_codes(mode)
        if hasattr(inst, "_loop_mode_callstat_codes")
        else ({7, 8, 9} if mode == "MODE1" else {10, 11, 12})
    )
    voice_code = int((getattr(inst, "_profile", {}) or {}).get("callstat_voice_code", 6))

    results: list[dict] = []
    if testmode_raw is not None:
        results.append(
            {
                "command": "TESTMODE?",
                "response": testmode_raw,
                "ok": mode in testmode_raw.upper() if mode != "OFF" else True,
            }
        )

    last_code: int | None = None
    ok = False
    deadline = time.monotonic() + max(float(req.answer_call_timeout_s), 20.0)
    while time.monotonic() < deadline:
        batch = await _execute_commands(inst, ["CALLSTAT?"], req.timeout_s, query_only=True)
        for item in batch:
            if hasattr(inst, "_parse_callstat"):
                code = inst._parse_callstat(item.get("response"))
                item["parsed_code"] = code
                last_code = code
                item["loop_mode_ok"] = code in target_codes if code is not None else False
                if code in target_codes:
                    ok = True
        results.extend(batch)
        if ok:
            break
        await asyncio.sleep(max(float(req.poll_interval_s), 0.5))

    if ok:
        hint = (
            f"已进入 Loop Mode：CALLSTAT={last_code}，TESTMODE?={testmode_raw or mode}"
        )
    elif last_code == voice_code:
        hint = (
            f"当前为语音 Communication(CALLSTAT={voice_code})，不是 Loop Mode "
            f"(期望 {sorted(target_codes)})。TESTMODE?={testmode_raw or '?'}。"
            "请挂断后：W10 设 MODE1 → W11 CALLSA，再点 W12"
        )
    else:
        hint = (
            f"等待 Loop Mode 超时：CALLSTAT={last_code}，期望 {sorted(target_codes)}，"
            f"TESTMODE?={testmode_raw or '?'}"
        )

    return {
        "step_id": "answer_call",
        "title": "W12 等待 Loop Mode1",
        "band": req.band,
        "technology": tech,
        "ok": ok,
        "connected": ok,
        "loop_mode_ok": ok,
        "parsed_callstat": last_code,
        "target_callstat_codes": sorted(target_codes),
        "test_loop_mode": mode,
        "testmode_query": testmode_raw,
        "results": results,
        "hint": hint,
        "summary": hint,
        "message": hint,
    }


async def _run_gsm_answer_call(name: str, req: LabStepRequest) -> dict:
    """G11：仪表寻呼/Termination 期间并行 ADB 接听，等到 CALLSTAT=7 Communication。

    与旧逻辑不同：不再“先等手机 ringing 再查仪表”，而是以 CALLSTAT 为主循环，
    一旦看到 Paging/Radio/Termination(2/3/6) 或手机 ringing，就连续发接听键。
    """
    import asyncio
    import time

    from app.phone.controller import PhoneController

    inst = await _get_lab_inst(name)
    target_codes = {7}
    # GSM：2=Paging, 3=Radio Link Establishing, 6=Termination（网络来电待接听）
    paging_codes = {2, 3, 6}
    voice_code = 7
    serial = str(req.phone_serial or "").strip()
    answer_actions: list[str] = []
    phone_state = None
    initial_phone_state = None
    results: list[dict] = []
    phone: PhoneController | None = None

    if serial:
        phone = PhoneController(serial)
        try:
            initial_phone_state = await phone.get_voice_call_state()
        except Exception:
            initial_phone_state = None
    else:
        results.append(
            {
                "command": "ADB",
                "response": "未提供 phone_serial，请手动接听后等待 Communication",
                "ok": True,
            }
        )

    last_code: int | None = None
    ok = False
    saw_paging = False
    answer_round = 0
    hint = ""
    deadline = time.monotonic() + max(float(req.answer_call_timeout_s), 30.0)
    poll_s = max(float(req.poll_interval_s), 0.4)

    while time.monotonic() < deadline:
        batch = await _execute_commands(inst, ["CALLSTAT?"], req.timeout_s, query_only=True)
        for item in batch:
            if hasattr(inst, "_parse_callstat"):
                code = inst._parse_callstat(item.get("response"))
                item["parsed_code"] = code
                last_code = code
                item["connected"] = code in target_codes if code is not None else False
                if code in target_codes:
                    ok = True
                if code in paging_codes:
                    saw_paging = True
        results.extend(batch)
        if ok:
            break

        if phone is not None:
            try:
                phone_state = await phone.get_voice_call_state()
            except Exception:
                phone_state = "unknown"

            # 同一来电只自动接听一次。ADB 短暂 offline 会把电话状态读成 unknown；
            # 旧逻辑会借由 saw_paging 持续重复接听，可能在已接通后扰动语音链路。
            should_answer = answer_round == 0 and (
                phone_state in {"ringing", "unknown"}
                or saw_paging
                or (last_code is not None and last_code in paging_codes)
            )
            if phone_state == "active":
                # 手机已接通，继续等仪表 Communication
                pass
            elif should_answer:
                answer_round += 1
                try:
                    batch_ans = await phone.answer_incoming_call_once(
                        wake=(answer_round == 1)
                    )
                    tagged = [f"{a}#{answer_round}" for a in batch_ans]
                    answer_actions.extend(tagged)
                    results.append(
                        {
                            "command": f"ADB answer_once#{answer_round}",
                            "response": ",".join(tagged) or "(no action)",
                            "ok": True,
                            "phone_state": phone_state,
                        }
                    )
                except Exception as exc:
                    results.append(
                        {
                            "command": f"ADB answer_once#{answer_round}",
                            "response": str(exc),
                            "ok": False,
                        }
                    )

        await asyncio.sleep(poll_s)

    if phone is not None and phone_state is None:
        try:
            phone_state = await phone.get_voice_call_state()
        except Exception:
            phone_state = None

    if ok:
        # 现场对照表明：人工接听后等待通话稳定、再点 Continuous 可稳定探底；
        # 原逻辑在第一次 CALLSTAT=7 后立刻发 CONTS，容易得到早掉话链路。
        # 稳定窗口内严格禁止再发 ADB 接听动作。
        stable_required = 3
        stable_interval_s = 1.0
        post_stable_wait_s = 3.0
        stable_codes: list[int | None] = [last_code]
        while len(stable_codes) < stable_required:
            await asyncio.sleep(stable_interval_s)
            batch = await _execute_commands(
                inst, ["CALLSTAT?"], req.timeout_s, query_only=True
            )
            for item in batch:
                code = (
                    inst._parse_callstat(item.get("response"))
                    if hasattr(inst, "_parse_callstat")
                    else None
                )
                item["parsed_code"] = code
                item["connected"] = code in target_codes if code is not None else False
                last_code = code
                stable_codes.append(code)
            results.extend(batch)
            if last_code not in target_codes:
                ok = False
                break

        if ok:
            results.append(
                {
                    "command": "# G12 Communication stability gate",
                    "response": (
                        f"{stable_required} consecutive CALLSTAT=7 "
                        f"at {stable_interval_s:.1f}s interval; "
                        f"wait {post_stable_wait_s:.1f}s before CONTS"
                    ),
                    "ok": True,
                    "callstats": stable_codes,
                }
            )
            await asyncio.sleep(post_stable_wait_s)
            batch = await _execute_commands(
                inst, ["CALLSTAT?"], req.timeout_s, query_only=True
            )
            for item in batch:
                code = (
                    inst._parse_callstat(item.get("response"))
                    if hasattr(inst, "_parse_callstat")
                    else None
                )
                item["parsed_code"] = code
                item["connected"] = code in target_codes if code is not None else False
                last_code = code
            results.extend(batch)
            if last_code not in target_codes:
                ok = False

        # Communication 稳态后才开 Continuous；避免刚接通立即改变测量状态。
        cont_cmds: list[str] = []
        if ok and hasattr(inst, "start_bler_continuous"):
            try:
                await inst.start_bler_continuous()
                cont_cmds = list(
                    (getattr(inst, "_profile", {}) or {}).get("bler_start_continuous")
                    or ["CONTS"]
                )
                results.append(
                    {
                        "command": ",".join(cont_cmds),
                        "response": "(post-stability continuous ok)",
                        "ok": True,
                    }
                )
            except Exception as exc:
                results.append(
                    {
                        "command": "CONTS",
                        "response": str(exc),
                        "ok": False,
                    }
                )
                ok = False
                hint = (
                    f"GSM Communication 已稳定，但 CONTS 失败: {exc}"
                )
        if ok:
            hint = (
                f"GSM 已接通并稳定：CALLSTAT={last_code}（Communication），"
                f"phone={phone_state or '?'}，接听轮次={answer_round}"
                + ("；已发稳定后 CONTS" if cont_cmds else "")
            )
        elif not hint:
            hint = (
                "GSM Communication 在稳定确认阶段离开 CALLSTAT=7，"
                f"当前 CALLSTAT={last_code}；未发送 CONTS。"
            )
    else:
        hint = (
            f"等待 Communication 超时：CALLSTAT={last_code}，期望 {sorted(target_codes)}，"
            f"phone={phone_state or initial_phone_state or '?'}，"
            f"saw_paging={saw_paging}，接听轮次={answer_round}。"
            "请确认 G11 CALLSA 后手机响铃；也可手动接听后重跑本步"
        )

    return {
        "step_id": "answer_call",
        "title": "G12 接听并等 Communication",
        "band": req.band,
        "technology": "GSM",
        "ok": ok,
        "connected": ok,
        "parsed_callstat": last_code,
        "target_callstat_codes": sorted(target_codes),
        "phone_serial": serial or None,
        "phone_state": phone_state,
        "initial_phone_state": initial_phone_state,
        "answer_actions": answer_actions,
        "answer_rounds": answer_round,
        "saw_paging": saw_paging,
        "results": results,
        "hint": hint,
        "summary": hint,
        "message": hint,
        "callstat_voice_code": voice_code,
    }


async def _get_lab_inst(name: str):
    try:
        return await inst_manager.get_or_connect(name)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"连接失败: {exc}") from exc


async def _run_bler_prepare(name: str, req: LabStepRequest) -> dict:
    inst = await _get_lab_inst(name)
    if not hasattr(inst, "prepare_bler_measurement"):
        raise HTTPException(status_code=400, detail="当前仪表不支持灵敏度测量准备")
    tech = str(req.technology or "").strip().upper()
    # GSM 的 LBTYPE / BER_MEAS 只能在 Idle 设置。若在 Communication 中重写，
    # MT8821C 会扰动现有 TCH；之后 G14 往往在几个 OLVL 点内直接掉话。
    # 这也是“单跑 G13/G14 稳、完整步骤后不稳”最需要防住的乱序状态。
    if tech == "GSM":
        callstat: int | None = None
        raw_callstat: str | None = None
        try:
            if hasattr(inst, "query_callstat"):
                callstat, raw_callstat = await inst.query_callstat()
            else:
                raw_callstat = await inst.scpi_query("CALLSTAT?")
                if hasattr(inst, "_parse_callstat"):
                    callstat = inst._parse_callstat(raw_callstat)
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"G10 前无法确认 CALLSTAT: {exc}",
            ) from exc

        profile = getattr(inst, "_profile", {}) or {}
        idle_codes = set(profile.get("callstat_registered_codes") or [])
        idle_codes.add(int(profile.get("callstat_idle_code", 1)))
        if callstat not in idle_codes:
            raise HTTPException(
                status_code=409,
                detail=(
                    "G10 BER 准备只能在 Idle 执行，当前 "
                    f"CALLSTAT={callstat}（raw={raw_callstat!r}）。"
                    "禁止在 Communication 重发 LBTYPE/BER_MEAS；"
                    "请按 G9 → G10 → G11 → G12 → G13 → G14 重建流程。"
                ),
            )
    ber_limit_pct = round(float(req.target_bler) * 100.0, 4)
    try:
        await inst.prepare_bler_measurement(
            req.measurements_per_step,
            test_loop_mode=req.test_loop_mode,
            ber_limit_pct=ber_limit_pct,
        )
    except TypeError:
        await inst.prepare_bler_measurement(req.measurements_per_step)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    mode = str(req.test_loop_mode or "MODE1").strip().upper()
    lbtype = str((getattr(inst, "_profile", {}) or {}).get("default_lbtype", "FAST"))
    cmds = inst._render_commands(
        "bler_prepare",
        measurements_per_step=req.measurements_per_step,
        packet_count=int(req.measurements_per_step),
        test_loop_mode=mode,
        ber_limit_pct=ber_limit_pct,
        lbtype=lbtype,
    )
    title = (
        "G10 BER 准备（Idle）" if tech == "GSM"
        else ("W13 BER 准备" if str(req.technology).upper() == "WCDMA" else "S11 BLER 准备")
    )
    return {
        "step_id": "ber_prepare" if tech in {"WCDMA", "GSM"} else "bler_prepare",
        "title": title,
        "ok": True,
        "results": [{"command": c, "response": "(write ok)", "ok": True} for c in cmds],
        "measurements_per_step": req.measurements_per_step,
        "test_loop_mode": mode,
        "ber_limit_pct": ber_limit_pct,
        "lbtype": lbtype if tech == "GSM" else None,
        "precondition_callstat": callstat if tech == "GSM" else None,
    }


async def _run_enter_loopback(name: str, req: LabStepRequest) -> dict:
    """WCDMA：TESTMODE（仅 Off/Idle）；GSM：LOOPBACK ON（查 LOOPBACK?，不查 TESTMODE?）。"""
    import asyncio
    import time

    inst = await _get_lab_inst(name)
    if not hasattr(inst, "enter_loopback"):
        raise HTTPException(status_code=400, detail="当前仪表不支持 Test Loop")

    tech = str(req.technology or "").upper()
    is_gsm = tech == "GSM" or (
        hasattr(inst, "_is_gsm_profile") and bool(inst._is_gsm_profile())
    )

    # —— GSM：只写 LOOPBACK ON，用 LOOPBACK? 确认（TESTMODE? 在 GSM 未定义）——
    if is_gsm:
        results: list[dict] = []
        last_code: int | None = None
        if hasattr(inst, "query_callstat"):
            last_code, raw = await inst.query_callstat()
            results.append(
                {
                    "command": "CALLSTAT?",
                    "response": (raw or "").strip(),
                    "ok": True,
                    "parsed_code": last_code,
                }
            )
        try:
            await inst.enter_loopback(None)
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"GSM LOOPBACK ON 失败：{exc}（CALLSTAT={last_code}）",
            ) from exc

        cmds: list[str] = []
        if hasattr(inst, "_render_commands"):
            cmds = inst._render_commands("enter_loopback")
        for cmd in cmds:
            results.append({"command": cmd, "response": "(write ok)", "ok": True})

        loopback_raw = None
        try:
            loopback_raw = (await inst.scpi_query("LOOPBACK?") or "").strip()
            results.append(
                {
                    "command": "LOOPBACK?",
                    "response": loopback_raw,
                    "ok": "ON" in (loopback_raw or "").upper(),
                }
            )
        except Exception as exc:
            results.append({"command": "LOOPBACK?", "response": str(exc), "ok": False})

        if loopback_raw and "ON" not in loopback_raw.upper():
            raise HTTPException(
                status_code=502,
                detail=f"LOOPBACK 设置失败：LOOPBACK?={loopback_raw}（期望 ON）",
            )

        hint = (
            f"GSM LOOPBACK ON 已确认（CALLSTAT={last_code}，LOOPBACK?={loopback_raw or 'ON'}）。"
            "作用：手机把下行 TCH 数据环回上行，供 RF BER 比对。"
            "下一步 G10 BER 准备（Idle）→ G11 CALLSA → G12 接听"
        )
        return {
            "step_id": "enter_loopback",
            "title": "G9 Loop Back ON",
            "ok": True,
            "technology": "GSM",
            "parsed_callstat": last_code,
            "loopback_query": loopback_raw,
            "results": results,
            "hint": hint,
            "summary": hint,
            "message": hint,
        }

    mode = str(req.test_loop_mode or "MODE1").strip().upper()
    if mode not in {"MODE1", "MODE2", "OFF"}:
        mode = "MODE1"

    results: list[dict] = []
    released = False
    last_code: int | None = None

    def _idle_ok(code: int | None) -> bool:
        # 0=Off, 1=Idle, 2=Idle(Regist) — 均可设 TESTMODE
        return code in {0, 1, 2}

    if hasattr(inst, "query_callstat"):
        last_code, raw = await inst.query_callstat()
        results.append(
            {
                "command": "CALLSTAT?",
                "response": (raw or "").strip(),
                "ok": True,
                "parsed_code": last_code,
            }
        )

    connected_codes = (
        inst._connected_callstat_codes()
        if hasattr(inst, "_connected_callstat_codes")
        else {6, 7, 8, 9, 10, 11, 12}
    )
    if last_code is not None and not _idle_ok(last_code):
        # Communication / Test Loop / 过渡态：先挂断回 Idle
        if hasattr(inst, "_write_profile"):
            ok_end = await inst._write_profile("end_call")
        else:
            ok_end = False
            if hasattr(inst, "scpi_write"):
                await inst.scpi_write("CALLSO")
                ok_end = True
        results.append(
            {
                "command": "CALLSO",
                "response": "(write ok)" if ok_end else "(failed)",
                "ok": bool(ok_end),
            }
        )
        released = True
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            if hasattr(inst, "query_callstat"):
                last_code, raw = await inst.query_callstat()
                results.append(
                    {
                        "command": "CALLSTAT?",
                        "response": (raw or "").strip(),
                        "ok": True,
                        "parsed_code": last_code,
                    }
                )
                if _idle_ok(last_code):
                    break
            await asyncio.sleep(1.0)
        if not _idle_ok(last_code):
            raise HTTPException(
                status_code=502,
                detail=(
                    f"无法回到 Idle 以设置 TESTMODE（CALLSTAT={last_code}）。"
                    "请面板 End Call 后再试 W10"
                ),
            )

    try:
        await inst.enter_loopback(mode)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=(
                f"{exc}。手册要求 Call Proc Status 为 Off/Idle 才能设 TESTMODE；"
                f"当前 CALLSTAT={last_code}"
            ),
        ) from exc

    cmds = []
    if hasattr(inst, "_render_commands"):
        cmds = inst._render_commands("enter_loopback", test_loop_mode=mode)
    for cmd in cmds:
        results.append({"command": cmd, "response": "(write ok)", "ok": True})

    testmode_raw = None
    try:
        testmode_raw = (await inst.scpi_query("TESTMODE?") or "").strip()
        results.append(
            {
                "command": "TESTMODE?",
                "response": testmode_raw,
                "ok": mode in (testmode_raw or "").upper(),
            }
        )
    except Exception as exc:
        results.append({"command": "TESTMODE?", "response": str(exc), "ok": False})

    if testmode_raw and mode not in testmode_raw.upper():
        raise HTTPException(
            status_code=502,
            detail=(
                f"TESTMODE 设置失败：期望 {mode}，实际 TESTMODE?={testmode_raw}。"
                "未设 MODE1 时起呼会进入语音 Communication(6) 而非 Loop Mode1(7)"
            ),
        )

    hint = (
        f"已在 Idle 设置并确认 {mode}（CALLSTAT={last_code}，TESTMODE?={testmode_raw}）。"
        "下一步 W11 CALLSA → W12 接听，目标 CALLSTAT=7 Loop Mode 1"
    )
    if released:
        hint += "；因原状态非 Idle 已先 CALLSO，请重新起呼接听"

    return {
        "step_id": "enter_loopback",
        "title": "W10 Test Loop",
        "ok": True,
        "released_to_idle": released,
        "parsed_callstat": last_code,
        "test_loop_mode": mode,
        "testmode_query": testmode_raw,
        "results": results,
        "hint": hint,
        "summary": hint,
        "message": hint,
    }


async def _run_read_bler(name: str, req: LabStepRequest) -> dict:
    inst = await _get_lab_inst(name)
    if not hasattr(inst, "read_bler"):
        raise HTTPException(status_code=400, detail="当前仪表不支持 BLER 读取")
    tech = str(req.technology or "").strip().upper()
    is_gsm = tech == "GSM" or (
        hasattr(inst, "_is_gsm_profile") and bool(inst._is_gsm_profile())
    )
    results: list[dict] = []
    try:
        if is_gsm and hasattr(inst, "query_callstat"):
            code, raw_cs = await inst.query_callstat()
            results.append(
                {
                    "command": "CALLSTAT?",
                    "response": (raw_cs or "").strip(),
                    "ok": True,
                    "parsed_code": code,
                }
            )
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

    title = "G13 读 BER" if is_gsm else ("W14 读 BER" if tech == "WCDMA" else "S12 读 BLER")
    metric = "BER" if is_gsm or tech == "WCDMA" else "BLER"
    session = save_session(
        {
            "kind": "bler_once",
            "title": title,
            "instrument_id": resolve_instrument_id(name),
            "band": req.band,
            "technology": tech or None,
            "output_level_dbm": req.instrument.output_level_dbm,
            "measurements_per_step": req.measurements_per_step,
            "target_bler": req.target_bler,
            "parsed_bler": bler,
            "raw_response": (raw or "").strip(),
            "results": results,
            "summary": f"{metric}={bler:.4f}（目标 {req.target_bler:.2%}）",
        }
    )
    return {
        "step_id": "read_ber" if is_gsm or tech == "WCDMA" else "read_bler",
        "title": title,
        "ok": True,
        "results": results,
        "parsed_bler": bler,
        "target_bler": req.target_bler,
        "session_id": session["id"],
        "summary": f"{metric}={bler:.4f}（目标 {req.target_bler:.2%}）",
        "hint": (
            "GSM G13 仅发 BER? FAST（不重发 prepare）。请先 G10 Idle 准备 + G12 接通后 CONTS。"
            if is_gsm
            else None
        ),
    }


async def _run_bler_sweep(name: str, req: LabStepRequest) -> dict:
    inst = await _get_lab_inst(name)
    if not hasattr(inst, "measure_sensitivity"):
        raise HTTPException(status_code=400, detail="当前仪表不支持灵敏度扫频")
    tech = str(req.technology or "LTE").strip().upper()
    is_wcdma = tech == "WCDMA"
    is_gsm = tech == "GSM"
    is_wifi = tech == "WIFI"
    target = float(req.target_bler)
    if is_gsm and target <= 0:
        target = float((getattr(inst, "_profile", {}) or {}).get("default_target_ber", 0.024))
    try:
        result = await inst.measure_sensitivity(
            target_bler=target if is_gsm else req.target_bler,
            start_power=req.sweep_start_dbm,
            stop_power=req.sweep_stop_dbm if req.sweep_stop_dbm is not None else -120.0,
            step=req.sweep_step_db,
            measurements_per_step=req.measurements_per_step,
            debounce_repeat_count=req.debounce_repeat_count,
        )
    except Exception as exc:
        # 失败时尽量带回已采集的 SCPI 轨迹，便于对照掉线瞬间发了什么
        partial_trace = list(getattr(inst, "_lab_trace", None) or [])
        if hasattr(inst, "_lab_trace"):
            inst._lab_trace = None
        results = [
            {
                "command": row.get("command"),
                "response": row.get("response"),
                "ok": row.get("ok", True),
            }
            for row in partial_trace
        ]
        save_session(
            {
                "kind": "bler_sweep",
                "title": "G14 BER 扫功率 / 失败" if is_gsm else "灵敏度扫功率 / 失败",
                "instrument_id": resolve_instrument_id(name),
                "band": req.band,
                "technology": tech,
                "error": str(exc),
                "results": results,
                "summary": f"失败: {exc}",
            }
        )
        detail = str(exc)
        if partial_trace:
            preview = " | ".join(
                f"{row.get('command')}->{str(row.get('response') or '')[:48]}"
                for row in partial_trace[:15]
            )
            detail = f"{detail}；SCPI: {preview}"
        raise HTTPException(status_code=502, detail=detail) from exc

    sensitivity_rsrp = getattr(result, "sensitivity_rsrp_report", None)
    if sensitivity_rsrp is None and result.sweep_data:
        sensitivity_rsrp = result.sweep_data[-1].get("sensitivity_rsrp_report")

    if is_gsm:
        title = "G14 BER 扫功率 / 灵敏度"
        metric = "BER"
    elif is_wcdma:
        title = "W15 BER 扫功率 / 灵敏度"
        metric = "BER"
    elif is_wifi:
        title = "W12 PER 扫功率 / 灵敏度"
        metric = "PER"
    else:
        title = "S13 BLER 扫功率 / 灵敏度"
        metric = "BLER"
    summary = (
        f"{result.target_bler:.2%} {metric} 灵敏度 ≈ {result.sensitivity_dbm:.1f} dBm"
        + (
            f"，RSRP 报告值≈ {sensitivity_rsrp:.1f}"
            if sensitivity_rsrp is not None and not is_wcdma and not is_gsm
            else ""
        )
        + f"（共 {len(result.sweep_data)} 点，跨越目标即停）"
    )
    session = save_session(
        {
            "kind": "bler_sweep",
            "title": title,
            "instrument_id": resolve_instrument_id(name),
            "band": req.band,
            "technology": tech,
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
            "summary": summary,
        }
    )
    # 让前端 SCPI 日志能看到全过程（每点 OLVL / BER_MEAS 重启 / BER? / 门限判定）
    results: list[dict] = []
    trace = list(getattr(result, "scpi_trace", None) or [])
    if is_wcdma or is_gsm:
        step_tag = "G14" if is_gsm else "W15"
        results.append(
            {
                "command": f"# {step_tag} BER measure style",
                "response": (
                    (
                        "GSM：G10 Idle 只配 BER 参数（无 CONTS）；"
                        "G12 稳定后发 CONTS；每点 OLVL 后等 3 个完整 "
                        "BERRECEIVE? FAST 窗口，再聚合 BER（无 BER_MEAS/LOOPBACK 重配）。"
                        if is_gsm
                        else "每点 BER_MEAS OFF→ON 后，采样过程中快速 BER?；"
                        "任一次 ber>=target 即该点 FAIL（早停）；采满未超则 PASS。"
                    )
                    + (f" 门限={result.target_bler:.2%}（GSM 2.4%）" if is_gsm else "")
                ),
                "ok": True,
            }
        )
    if trace:
        results.extend(trace)
    if (is_wifi or not trace) and result.sweep_data:
        for pt in result.sweep_data:
            ber = float(pt.get("bler") or 0)
            passed = ber < float(result.target_bler)
            label = "PER" if is_wifi else "BER"
            cmd_label = "BOPower" if is_wifi else "OLVL"
            results.append(
                {
                    "command": f"{cmd_label} {pt.get('power_dbm')} dBm",
                    "response": (
                        f"{label}={ber:.6f} ({ber * 100:.4g}%) "
                        f"target={result.target_bler} pass={passed} "
                        f"raw={pt.get('raw')}"
                    ),
                    "ok": True,
                    "passed": passed,
                }
            )
    elif result.sweep_data:
        for pt in result.sweep_data:
            ber = float(pt.get("bler") or 0)
            passed = ber < float(result.target_bler)
            windows = list(pt.get("ber_windows") or [])
            window_text = ""
            if windows:
                window_text = (
                    " windows="
                    + ",".join(
                        (
                            f"{item.get('ber', 0.0):.4%}"
                            f"/{item.get('received_bits', 0)}bit"
                        )
                        for item in windows
                    )
                    + f" aggregate_bits={pt.get('ber_valid_sample_bits')}"
                )
            results.append(
                {
                    "command": f"OLVL {pt.get('power_dbm')}",
                    "response": (
                        f"BER={ber:.6f} ({ber * 100:.4g}%) "
                        f"target={result.target_bler} pass={passed} "
                        f"CALLSTAT={pt.get('callstat')} raw={pt.get('bler_raw')}"
                        f"{window_text}"
                    ),
                    "ok": True,
                    "passed": passed,
                }
            )
    step_tag = "G14" if is_gsm else ("W15" if is_wcdma else ("W13" if is_wifi else "S13"))
    results.append(
        {
            "command": f"# {step_tag} summary",
            "response": summary,
            "ok": True,
        }
    )
    return {
        "step_id": "ber_sweep" if (is_wcdma or is_gsm) else "bler_sweep",
        "title": "G14 BER 扫功率" if is_gsm else ("W15 BER 扫功率" if is_wcdma else "S13 BLER 扫功率"),
        "ok": True,
        "technology": tech,
        "sensitivity_dbm": result.sensitivity_dbm,
        "sensitivity_rsrp_report": sensitivity_rsrp,
        "target_bler": result.target_bler,
        "achieved_bler": result.achieved_bler,
        "sweep_data": result.sweep_data,
        "measurement_time_s": result.measurement_time_s,
        "session_id": session["id"],
        "analysis": session.get("analysis"),
        "summary": summary,
        "results": results,
        "hint": (
            "GSM：每点等待 3 个完整 BERRECEIVE? FAST 采样窗，"
            "按错误/接收比特聚合 BER；计数不可用时取三窗 BER 中位数。门限默认 2.4%"
            if is_gsm
            else (
                "WCDMA：Continuous 采样中快查 BER?，任一次超门限即 fail（早停探底）"
                if is_wcdma
                else None
            )
        ),
        "message": summary,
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
    clear_active_run(test_run_id)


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
            has_tasks = (
                db.query(TestRun)
                .filter_by(id=test_run_id)
                .first()
                is not None
                and db.query(TaskRecord).filter_by(test_run_id=test_run_id).count() > 0
            )
            if has_tasks:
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


async def _post_airplane_lte_nudge(inst) -> None:
    """LTE 初始握手：飞行模式关闭后重新起小区并 Start Call（CALLSA）。"""
    if hasattr(inst, "start_cell"):
        await inst.start_cell()
        await asyncio.sleep(2.0)
    if hasattr(inst, "start_call"):
        await inst.start_call()
        await asyncio.sleep(1.0)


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
    if str(cfg.technology or "").upper() == "WIFI":
        if hasattr(inst, "apply_full_setup"):
            await inst.apply_full_setup(setup, reset=True)
        associated = False
        if hasattr(inst, "wait_for_connection"):
            associated = await inst.wait_for_connection(timeout=float(timeout_s))
        state = {
            "phone_registered": False,
            "instrument_registered": associated,
            "technology": "WIFI",
            "band": cfg.band,
            "dl_channel": cfg.dl_channel,
            "ul_channel": cfg.ul_channel,
            "association": associated,
        }
        return associated, state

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
        "technology": cfg.technology,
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
            post_airplane_hook=(
                _post_airplane_lte_nudge
                if str(cfg.technology or "").upper() == "LTE"
                else None
            ),
        )
        callstatic = reg_state.get("callstatic")
        phone_registered = reg_state.get("phone_registered", False)
        last_state = {
            **reg_state,
            "phone_registered": phone_registered,
            "instrument_registered": instrument_registered,
            "callstatic": callstatic,
            "technology": cfg.technology,
        }
        if phone_registered and instrument_registered:
            callstatic = reg_state.get("callstatic")
            if runner._is_connected_callstat(inst, cfg, callstatic):
                last_state.update(
                    {
                        "callstatic": callstatic,
                        "start_call": True,
                        "connected": True,
                        "action": "already_connected_after_registration",
                    }
                )
                if test_run_id:
                    registration_log(
                        f"飞行模式后 Start Call 已接通 CALLSTATIC={callstatic}",
                        last_state,
                    )
                return True, last_state
            preflight_steps: list[dict[str, Any]] = []
            try:
                await runner._start_measurement_call(inst, cfg, preflight_steps, phone)
                callstatic, _ = await inst.query_callstatic()
                connected = runner._is_connected_callstat(inst, cfg, callstatic)
                last_state.update(
                    {
                        "callstatic": callstatic,
                        "start_call": True,
                        "connected": connected,
                        "preflight_steps": preflight_steps,
                    }
                )
                if test_run_id:
                    registration_log(
                        f"Start Call 完成 CALLSTATIC={callstatic} connected={connected}",
                        last_state,
                    )
                return connected, last_state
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


async def _disable_phone_temperature_warning(phone_serial: str, test_run_id: str | None = None) -> None:
    """开始测试前关闭系统高温告警弹窗。"""
    serial = (phone_serial or "").strip()
    if not serial:
        return
    phone = PhoneController(serial)
    try:
        output = await phone.disable_temperature_warning()
        if test_run_id:
            db = SessionLocal()
            try:
                log_run_event(
                    db,
                    test_run_id,
                    "system",
                    "disable_temperature_warning",
                    payload={
                        "phone_serial": serial,
                        "command": "settings put global show_temperature_warning 0",
                        "output": (output or "").strip(),
                    },
                )
            finally:
                db.close()
    except Exception as exc:
        if test_run_id:
            db = SessionLocal()
            try:
                log_run_event(
                    db,
                    test_run_id,
                    "system",
                    "disable_temperature_warning_failed",
                    level="warning",
                    payload={"phone_serial": serial, "error": str(exc)},
                )
            finally:
                db.close()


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
        await _disable_phone_temperature_warning(req.phone_serial, test_run_id)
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


async def _prepare_wifi_standard_change(inst) -> None:
    """换 WiFi 标准前释放 PER/SoftAP，避免 legacy CMW500 在 WLAN active 时改标准失败。"""
    if hasattr(inst, "_bler_session_ready"):
        inst._bler_session_ready = False
    if hasattr(inst, "stop_cell"):
        try:
            await inst.stop_cell()
        except Exception:
            pass
    await asyncio.sleep(0.5)


async def _ensure_matrix_wifi_channel(
    inst,
    runner: SingleChannelRunner,
    cfg: ChannelRunConfig,
    *,
    first_channel: bool,
    standard_changed: bool,
    timeout_s: float,
    force_full_setup: bool = False,
) -> tuple[bool, dict[str, Any], ChannelRunConfig]:
    """WiFi 矩阵换信道：换标准→重配+强制手机重连；同标准→只改信道+OLVL 回初值并检测关联。"""
    setup = runner._build_setup(cfg)
    assoc_timeout = max(float(timeout_s), float(cfg.wait_registration_s))
    state: dict[str, Any] = {
        "band": cfg.band,
        "dl_channel": cfg.dl_channel,
        "ul_channel": cfg.ul_channel,
        "technology": "WIFI",
        "standard_changed": standard_changed,
        "association_timeout_s": assoc_timeout,
    }

    if first_channel or force_full_setup:
        state["action"] = "wifi_first_channel" if first_channel else "wifi_recovery_full_setup"
        return True, state, replace(
            cfg,
            reuse_registered_cell=False,
            wifi_skip_phone_connect=False,
            wifi_force_phone_reconnect=force_full_setup,
            wifi_channel_prepared=False,
            wifi_association_timeout_s=assoc_timeout,
        )

    initial_olvl = float(cfg.output_level_dbm)
    if standard_changed:
        await _prepare_wifi_standard_change(inst)
        state["action"] = "wifi_standard_changed"
        state["output_level_dbm"] = initial_olvl
        return True, state, replace(
            cfg,
            reuse_registered_cell=False,
            wifi_skip_phone_connect=False,
            wifi_force_phone_reconnect=True,
            wifi_channel_prepared=False,
            wifi_association_timeout_s=assoc_timeout,
        )

    if hasattr(inst, "set_wifi_channel"):
        await inst.set_wifi_channel(int(setup.dl_channel))
    elif hasattr(inst, "set_band"):
        await inst.set_band(setup.band, int(setup.dl_channel), int(setup.ul_channel))
    if hasattr(inst, "set_cell_power"):
        await inst.set_cell_power(initial_olvl)
    await asyncio.sleep(0.5)
    state["action"] = "wifi_same_standard_channel"
    state["output_level_dbm"] = initial_olvl
    # 换信道后仪表 ASS 可能仍为旧连接残留；必须走 W9 强制手机重连 + W10 双侧检测。
    return True, state, replace(
        cfg,
        reuse_registered_cell=True,
        wifi_skip_phone_connect=False,
        wifi_force_phone_reconnect=True,
        wifi_channel_prepared=True,
        wifi_association_timeout_s=assoc_timeout,
    )


async def _soft_reconfigure_cell(inst, setup) -> None:
    """信道/频段切换：对齐分步 W5–W6（Band/Chan + OLVL/ILVL/BER_LIMIT），不做 PRESET。

    WCDMA 无 BANDWIDTH 命令：set_bandwidth 为空 profile 时自动跳过。
    """
    if hasattr(inst, "set_band"):
        await inst.set_band(setup.band, int(setup.dl_channel), int(setup.ul_channel))
    if hasattr(inst, "set_bandwidth") and setup.bandwidth_mhz:
        # WCDMA：空命令会 no-op；LTE 才真正下发 BANDWIDTH
        await inst.set_bandwidth(float(setup.bandwidth_mhz))
    if setup.output_level_dbm is None:
        return
    if hasattr(inst, "apply_registration_power"):
        await inst.apply_registration_power(
            float(setup.output_level_dbm),
            ber_limit_pct=getattr(setup, "ber_limit_pct", None),
        )
    elif hasattr(inst, "set_cell_power"):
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
    if str(cfg.technology or "").upper() == "WIFI":
        setup = runner._build_setup(cfg)
        await _soft_reconfigure_cell(inst, setup)
        await asyncio.sleep(0.5)
        associated = False
        if hasattr(inst, "wait_for_connection"):
            associated = await inst.wait_for_connection(timeout=min(float(timeout_s), float(cfg.wait_registration_s)))
        state = {
            "band": cfg.band,
            "dl_channel": cfg.dl_channel,
            "ul_channel": cfg.ul_channel,
            "technology": "WIFI",
            "association": associated,
            "action": "wifi_soft_reconfig",
        }
        return associated, state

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
    # GSM：换频段/信道前先挂断，避免 Communication 中改 CTRLBAND/CHAN 失败
    if runner._tech(cfg) == "GSM" and hasattr(inst, "end_call"):
        try:
            await inst.end_call()
        except Exception as exc:
            registration_log(
                f"GSM 换信道前挂断失败（继续软重配）: {exc}",
                {"error": str(exc)},
                level="warning",
            )
        await asyncio.sleep(0.5)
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
        "technology": cfg.technology,
    }

    # GSM 换 band/channel：仅当仪表已在 Paging(2/3/6) 时直接接听；否则走 Start Call(CALLSA)
    if runner._tech(cfg) == "GSM" and phone is not None:
        has_pending, pending_callstat, phone_state = await runner._gsm_pending_incoming(
            inst, phone, cfg
        )
        if has_pending:
            steps: list[dict[str, Any]] = []
            connected, answered_stat, answer_actions = await runner._try_gsm_answer_pending_call(
                inst,
                cfg,
                phone,
                steps,
                callstat_hint=pending_callstat or static,
            )
            state.update(
                {
                    "action": "gsm_answer_pending_incoming",
                    "callstatic": answered_stat,
                    "callstat": answered_stat,
                    "connected": connected,
                    "phone_state": phone_state,
                    "answer_actions": answer_actions,
                    "steps": steps,
                }
            )
            if test_run_id:
                if connected:
                    registration_log("GSM 换信道：检测到来电，已直接接听", state)
                else:
                    registration_log(
                        "GSM 换信道：来电接听未成功，继续重驻网",
                        state,
                        level="warning",
                    )
            if connected:
                return True, state

    if runner._is_connected_callstat(inst, cfg, static):
        state["action"] = "keep_connected"
        return True, state

    if runner._is_registered_idle(inst, cfg, static) and not runner._is_connected_callstat(
        inst, cfg, static
    ):
        steps: list[dict[str, Any]] = []
        try:
            await runner._start_measurement_call(inst, cfg, steps, phone)
            if hasattr(inst, "query_callstatic"):
                static, _ = await inst.query_callstatic()
            connected = runner._is_connected_callstat(inst, cfg, static)
            state.update(
                {
                    "action": "start_call_only",
                    "callstatic": static,
                    "connected": connected,
                    "steps": steps,
                }
            )
            if test_run_id:
                registration_log(f"换信道 Start Call 完成 CALLSTATIC={static}", state)
            return connected, state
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
        if runner._is_connected_callstat(inst, cfg, callstatic):
            last_state.update(
                {
                    "action": "reregister_already_connected",
                    "callstatic": callstatic,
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
                connected = runner._is_connected_callstat(inst, cfg, callstatic)
                last_state.update(
                    {
                        "callstatic": callstatic,
                        "start_call": True,
                        "connected": connected,
                        "steps": steps,
                    }
                )
                if test_run_id:
                    registration_log(
                        f"换信道驻网后 Start Call 完成 CALLSTATIC={callstatic}",
                        last_state,
                    )
                return connected, last_state
            except Exception as exc:
                last_state.update({"start_call": False, "error": str(exc), "steps": steps})
                if test_run_id:
                    registration_log(f"换信道 Start Call 失败: {exc}", last_state, level="warning")
                await asyncio.sleep(2.0)
                continue
        await asyncio.sleep(2.0)
    return False, last_state


def _matrix_task_obtained_sensitivity(result: Any) -> bool:
    """矩阵单场景是否已成功得到灵敏度值。"""
    return bool(
        result
        and getattr(result, "ok", False)
        and getattr(result, "sensitivity", None) is not None
    )


def _is_first_point_fail_error(error: str | None) -> bool:
    return bool(error and "首点 FAIL" in error)


def _matrix_search_bump_count(steps: list[dict] | None) -> int:
    """单次探底 attempt 内已执行的首点加码次数（search_start_power_bumped）。"""
    mx = 0
    for step in steps or []:
        if step.get("step") in {
            "search_start_power_bumped",
            "search_first_point_fail",
            "search_first_point_fail_bump",
        }:
            mx = max(mx, int(step.get("bump_count") or 0))
    return mx


async def _matrix_phone_cooldown_rest(
    *,
    phone_serial: str,
    rest_minutes: float,
    test_run_id: str,
    completed_channels: int,
    next_band: str,
    next_dl: int,
    next_ul: int,
) -> None:
    """每 N 信道完成后：停止 APK 场景、灭屏休息，再进入下一信道探底。"""
    rest_s = max(60.0, float(rest_minutes) * 60.0)
    serial = str(phone_serial or "").strip()
    if serial:
        try:
            phone = PhoneController(serial)
            await phone.stop_all_scenarios()
            await phone.screen_off()
        except Exception as exc:
            db = SessionLocal()
            try:
                log_run_event(
                    db,
                    test_run_id,
                    "system",
                    "matrix_cooldown_phone_error",
                    level="warning",
                    payload={"error": str(exc)},
                    force=True,
                )
            finally:
                db.close()

    db = SessionLocal()
    try:
        log_run_event(
            db,
            test_run_id,
            "system",
            "matrix_cooldown_started",
            payload={
                "completed_channels": completed_channels,
                "rest_minutes": float(rest_minutes),
                "rest_seconds": int(rest_s),
                "next_band": next_band,
                "next_dl_channel": next_dl,
                "next_ul_channel": next_ul,
            },
            force=True,
        )
    finally:
        db.close()

    import time

    deadline = time.monotonic() + rest_s
    last_logged_min = -1
    while True:
        await lab_run_control.checkpoint(test_run_id)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        await asyncio.sleep(min(5.0, remaining))
        elapsed_s = rest_s - max(0.0, remaining)
        elapsed_min = int(elapsed_s // 60)
        if elapsed_min > last_logged_min:
            last_logged_min = elapsed_min
            db = SessionLocal()
            try:
                log_run_event(
                    db,
                    test_run_id,
                    "system",
                    "matrix_cooldown_progress",
                    payload={
                        "elapsed_minutes": elapsed_min,
                        "remaining_seconds": int(max(0.0, remaining)),
                    },
                    force=True,
                )
            finally:
                db.close()

    db = SessionLocal()
    try:
        log_run_event(
            db,
            test_run_id,
            "system",
            "matrix_cooldown_done",
            payload={
                "completed_channels": completed_channels,
                "rest_minutes": float(rest_minutes),
                "next_band": next_band,
                "next_dl_channel": next_dl,
                "next_ul_channel": next_ul,
            },
            force=True,
        )
    finally:
        db.close()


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
        await _disable_phone_temperature_warning(phone_serial, test_run_id)
        await inst_manager.disconnect(name)
        await asyncio.sleep(0.5)
        transport_override = _transport_override_from_request(
            req.instrument.transport_host,
            req.instrument.transport_port,
        )
        inst = await inst_manager.connect(name, transport_override=transport_override)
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
        current_wifi_standard: str | None = None
        # 仅供同一 Band + DL/UL 信道的后续场景复用；切换信道不得沿用，
        # 否则会把一个频点的灵敏度误用于另一个频点。
        previous_final_point_by_channel: dict[tuple[str, int, int], float] = {}
        force_reconnect = True
        wifi_force_full_setup = False
        wifi_channels_blocked: set[tuple[str, int, int]] = set()
        wifi_channel_sweep_ok: set[tuple[str, int, int]] = set()
        completed_channels = 0
        tech = str(req.technology or "LTE").strip().upper()
        for task in matrix_tasks:
            await lab_run_control.checkpoint(test_run_id)
            channel_key = (
                str(task["band"]),
                int(task["dl_channel"]),
                int(task["ul_channel"]),
            )
            if current_key is not None and channel_key != current_key:
                completed_channels += 1
                every_n = max(1, int(req.cooldown_every_channels))
                if (
                    req.cooldown_enabled
                    and completed_channels > 0
                    and completed_channels % every_n == 0
                ):
                    await _matrix_phone_cooldown_rest(
                        phone_serial=phone_serial,
                        rest_minutes=float(req.cooldown_rest_minutes),
                        test_run_id=test_run_id,
                        completed_channels=completed_channels,
                        next_band=str(task["band"]),
                        next_dl=int(task["dl_channel"]),
                        next_ul=int(task["ul_channel"]),
                    )
                    force_reconnect = True
                    wifi_force_full_setup = True
            if tech == "WIFI" and channel_key in wifi_channels_blocked:
                db = SessionLocal()
                try:
                    log_run_event(
                        db,
                        test_run_id,
                        "system",
                        "matrix_wifi_channel_skipped",
                        level="warning",
                        payload={
                            "band": task["band"],
                            "dl_channel": task["dl_channel"],
                            "ul_channel": task["ul_channel"],
                            "scenario": task["scenario"],
                            "reason": "本信道 WiFi 关联未建立，跳过剩余场景",
                        },
                    )
                finally:
                    db.close()
                results.append(
                    {
                        "band": task["band"],
                        "dl_channel": task["dl_channel"],
                        "ul_channel": task["ul_channel"],
                        "scenario": task["scenario"],
                        "ok": False,
                        "skipped": True,
                        "error": "本信道 WiFi 关联未建立，跳过剩余场景",
                    }
                )
                continue
            configured_start_dbm = float(req.sweep_start_dbm)
            previous_final_point = previous_final_point_by_channel.get(channel_key)
            offset_db = float(req.inter_scenario_start_offset_db)
            scenario_start_dbm = (
                configured_start_dbm
                if previous_final_point is None
                else min(
                    float(req.instrument.output_level_dbm),
                    float(previous_final_point) + offset_db,
                )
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
                sweep_start_dbm=scenario_start_dbm,
                inter_scenario_olvl_dbm=(
                    scenario_start_dbm if previous_final_point is not None else None
                ),
                inter_scenario_start_offset_db=(
                    offset_db if previous_final_point is not None else None
                ),
                inter_scenario_start_bump_max=(
                    int(req.inter_scenario_start_bump_max)
                    if previous_final_point is not None
                    else 0
                ),
                sweep_stop_dbm=float(req.sweep_stop_dbm or -120.0),
                sweep_step_db=float(req.sweep_step_db),
                measurements_per_step=int(req.measurements_per_step),
                debounce_repeat_count=int(req.debounce_repeat_count),
                wait_registration_s=float(req.wait_registration_s),
                recovery_profile=req.recovery_profile,
                link_lost_retries=default_link_lost_retries(
                    str(req.technology or task.get("technology") or "LTE")
                ),
                stabilisation_delay_s=max(0.0, float(req.stabilisation_delay_s)),
                scenario=str(task["scenario"]),
                is_reference=bool(task.get("is_reference")),
                phone_state=dict(task.get("phone_state") or {}),
                channel_label=task.get("channel_label"),
                technology=str(req.technology or task.get("technology") or "LTE"),
                test_loop_mode=str(req.test_loop_mode or "MODE1"),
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

            if previous_final_point is not None:
                db = SessionLocal()
                try:
                    log_run_event(
                        db,
                        test_run_id,
                        "system",
                        "matrix_scenario_start_power_reused",
                        payload={
                            "band": task["band"],
                            "dl_channel": task["dl_channel"],
                            "ul_channel": task["ul_channel"],
                            "scenario": task["scenario"],
                            "previous_final_point_dbm": previous_final_point,
                            "start_power_dbm": scenario_start_dbm,
                            "offset_db": offset_db,
                        },
                    )
                finally:
                    db.close()

            max_scenario_retries = max(1, int(req.matrix_scenario_retries))
            result = None
            task_succeeded = False
            scenario_attempt = 0
            setup_error: str | None = None
            base_scenario_start_dbm = scenario_start_dbm
            inter_scenario_bump_extra = 0

            for scenario_attempt in range(1, max_scenario_retries + 1):
                await lab_run_control.checkpoint(test_run_id)
                if (
                    previous_final_point is not None
                    and inter_scenario_bump_extra > 0
                    and offset_db > 0
                ):
                    bumped_scenario_start = min(
                        float(req.instrument.output_level_dbm),
                        base_scenario_start_dbm
                        + inter_scenario_bump_extra * offset_db,
                    )
                    cfg = replace(
                        cfg,
                        sweep_start_dbm=bumped_scenario_start,
                        inter_scenario_olvl_dbm=bumped_scenario_start,
                    )
                    db = SessionLocal()
                    try:
                        log_run_event(
                            db,
                            test_run_id,
                            "system",
                            "matrix_scenario_start_power_bumped",
                            payload={
                                "band": task["band"],
                                "dl_channel": task["dl_channel"],
                                "ul_channel": task["ul_channel"],
                                "scenario": task["scenario"],
                                "attempt": scenario_attempt,
                                "base_start_dbm": base_scenario_start_dbm,
                                "start_power_dbm": bumped_scenario_start,
                                "bump_extra": inter_scenario_bump_extra,
                                "offset_db": offset_db,
                            },
                        )
                    finally:
                        db.close()
                if scenario_attempt > 1:
                    db = SessionLocal()
                    try:
                        log_run_event(
                            db,
                            test_run_id,
                            "system",
                            "matrix_scenario_retry",
                            level="warning",
                            payload={
                                "band": task["band"],
                                "dl_channel": task["dl_channel"],
                                "ul_channel": task["ul_channel"],
                                "scenario": task["scenario"],
                                "attempt": scenario_attempt,
                                "max_attempts": max_scenario_retries,
                                "previous_error": getattr(result, "error", None) or setup_error,
                            },
                        )
                    finally:
                        db.close()
                    force_reconnect = True
                    if tech == "WIFI":
                        wifi_force_full_setup = True
                        cfg = replace(
                            cfg,
                            reuse_registered_cell=False,
                            wifi_channel_prepared=False,
                            wifi_skip_phone_connect=False,
                            wifi_force_phone_reconnect=True,
                        )
                    await asyncio.sleep(2.0)

                need_channel_setup = (
                    force_reconnect
                    or current_key != channel_key
                    or scenario_attempt > 1
                )
                setup_error = None
                standard_changed = False

                if need_channel_setup:
                    connected = True
                    connection_state: dict[str, Any] = {}
                    if tech == "WIFI":
                        standard_changed = (
                            current_wifi_standard is not None
                            and normalize_wifi_standard(str(task["band"]))
                            != normalize_wifi_standard(current_wifi_standard)
                        )
                        try:
                            connected, connection_state, cfg = await _ensure_matrix_wifi_channel(
                                inst,
                                runner,
                                cfg,
                                first_channel=current_key is None,
                                standard_changed=standard_changed,
                                timeout_s=(
                                    INITIAL_HANDSHAKE_TIMEOUT_S
                                    if current_key is None or wifi_force_full_setup or standard_changed
                                    else CHANNEL_SWITCH_TIMEOUT_S
                                ),
                                force_full_setup=wifi_force_full_setup or standard_changed,
                            )
                        except Exception as exc:
                            setup_error = str(exc)
                            db = SessionLocal()
                            try:
                                log_run_event(
                                    db,
                                    test_run_id,
                                    "system",
                                    "matrix_channel_setup_failed",
                                    level="error",
                                    payload={
                                        "band": task["band"],
                                        "dl_channel": task["dl_channel"],
                                        "ul_channel": task["ul_channel"],
                                        "scenario": task["scenario"],
                                        "error": setup_error,
                                        "standard_changed": standard_changed,
                                        "attempt": scenario_attempt,
                                        "max_attempts": max_scenario_retries,
                                    },
                                )
                            finally:
                                db.close()
                            force_reconnect = True
                            wifi_force_full_setup = True
                            if scenario_attempt < max_scenario_retries:
                                continue
                            break
                        wifi_force_full_setup = False
                    else:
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
                            level="info" if connected else "warning",
                            payload={
                                **connection_state,
                                "attempt": scenario_attempt,
                                "max_attempts": max_scenario_retries,
                            },
                        )
                    finally:
                        db.close()
                    if tech != "WIFI" and not connected:
                        setup_error = (
                            "换信道后未能建立业务连接："
                            f"{task['band']} DL{task['dl_channel']} "
                            f"UL{task['ul_channel']} state={connection_state}"
                        )
                        force_reconnect = True
                        if scenario_attempt < max_scenario_retries:
                            continue
                        break
                    current_key = channel_key
                    if tech == "WIFI":
                        current_wifi_standard = normalize_wifi_standard(str(task["band"]))
                    force_reconnect = False
                elif tech == "WIFI":
                    cfg = replace(
                        cfg,
                        reuse_registered_cell=True,
                        wifi_channel_prepared=True,
                        wifi_skip_phone_connect=True,
                    )

                result = await runner.run(inst, cfg)
                if _matrix_task_obtained_sensitivity(result):
                    task_succeeded = True
                    break

                db = SessionLocal()
                try:
                    log_run_event(
                        db,
                        test_run_id,
                        "system",
                        "matrix_scenario_attempt_failed",
                        level="warning",
                        payload={
                            "band": task["band"],
                            "dl_channel": task["dl_channel"],
                            "ul_channel": task["ul_channel"],
                            "scenario": task["scenario"],
                            "attempt": scenario_attempt,
                            "max_attempts": max_scenario_retries,
                            "error": result.error,
                            "will_retry": scenario_attempt < max_scenario_retries,
                        },
                    )
                finally:
                    db.close()

                if _is_first_point_fail_error(getattr(result, "error", None)):
                    bumps_used = _matrix_search_bump_count(
                        getattr(result, "steps", None) or []
                    )
                    inter_scenario_bump_extra += max(1, bumps_used + 1)

                if tech == "WIFI":
                    force_reconnect = True
                    wifi_force_full_setup = True
                else:
                    force_reconnect = True

                if scenario_attempt >= max_scenario_retries:
                    break

            if setup_error and not task_succeeded:
                results.append(
                    {
                        "band": task["band"],
                        "dl_channel": task["dl_channel"],
                        "ul_channel": task["ul_channel"],
                        "scenario": task["scenario"],
                        "ok": False,
                        "error": setup_error,
                        "attempt": scenario_attempt,
                        "max_attempts": max_scenario_retries,
                        "retried": scenario_attempt > 1,
                    }
                )
                if standard_changed or is_wifi_initial_association_error(setup_error):
                    wifi_channels_blocked.add(channel_key)
                force_reconnect = True
                wifi_force_full_setup = True
                db = SessionLocal()
                try:
                    log_run_event(
                        db,
                        test_run_id,
                        "system",
                        "matrix_task_failed",
                        level="warning",
                        payload={**results[-1], "skipped": True, "retries_exhausted": True},
                    )
                finally:
                    db.close()
                continue

            if result is None:
                continue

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
                    "attempt": scenario_attempt,
                    "max_attempts": max_scenario_retries,
                    "retried": scenario_attempt > 1,
                }
            )
            if not task_succeeded:
                if tech == "WIFI" and (
                    is_wifi_initial_association_error(result.error)
                    or (
                        is_wifi_link_lost_error(result.error)
                        and channel_key not in wifi_channel_sweep_ok
                    )
                ):
                    wifi_channels_blocked.add(channel_key)
                    force_reconnect = True
                    wifi_force_full_setup = True
                elif tech == "WIFI" and is_wifi_link_lost_error(result.error):
                    force_reconnect = True
                    wifi_force_full_setup = True
                elif tech != "WIFI":
                    force_reconnect = True
                db = SessionLocal()
                try:
                    log_run_event(
                        db,
                        test_run_id,
                        "system",
                        "matrix_task_failed",
                        level="warning",
                        payload={**results[-1], "skipped": True, "retries_exhausted": True},
                    )
                finally:
                    db.close()
                continue
            wifi_channel_sweep_ok.add(channel_key)
            if result.sweep_data:
                final_point = result.sweep_data[-1].get("power_dbm")
                if final_point is not None:
                    previous_final_point_by_channel[channel_key] = float(final_point)
            elif result.sensitivity is not None:
                previous_final_point_by_channel[channel_key] = float(result.sensitivity)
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


def _build_lab_step_setup(name: str, req: LabStepRequest):
    tech = str(req.technology or "LTE").strip().upper()
    if tech == "WIFI":
        standard = str(req.wifi_standard or req.band or WIFI_DEFAULT_STANDARD).strip()
        channel = int(req.wifi_channel or req.dl_channel or WIFI_DEFAULT_CHANNEL)
        tc: dict[str, Any] = {
            "technology": "WIFI",
            "output_level_dbm": req.instrument.output_level_dbm,
            "ext_loss": req.instrument.ext_loss,
            "dl_channel": channel,
            "ul_channel": channel,
            "bandwidth_mhz": 20.0,
        }
        return build_wifi_instrument_setup(name, standard, channel, tc)

    band = req.band
    dl = req.dl_channel
    ul = req.ul_channel
    if tech == "WCDMA":
        band = band or WCDMA_DEFAULT_BAND
        if dl is None:
            dl = WCDMA_DEFAULT_DL
        if ul is None:
            ul = WCDMA_DEFAULT_UL
    elif tech == "GSM":
        band = band or GSM_DEFAULT_BAND
        if dl is None:
            dl = GSM_DEFAULT_CHANNEL
        if ul is None:
            ul = GSM_DEFAULT_CHANNEL
    tc: dict[str, Any] = {
        "technology": tech,
        "output_level_dbm": req.instrument.output_level_dbm,
        "ext_loss": req.instrument.ext_loss,
    }
    if dl is not None:
        tc["dl_channel"] = int(dl)
    if ul is not None:
        tc["ul_channel"] = int(ul)
    if tech == "WCDMA":
        tc["bandwidth_mhz"] = 5.0
    return build_instrument_setup(name, band, tc)


def _render_step_commands(inst, meta: dict, setup, req: LabStepRequest | None = None) -> list[str]:
    if not hasattr(inst, "_render_commands"):
        return []

    tech = str((req.technology if req else None) or getattr(setup, "technology", None) or "LTE").upper()
    band_ind = "AUTO"
    band_num = 0
    gsm_band = "GSM850"
    gsm_syscmb = "DCS1800"
    if tech == "GSM" or (hasattr(inst, "_is_gsm_profile") and inst._is_gsm_profile()):
        if hasattr(inst, "_gsm_band_tokens"):
            gsm_band, gsm_syscmb = inst._gsm_band_tokens(setup.band)
    else:
        if hasattr(inst, "_band_indicator"):
            try:
                band_ind = inst._band_indicator(setup.band)
            except Exception:
                band_ind = "AUTO"
        try:
            band_num = _band_num(setup.band)
        except Exception:
            band_num = 0

    ms_power = 15
    ilvl_dbm = 35.0
    lac = "003E"
    lbtype = "FAST"
    profile = getattr(inst, "_profile", {}) or {}
    if profile:
        ms_power = int(profile.get("default_ms_power_level", ms_power))
        by_band = profile.get("ms_power_level_by_band") or {}
        if isinstance(by_band, dict):
            for key in (
                str(getattr(setup, "band", "") or "").strip().upper(),
                str(gsm_band or "").strip().upper(),
            ):
                if key in by_band and by_band[key] is not None:
                    ms_power = int(by_band[key])
                    break
        ilvl_dbm = float(profile.get("default_ilvl_dbm", ilvl_dbm))
        lac = str(profile.get("default_lac", lac))
        lbtype = str(profile.get("default_lbtype", lbtype))

    kwargs = {
        "band_num": band_num,
        "band_ind": band_ind,
        "gsm_band": gsm_band,
        "gsm_syscmb": gsm_syscmb,
        "ul_channel": setup.ul_channel,
        "dl_channel": setup.dl_channel,
        "channel": int(getattr(req, "wifi_channel", None) or setup.dl_channel or WIFI_DEFAULT_CHANNEL),
        "wifi_standard": str(getattr(req, "wifi_standard", None) or setup.band or WIFI_DEFAULT_STANDARD),
        "bandwidth_label": f"{int(setup.bandwidth_mhz or 5)}MHZ",
        "power_dbm": float(setup.output_level_dbm or -55.0),
        "sim_model": setup.sim_model or "",
        "ext_loss_ul_db": setup.ext_loss_ul_db or 0,
        "ext_loss_dl_db": setup.ext_loss_dl_db or 0,
        "expected_pep_dbm": float(profile.get("expected_pep_dbm", 30)),
        "test_loop_mode": str((req.test_loop_mode if req else None) or "MODE1").upper(),
        "measurements_per_step": int(req.measurements_per_step) if req else 10000,
        "packet_count": int(req.measurements_per_step) if req else 1000,
        "ber_limit_pct": (
            round(float(req.target_bler) * 100.0, 4) if req is not None else 0.1
        ),
        "ms_power_level": ms_power,
        "ilvl_dbm": ilvl_dbm,
        "lac": lac,
        "lbtype": lbtype,
    }

    commands: list[str] = []
    keys = meta.get("profile_keys")
    if keys:
        for key in keys:
            if key == "set_bandwidth" and (
                not setup.bandwidth_mhz or not inst._render_commands(key, **kwargs)
            ):
                continue
            commands.extend(inst._render_commands(key, **kwargs))
        return commands

    key = meta.get("profile_key")
    if not key:
        return []

    if key == "set_standard" and tech == "WIFI":
        std = kwargs["wifi_standard"]
        if hasattr(inst, "render_wifi_standard_commands"):
            return inst.render_wifi_standard_commands(std)
        return inst._render_commands(inst._wifi_standard_key(std)) if hasattr(inst, "_wifi_standard_key") else []

    if key == "set_channel" and tech == "WIFI":
        return inst._render_commands("set_channel", channel=kwargs["channel"])

    if key == "set_sim_model" and not setup.sim_model:
        return []
    if key == "set_ext_loss" and (
        setup.ext_loss_ul_db is None or setup.ext_loss_dl_db is None
    ):
        return []
    if key == "set_bandwidth" and not inst._render_commands(key, **kwargs):
        return []

    commands = inst._render_commands(key, **kwargs)
    if not commands and key in {"select_wcdma", "select_rat"} and tech == "WCDMA":
        return ["STDSEL WCDMA"]
    if not commands and key in {"select_gsm", "select_rat"} and tech == "GSM":
        return ["STDSEL GSM"]
    return commands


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
