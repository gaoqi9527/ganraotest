"""MT8821C Start Call 定点诊断脚本（配置驱动）。

用途：
- 已驻网（CALLSTATIC=2）时验证 CALLSA 能否进入 Connected（CALLSTAT/CALLSTATIC=6）
- 连续打印 CALLSTAT / CALLSTATIC / CALLRSLT? 4，快速定位起呼失败

用法：
  cd platform\\backend
  .\\.venv\\Scripts\\python ..\\..\\scripts\\diag_start_call.py
  .\\.venv\\Scripts\\python ..\\..\\scripts\\diag_start_call.py --profile b3_m_step1
  .\\.venv\\Scripts\\python ..\\..\\scripts\\diag_start_call.py --profile b3_m_step1 --band B1
"""

from __future__ import annotations

import asyncio
import argparse
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "platform" / "backend"
sys.path.insert(0, str(BACKEND))

from app.config import load_yaml_config
from app.instruments.manager import InstrumentManager
from app.instruments.setup import build_instrument_setup

DEFAULT_PROFILE = "b3_m_step1"


async def safe_query(inst, cmd: str, timeout: float = 5.0) -> str:
    try:
        resp = await asyncio.wait_for(inst.scpi_query(cmd), timeout=timeout)
        return (resp or "").strip()
    except Exception as exc:
        return f"ERR:{type(exc).__name__}:{exc}"


def parse_int(text: str) -> int | None:
    t = (text or "").strip()
    if t.isdigit():
        return int(t)
    return None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Start Call 定点诊断（配置驱动）")
    parser.add_argument("--profile", default=DEFAULT_PROFILE, help="acceptance_step1.yaml 中的 profile 名")
    parser.add_argument("--band", default=None, help="覆盖 profile 中 band（例如 B1/B3/B40）")
    parser.add_argument("--pre-attach-wait", type=float, default=30.0, help="等待 CALLSTATIC=2 的秒数")
    parser.add_argument("--call-wait", type=float, default=30.0, help="观察 CALLSA 状态变化秒数")
    parser.add_argument("--reset", action="store_true", help="诊断前执行 PRESET（默认不做）")
    return parser.parse_args()


def load_runtime_config(profile_name: str, band_override: str | None) -> dict:
    cfg = load_yaml_config("acceptance_step1.yaml")
    defaults = cfg.get("defaults") or {}
    profiles = cfg.get("profiles") or {}
    profile = profiles.get(profile_name) or {}
    if not profile:
        raise ValueError(f"未找到 profile: {profile_name}（文件: platform/config/acceptance_step1.yaml）")
    merged = {**defaults, **profile}
    merged["profile_name"] = profile_name
    merged["instrument_id"] = str(merged.get("instrument_id", "mt8821_lte"))
    merged["band"] = (band_override or merged.get("band") or "B3").upper()
    return merged


async def wait_registered(inst, timeout: float) -> bool:
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        st = parse_int(await safe_query(inst, "CALLSTATIC?"))
        cs = await safe_query(inst, "CALLSTAT?")
        if st == 2:
            return True
        print(f"[WAIT_REG] CALLSTATIC={st} CALLSTAT={cs}")
        await asyncio.sleep(1.0)
    return False


async def main() -> int:
    args = parse_args()
    runtime = load_runtime_config(args.profile, args.band)
    mgr = InstrumentManager()
    cfg = mgr._resolve_config(runtime["instrument_id"]) or {}
    tr = cfg.get("transport") or {}
    host = tr.get("host", "?")
    port = tr.get("port", "?")
    print(f"Profile={runtime['profile_name']} band={runtime['band']}")
    print(f"目标仪表: {runtime['instrument_id']}  TCP {host}:{port}")

    inst = await mgr.connect(runtime["instrument_id"])
    try:
        print(f"IDN={inst.idn!r}")
        tc_inst = {
            "output_level_dbm": float(runtime["output_level_dbm"]),
            "ext_loss": {
                "ul_db": float(runtime["ext_loss_ul_db"]),
                "dl_db": float(runtime["ext_loss_dl_db"]),
            },
        }
        if runtime.get("dl_channel") is not None:
            tc_inst["dl_channel"] = int(runtime["dl_channel"])
        if runtime.get("ul_channel") is not None:
            tc_inst["ul_channel"] = int(runtime["ul_channel"])
        setup = build_instrument_setup(runtime["instrument_id"], runtime["band"], tc_inst)
        print(
            f"目标配置: band={setup.band} dl={setup.dl_channel} ul={setup.ul_channel} "
            f"olvl={setup.output_level_dbm}"
        )

        await inst.apply_full_setup(setup, reset=args.reset)
        olvl = await safe_query(inst, "OLVL?")
        print(f"配置后 OLVL?={olvl}")

        print("步骤1: 等待稳态驻网 (CALLSTATIC=2)")
        ok = await wait_registered(inst, args.pre_attach_wait)
        if not ok:
            print("结果: 未进入 CALLSTATIC=2，先处理驻网问题再诊断起呼。")
            return 1

        print("步骤2: 清呼叫状态并 Start Call")
        await inst.scpi_write("CALLRFR")
        await inst.scpi_write("CALLSA")

        print(f"步骤3: 观察 {args.call_wait:.0f}s 状态变化")
        t0 = time.monotonic()
        reached_connected = False
        while time.monotonic() - t0 < args.call_wait:
            elapsed = int(time.monotonic() - t0)
            cs = await safe_query(inst, "CALLSTAT?")
            st = await safe_query(inst, "CALLSTATIC?")
            rs = await safe_query(inst, "CALLRSLT? 4")
            print(f"[{elapsed:02d}s] CALLSTAT={cs} CALLSTATIC={st} CALLRSLT4={rs}")
            if parse_int(cs) == 6 or parse_int(st) == 6:
                reached_connected = True
                break
            await asyncio.sleep(1.0)

        if reached_connected:
            print("结论: CALLSA 可进入 Connected（6）。")
            return 0

        print("结论: CALLSA 未进入 Connected（6），优先排查手机/RF/仪表面板呼叫流程。")
        return 2
    finally:
        try:
            await inst.scpi_write("CALLSO")
        except Exception:
            pass
        await mgr.disconnect(runtime["instrument_id"])


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

