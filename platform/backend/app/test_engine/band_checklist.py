"""NT Desense Checklist 频段参数（带宽/扫频策略）。"""

from app.config import load_yaml_config
from app.test_engine.bands import BandConfig


def _from_phase2_band_yaml(band_name: str) -> dict:
    """Phase2 标准配置：band.yaml（优先）。"""
    data = load_yaml_config("band.yaml")
    bands = data.get("bands") or {}
    cfg = bands.get(band_name.upper()) or {}
    if not cfg:
        return {}
    # 统一映射为现有 checklist 口径，兼容旧代码
    out = dict(cfg)
    if "mid" in cfg and "dl_channel" not in out:
        out["dl_channel"] = int(cfg["mid"])
    if "ul_mid" in cfg and "ul_channel" not in out:
        out["ul_channel"] = int(cfg["ul_mid"])
    if "low" in cfg and "dl_channel_start" not in out:
        out["dl_channel_start"] = int(cfg["low"])
    if "high" in cfg and "dl_channel_end" not in out:
        out["dl_channel_end"] = int(cfg["high"])
    if "ul_low" in cfg and "ul_channel_start" not in out:
        out["ul_channel_start"] = int(cfg["ul_low"])
    if "ul_high" in cfg and "ul_channel_end" not in out:
        out["ul_channel_end"] = int(cfg["ul_high"])
    return out


def get_checklist_lte_band(band_name: str) -> dict:
    phase2 = _from_phase2_band_yaml(band_name)
    if phase2:
        return phase2
    data = load_yaml_config("band_checklist_nt.yaml")
    lte = data.get("lte") or {}
    return dict(lte.get(band_name.upper(), {}))


def get_checklist_bandwidth_mhz(band_name: str, fallback: float) -> float:
    cfg = get_checklist_lte_band(band_name)
    bw = cfg.get("bandwidth_mhz")
    if bw is None:
        return fallback
    return float(bw)


def get_checklist_channels(
    band_name: str, band_cfg: BandConfig
) -> tuple[int, int]:
    """优先使用 Checklist 中信道；否则回退 bands.py 默认值。"""
    cfg = get_checklist_lte_band(band_name)
    dl = cfg.get("dl_channel", band_cfg.dl_earfcn)
    ul = cfg.get("ul_channel", band_cfg.ul_earfcn)
    return int(dl), int(ul)


def get_checklist_scan_range(
    band_name: str, dl_fallback: int, ul_fallback: int, step_fallback: int = 50
) -> tuple[int, int, int, str]:
    """获取全信道扫描范围（优先 UL/TX；返回 start/end/step/channel_kind）。"""
    cfg = get_checklist_lte_band(band_name)
    ul_start = cfg.get("ul_channel_start")
    ul_end = cfg.get("ul_channel_end")
    dl_start = cfg.get("dl_channel_start")
    dl_end = cfg.get("dl_channel_end")
    step = cfg.get("channel_step", step_fallback)
    if ul_start is not None and ul_end is not None:
        return int(ul_start), int(ul_end), int(step), "ul"
    if dl_start is not None and dl_end is not None:
        return int(dl_start), int(dl_end), int(step), "dl"
    return int(ul_fallback), int(ul_fallback), int(step), "ul"
