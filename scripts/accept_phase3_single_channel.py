"""Phase3 关门验收：单信道端到端自动探底（手机+仪表+SearchEngine）。

通过标准：
- 全流程步骤均成功（phone_baseline → attach → start_call → search → teardown）
- 输出 {sensitivity, bler}
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "platform" / "backend"
sys.path.insert(0, str(BACKEND))

from app.config import load_yaml_config
from app.instruments.manager import InstrumentManager
from app.test_engine.channel_runner import ChannelRunConfig, SingleChannelRunner

DEFAULT_PROFILE = "b3_m_step1"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Phase3 单信道 E2E 验收")
    parser.add_argument("--profile", default=DEFAULT_PROFILE)
    parser.add_argument("--phone-serial", required=True, help="ADB 手机 serial")
    parser.add_argument("--runs", type=int, default=1, help="连续次数（稳定性验证用）")
    return parser.parse_args()


def load_profile(name: str) -> dict:
    cfg = load_yaml_config("acceptance_step1.yaml")
    merged = {**(cfg.get("defaults") or {}), **(cfg.get("profiles") or {}).get(name, {})}
    if not merged.get("band"):
        raise ValueError(f"未找到 profile: {name}")
    return merged


async def main() -> int:
    args = parse_args()
    profile = load_profile(args.profile)
    mgr = InstrumentManager()
    instrument_id = str(profile.get("instrument_id", "mt8821_lte"))
    runner = SingleChannelRunner()
    results: list[dict] = []

    cfg = ChannelRunConfig(
        instrument_id=instrument_id,
        band=str(profile["band"]).upper(),
        phone_serial=args.phone_serial,
        output_level_dbm=float(profile.get("output_level_dbm", -55.0)),
        ext_loss_ul_db=float(profile.get("ext_loss_ul_db", 25.0)),
        ext_loss_dl_db=float(profile.get("ext_loss_dl_db", 25.0)),
        dl_channel=int(profile["dl_channel"]) if profile.get("dl_channel") else None,
        ul_channel=int(profile["ul_channel"]) if profile.get("ul_channel") else None,
        wait_registration_s=float(profile.get("attach_timeout_s", 60.0)),
        measurements_per_step=int(profile.get("measurements_per_step", 100)),
    )

    try:
        inst = await mgr.connect(instrument_id)
        for i in range(1, int(args.runs) + 1):
            print(f"\n=== E2E Run {i}/{args.runs} ===")
            result = await runner.run(inst, cfg)
            payload = {
                "sensitivity": result.sensitivity,
                "bler": result.bler,
                "ok": result.ok,
            }
            print(f"  输出: {payload}")
            print(f"  步骤: {json.dumps(result.steps, ensure_ascii=False)}")
            if not result.ok:
                print(f"  错误: {result.error}")
            results.append(payload)
    finally:
        await mgr.disconnect(instrument_id)

    ok_rows = [r for r in results if r.get("ok")]
    if len(ok_rows) < int(args.runs):
        print(f"\nPhase3 FAIL: 成功 {len(ok_rows)}/{args.runs}")
        return 1

    print("\nPhase3 PASS: 单信道 E2E 自动探底完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
