"""仪表配置合并：实验室固定项 + 测试用例可变项。"""

from dataclasses import dataclass

from app.config import load_yaml_config
from app.config_validation import validate_phase2_configs
from app.test_engine.band_checklist import (
    get_checklist_bandwidth_mhz,
    get_checklist_channels,
)
from app.test_engine.bands import BandConfig, get_band


@dataclass
class InstrumentSetup:
    """一次频段测试前的完整仪表配置。"""

    technology: str
    band: str
    dl_channel: int
    ul_channel: int
    bandwidth_mhz: float
    output_level_dbm: float | None
    mcc: str | None = None
    mnc: str | None = None
    sim_profile: str | None = None
    sim_model: str | None = None
    auth: bool | None = None
    tac: int | None = None
    cell_id: int | None = None
    ext_loss_ul_db: float | None = None
    ext_loss_dl_db: float | None = None
    # WCDMA W6：BER Upper Limit（单位 %）；LTE 可忽略
    ber_limit_pct: float | None = None
    test_loop_mode: str | None = None


def resolve_instrument_id(name_or_id: str) -> str:
    """将 UI 显示名（如 MT8821 (LTE)）解析为 instruments.yaml 的 id。"""
    lab = load_yaml_config("instruments.yaml")
    instruments = lab.get("instruments") or {}
    if name_or_id in instruments:
        return name_or_id
    for inst_id, cfg in instruments.items():
        if cfg.get("name") == name_or_id:
            return inst_id
    return name_or_id


def _system_value(system: dict, key: str, default=None):
    """仅读取 lab_system.yaml 中的固定项。"""
    val = system.get(key)
    if val is None or val == "":
        return default
    return val


def _phase2_instrument_config(instrument_id: str) -> dict:
    """Phase2 标准配置：instrument.yaml（优先），未命中时返回空。"""
    cfg = load_yaml_config("instrument.yaml")
    defaults = cfg.get("defaults") or {}
    insts = cfg.get("instruments") or {}
    inst_cfg = insts.get(instrument_id) or {}
    return {**defaults, **inst_cfg}


def build_wifi_instrument_setup(
    instrument_id: str,
    wifi_standard: str,
    channel: int,
    testcase_instrument: dict | None = None,
) -> InstrumentSetup:
    """WiFi 专用 setup（不依赖蜂窝 band.yaml）。"""
    instrument_id = resolve_instrument_id(instrument_id)
    phase2_inst = _phase2_instrument_config(instrument_id)
    lab = load_yaml_config("lab_system.yaml")
    system = (lab.get("instruments") or {}).get(instrument_id) or {}
    tc = testcase_instrument or {}
    ext_tc = tc.get("ext_loss") or {}
    default_loss = phase2_inst.get("loss")
    std = str(wifi_standard or "802.11a").strip()
    ch = int(channel)
    return InstrumentSetup(
        technology="WIFI",
        band=std,
        dl_channel=ch,
        ul_channel=ch,
        bandwidth_mhz=float(tc.get("bandwidth_mhz") or 20.0),
        output_level_dbm=tc.get("output_level_dbm"),
        mcc=phase2_inst.get("mcc") or _system_value(system, "mcc"),
        mnc=phase2_inst.get("mnc") or _system_value(system, "mnc"),
        sim_profile=phase2_inst.get("sim_profile") or _system_value(system, "sim_profile"),
        sim_model=phase2_inst.get("sim_model") or _system_value(system, "sim_model"),
        auth=_system_value(system, "auth"),
        tac=_system_value(system, "tac"),
        cell_id=_system_value(system, "cell_id"),
        ext_loss_ul_db=ext_tc.get("ul_db", default_loss),
        ext_loss_dl_db=ext_tc.get("dl_db", default_loss),
    )


def build_instrument_setup(
    instrument_id: str,
    band_name: str,
    testcase_instrument: dict | None = None,
) -> InstrumentSetup:
    """合并 lab_system.yaml（固定）与测试计划 instrument 段（可变）。"""
    errors = validate_phase2_configs()
    if errors:
        raise ValueError("Phase2 配置校验失败: " + " | ".join(errors))

    instrument_id = resolve_instrument_id(instrument_id)
    phase2_inst = _phase2_instrument_config(instrument_id)
    lab = load_yaml_config("lab_system.yaml")
    system = (lab.get("instruments") or {}).get(instrument_id) or {}
    tc = testcase_instrument or {}
    if str(tc.get("technology") or "").upper() == "WIFI":
        ch = int(tc.get("dl_channel") or tc.get("channel") or 36)
        return build_wifi_instrument_setup(instrument_id, band_name, ch, tc)

    band_cfg: BandConfig = get_band(band_name)
    ext_tc = tc.get("ext_loss") or {}
    default_loss = phase2_inst.get("loss")

    dl_default, ul_default = get_checklist_channels(band_name, band_cfg)
    dl = tc.get("dl_channel", dl_default)
    ul = tc.get("ul_channel", ul_default)
    bw = tc.get("bandwidth_mhz")
    if bw is None:
        bw = get_checklist_bandwidth_mhz(band_name, band_cfg.bandwidth_mhz)

    # Phase2 优先级：testcase > instrument.yaml > lab_system.yaml
    return InstrumentSetup(
        technology=str(tc.get("technology") or band_cfg.technology),
        band=band_name,
        dl_channel=int(dl),
        ul_channel=int(ul),
        bandwidth_mhz=float(bw),
        output_level_dbm=tc.get("output_level_dbm"),
        mcc=phase2_inst.get("mcc") or _system_value(system, "mcc"),
        mnc=phase2_inst.get("mnc") or _system_value(system, "mnc"),
        sim_profile=phase2_inst.get("sim_profile") or _system_value(system, "sim_profile"),
        sim_model=phase2_inst.get("sim_model") or _system_value(system, "sim_model"),
        auth=_system_value(system, "auth"),
        tac=_system_value(system, "tac"),
        cell_id=_system_value(system, "cell_id"),
        ext_loss_ul_db=ext_tc.get("ul_db", default_loss),
        ext_loss_dl_db=ext_tc.get("dl_db", default_loss),
        ber_limit_pct=(
            float(tc["ber_limit_pct"]) if tc.get("ber_limit_pct") is not None else None
        ),
        test_loop_mode=(
            str(tc["test_loop_mode"]).strip().upper()
            if tc.get("test_loop_mode")
            else None
        ),
    )
