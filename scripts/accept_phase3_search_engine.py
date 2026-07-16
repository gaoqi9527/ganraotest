"""Phase3 关门验收：SearchEngine 单信道连续探底。

通过标准（正式）：
- 每次输出统一结构 {sensitivity, bler}
- 10 次均成功完成探底
- 灵敏度波动 <= max_spread_db（默认 2.0 dB）

快验 --smoke：跑 1 次、轻量 BLER 参数，约 1~2 分钟/轮，仅验证功能不通关门。
"""

from __future__ import annotations

import argparse
import asyncio
import statistics
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "platform" / "backend"
sys.path.insert(0, str(BACKEND))

from app.config import load_yaml_config
from app.instruments.drivers.callbox.mt8821c import MT8821C
from app.instruments.manager import InstrumentManager
from app.instruments.setup import build_instrument_setup
from app.phone.controller import PhoneController

DEFAULT_PROFILE = "b3_m_step1"

# 快验默认：子帧减半、防抖 2 次、settle 1s，粗扫步进 3 dB
SMOKE_OVERRIDES = {
    "runs": 1,
    "measurements_per_step": 50,
    "debounce_repeat_count": 2,
    "sensitivity_settle_s": 1.0,
    "power_step_db": 3.0,
    "power_start_dbm": -80.0,
    "power_stop_dbm": -108.0,
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Phase3 SearchEngine 验收")
    parser.add_argument("--profile", default=DEFAULT_PROFILE)
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--max-spread-db", type=float, default=2.0)
    parser.add_argument("--phone-serial", default="")
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="快验：1 次探底、轻量参数，跳过波动门禁（约 1~2 分钟）",
    )
    return parser.parse_args()


def apply_mode(args: argparse.Namespace, runtime: dict) -> bool:
    """应用 --smoke 覆盖项，返回是否为快验模式。"""
    if not args.smoke:
        return False
    runtime.update(SMOKE_OVERRIDES)
    if args.runs == 10:
        args.runs = SMOKE_OVERRIDES["runs"]
    return True


def load_runtime(profile_name: str) -> dict:
    cfg = load_yaml_config("acceptance_step1.yaml")
    defaults = cfg.get("defaults") or {}
    profiles = cfg.get("profiles") or {}
    profile = profiles.get(profile_name) or {}
    if not profile:
        raise ValueError(f"未找到 profile: {profile_name}")
    merged = {**defaults, **profile}
    merged["instrument_id"] = str(merged.get("instrument_id", "mt8821_lte"))
    merged["band"] = str(merged.get("band", "B3")).upper()
    return merged


async def prepare_call(inst: MT8821C, runtime: dict, phone: PhoneController | None) -> None:
    tc_inst = {
        "output_level_dbm": float(runtime["output_level_dbm"]),
        "ext_loss": {
            "ul_db": float(runtime["ext_loss_ul_db"]),
            "dl_db": float(runtime["ext_loss_dl_db"]),
        },
        "dl_channel": int(runtime["dl_channel"]),
        "ul_channel": int(runtime["ul_channel"]),
    }
    setup = build_instrument_setup(runtime["instrument_id"], runtime["band"], tc_inst)
    await inst.apply_full_setup(setup, reset=False)
    if not await inst.wait_for_steady_registered(float(runtime.get("attach_timeout_s", 45.0))):
        if phone is not None:
            await phone.recover_network_registration()
        if not await inst.wait_for_steady_registered(float(runtime.get("attach_timeout_s", 45.0))):
            raise RuntimeError("驻网失败")
    inst._bler_session_ready = False
    await inst.refresh_call_status()
    await inst.start_call()
    if not await inst.wait_for_connected(30.0):
        raise RuntimeError("Start Call 未进入 Connected")


async def main() -> int:
    args = parse_args()
    runtime = load_runtime(args.profile)
    smoke = apply_mode(args, runtime)
    mgr = InstrumentManager()
    phone = PhoneController(serial=args.phone_serial) if args.phone_serial else None
    results: list[dict] = []

    try:
        inst = await mgr.connect(runtime["instrument_id"])
        if not isinstance(inst, MT8821C):
            print("错误：仪表不是 MT8821C")
            return 2

        if smoke:
            inst._profile["sensitivity_settle_s"] = float(runtime["sensitivity_settle_s"])
            print(
                "Phase3 快验(--smoke): "
                f"runs={args.runs} subframes={runtime['measurements_per_step']} "
                f"debounce={runtime['debounce_repeat_count']} settle={runtime['sensitivity_settle_s']}s "
                f"step={runtime['power_step_db']}dB"
            )
            print("  说明：仅验证 SearchEngine 能跑通并输出 {sensitivity, bler}，不作正式关门")
        else:
            print(f"Phase3 正式验收: profile={args.profile} runs={args.runs} max_spread={args.max_spread_db} dB")

        for i in range(1, int(args.runs) + 1):
            print(f"\n=== Run {i}/{args.runs} ===")
            t0 = time.monotonic()
            try:
                await prepare_call(inst, runtime, phone)
                sens = await inst.measure_sensitivity(
                    target_bler=float(runtime.get("target_bler", 0.05)),
                    start_power=float(runtime.get("power_start_dbm", -80.0)),
                    stop_power=float(runtime.get("power_stop_dbm", -110.0)),
                    step=float(runtime.get("power_step_db", 2.0)),
                    measurements_per_step=int(runtime["measurements_per_step"]),
                    debounce_repeat_count=int(runtime.get("debounce_repeat_count", 3)),
                )
                payload = {"sensitivity": sens.sensitivity_dbm, "bler": sens.achieved_bler}
                results.append(payload)
                elapsed = time.monotonic() - t0
                print(f"  输出: {payload}  耗时: {elapsed:.0f}s")
            except Exception as exc:
                print(f"  FAIL: {exc}")
                results.append({"sensitivity": None, "bler": None, "error": str(exc)})
            finally:
                try:
                    await inst.end_call()
                    await inst.teardown_round()
                except Exception:
                    pass

        ok_rows = [r for r in results if r.get("sensitivity") is not None]
        if len(ok_rows) < int(args.runs):
            print(f"\nPhase3 FAIL: 成功 {len(ok_rows)}/{args.runs}")
            return 1

        values = [float(r["sensitivity"]) for r in ok_rows]
        spread = max(values) - min(values) if len(values) > 1 else 0.0
        stdev = statistics.pstdev(values) if len(values) > 1 else 0.0
        print("\n=== 统计 ===")
        if len(values) > 1:
            print(f"  sensitivity: min={min(values):.2f} max={max(values):.2f} spread={spread:.2f} dB")
            print(f"  stdev={stdev:.3f} dB")
        for i, r in enumerate(ok_rows, start=1):
            print(f"  #{i}: {r}")

        if smoke:
            print("\nPhase3 SMOKE OK: 功能验证通过（正式关门请去掉 --smoke 跑 10 次）")
            return 0

        if spread > float(args.max_spread_db):
            print(f"\nPhase3 FAIL: 波动 {spread:.2f} dB 超过门限 {args.max_spread_db} dB")
            return 1

        print("\nPhase3 PASS: SearchEngine 连续探底稳定，输出结构统一")
        return 0
    finally:
        try:
            await mgr.disconnect(runtime["instrument_id"])
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
