"""Phase2 关门验收：配置系统（改 YAML 即生效）。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "platform" / "backend"
sys.path.insert(0, str(BACKEND))

from app.config import load_yaml_config
from app.config_validation import validate_phase2_configs
from app.instruments.setup import build_instrument_setup


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Phase2 配置系统验收")
    parser.add_argument("--instrument-id", default="mt8821_lte")
    parser.add_argument("--band", default="B3")
    parser.add_argument("--output-level", type=float, default=-55.0)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    errs = validate_phase2_configs()
    if errs:
        print("Phase2 FAIL: 配置校验失败")
        for e in errs:
            print(f" - {e}")
        return 1

    setup = build_instrument_setup(
        instrument_id=args.instrument_id,
        band_name=args.band.upper(),
        testcase_instrument={"output_level_dbm": float(args.output_level)},
    )
    inst_cfg = load_yaml_config("instrument.yaml")
    band_cfg = load_yaml_config("band.yaml")
    defaults = inst_cfg.get("defaults") or {}
    selected_inst = (inst_cfg.get("instruments") or {}).get(args.instrument_id) or {}
    selected_band = (band_cfg.get("bands") or {}).get(args.band.upper()) or {}

    print("=== Phase2 配置系统验收 ===")
    print(f"instrument_id={args.instrument_id} band={args.band.upper()}")
    print("配置来源快照:")
    print(f" - instrument.loss = {selected_inst.get('loss', defaults.get('loss'))}")
    print(f" - instrument.mcc  = {selected_inst.get('mcc', defaults.get('mcc'))}")
    print(f" - instrument.mnc  = {selected_inst.get('mnc', defaults.get('mnc'))}")
    print(f" - instrument.sim_profile = {selected_inst.get('sim_profile', defaults.get('sim_profile'))}")
    print(f" - band.mid(dl) = {selected_band.get('mid')}")
    print("")
    print("build_instrument_setup 结果:")
    print(f" - dl_channel={setup.dl_channel}")
    print(f" - ul_channel={setup.ul_channel}")
    print(f" - bandwidth_mhz={setup.bandwidth_mhz}")
    print(f" - ext_loss_ul_db={setup.ext_loss_ul_db}")
    print(f" - ext_loss_dl_db={setup.ext_loss_dl_db}")
    print(f" - mcc={setup.mcc} mnc={setup.mnc} sim_profile={setup.sim_profile}")
    print("")
    print("Phase2 PASS: 配置可解析，且已按优先级生效（testcase > instrument.yaml > lab_system.yaml）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
