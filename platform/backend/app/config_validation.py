"""Phase2 配置校验（band.yaml / instrument.yaml）。"""

from __future__ import annotations

from functools import lru_cache

from app.config import load_yaml_config


def _is_number(v) -> bool:
    return isinstance(v, (int, float))


@lru_cache(maxsize=1)
def validate_phase2_configs() -> list[str]:
    """返回配置错误列表；空列表表示通过。"""
    errors: list[str] = []

    band_cfg = load_yaml_config("band.yaml")
    bands = band_cfg.get("bands")
    if not isinstance(bands, dict) or not bands:
        errors.append("band.yaml 缺少 bands 映射")
    else:
        for name, cfg in bands.items():
            if not isinstance(cfg, dict):
                errors.append(f"band.yaml: {name} 配置必须是对象")
                continue
            for key in ("low", "mid", "high"):
                if key not in cfg or not _is_number(cfg.get(key)):
                    errors.append(f"band.yaml: {name}.{key} 缺失或不是数字")
            bw = cfg.get("bandwidth_mhz")
            if bw is not None and not _is_number(bw):
                errors.append(f"band.yaml: {name}.bandwidth_mhz 必须是数字")

    inst_cfg = load_yaml_config("instrument.yaml")
    defaults = inst_cfg.get("defaults") or {}
    instruments = inst_cfg.get("instruments")
    if not isinstance(instruments, dict) or not instruments:
        errors.append("instrument.yaml 缺少 instruments 映射")
    for section_name, sec in (("defaults", defaults),):
        if not isinstance(sec, dict):
            errors.append(f"instrument.yaml: {section_name} 必须是对象")
    for inst_id, sec in (instruments or {}).items():
        if not isinstance(sec, dict):
            errors.append(f"instrument.yaml: instruments.{inst_id} 必须是对象")
            continue
        loss = sec.get("loss", defaults.get("loss"))
        if loss is not None and not _is_number(loss):
            errors.append(f"instrument.yaml: instruments.{inst_id}.loss 必须是数字")
        for key in ("mcc", "mnc", "sim_profile"):
            val = sec.get(key, defaults.get(key))
            if val is not None and not isinstance(val, str):
                errors.append(f"instrument.yaml: instruments.{inst_id}.{key} 必须是字符串")

    return errors
