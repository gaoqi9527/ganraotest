"""Phase1 关门验收：MT8821C Driver（Band3，默认 3 轮）。

验收门禁：
1) connect 成功
2) 自动切 Band3 + 信道并驻网
3) Start Call 成功进入 Connected
4) BLER 读数有效（非空、非 999999）
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "platform" / "backend"
sys.path.insert(0, str(BACKEND))

from app.config import load_yaml_config
from app.instruments.drivers.callbox.mt8821c import MT8821C
from app.instruments.manager import InstrumentManager
from app.instruments.setup import build_instrument_setup
from app.phone.controller import PhoneController


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Phase1 驱动关门验收（Band3）")
    parser.add_argument("--profile", default="b3_m_step1", help="acceptance_step1.yaml profile")
    parser.add_argument("--runs", type=int, default=3, help="连续轮次")
    parser.add_argument("--screen-prefix", default="PHASE1_B3", help="截图文件名前缀（仪表侧）")
    parser.add_argument("--phone-serial", default="", help="可选：手机 serial，用于自动恢复驻网")
    return parser.parse_args()


def _load_runtime(profile_name: str, runs: int) -> dict:
    cfg = load_yaml_config("acceptance_step1.yaml")
    defaults = cfg.get("defaults") or {}
    profiles = cfg.get("profiles") or {}
    profile = profiles.get(profile_name) or {}
    if not profile:
        raise ValueError(f"未找到 profile: {profile_name}")
    merged = {**defaults, **profile}
    merged["instrument_id"] = str(merged.get("instrument_id", "mt8821_lte"))
    merged["band"] = "B3"
    merged["runs"] = int(runs)
    merged["min_tx_power_dbm"] = float(merged.get("min_tx_power_dbm", -50.0))
    return merged


def _check_phase1_api(inst: MT8821C) -> list[str]:
    required = [
        "connect",
        "disconnect",
        "set_band",
        "set_channel",
        "set_loss",
        "set_sim",
        "start_cell",
        "stop_cell",
        "start_call",
        "end_call",
        "read_bler",
        "read_rssi",
        "read_tx_power",
        "save_screen",
    ]
    missing = [m for m in required if not callable(getattr(inst, m, None))]
    return missing


async def _run_once(inst: MT8821C, idx: int, runtime: dict, screen_prefix: str) -> tuple[bool, str]:
    tc_inst = {
        "output_level_dbm": float(runtime["output_level_dbm"]),
        "ext_loss": {
            "ul_db": float(runtime["ext_loss_ul_db"]),
            "dl_db": float(runtime["ext_loss_dl_db"]),
        },
        "dl_channel": int(runtime["dl_channel"]),
        "ul_channel": int(runtime["ul_channel"]),
    }
    setup = build_instrument_setup(runtime["instrument_id"], "B3", tc_inst)

    print(f"\n=== Phase1 Round {idx}/{runtime['runs']} ===")
    print(f"B3 DL={setup.dl_channel} UL={setup.ul_channel} OLVL={setup.output_level_dbm}")

    static_before, _ = await inst.query_callstatic()
    callstat_before, _ = await inst.query_callstat()
    on_target = await inst.is_on_setup(setup)
    attach_timeout = float(runtime.get("attach_timeout_s", 45.0))

    if on_target and static_before == 2:
        attached = True
    elif on_target and callstat_before == 1:
        await inst.start_cell()
        await asyncio.sleep(3.0)
        attached = await inst.wait_for_steady_registered(attach_timeout)
        if not attached:
            await inst.start_cell()
            await asyncio.sleep(3.0)
            attached = await inst.wait_for_steady_registered(attach_timeout)
    else:
        await inst.apply_full_setup(setup, reset=(idx == 1))
        attached = await inst.wait_for_steady_registered(attach_timeout)
    if not attached:
        cs, raw = await inst.query_callstat()
        return False, f"驻网失败 CALLSTAT={cs} raw={raw!r}"

    static_before_call, _ = await inst.query_callstatic()
    if static_before_call != 2:
        return False, f"Start Call 前稳态异常 CALLSTATIC={static_before_call}（期望=2）"

    await inst.start_call()
    connected = await inst.wait_for_connected(30.0)
    if not connected:
        cs, _ = await inst.query_callstat()
        st, _ = await inst.query_callstatic()
        return False, f"Start Call 未进入 Connected CALLSTAT={cs} CALLSTATIC={st}"
    static_after_call, _ = await inst.query_callstatic()
    if static_after_call != 6:
        cs, _ = await inst.query_callstat()
        return False, f"Start Call 后未达稳态 Connected CALLSTAT={cs} CALLSTATIC={static_after_call}"

    await inst.prepare_bler_measurement(int(runtime["measurements_per_step"]))
    bler, bler_raw = await inst.read_bler(int(runtime["measurements_per_step"]))
    if not MT8821C.is_bler_measurement_valid(bler, bler_raw):
        return False, f"BLER 无效 raw={bler_raw!r} bler={bler:.4f}"
    if bler > float(runtime["max_bler"]):
        return False, f"BLER 超限 bler={bler:.4f} > max={float(runtime['max_bler']):.4f}"

    saved = await inst.save_screen(f"{screen_prefix}_R{idx}.png")
    txpwr, _ = await inst.read_tx_power()
    if txpwr is None or txpwr <= float(runtime["min_tx_power_dbm"]):
        return False, (
            f"UE POWER 异常 txpwr={txpwr} dBm（门限>{float(runtime['min_tx_power_dbm']):.1f} dBm）"
        )
    rsrp, _ = await inst.read_rssi()
    print(
        f"PASS: CALLSTATIC 2->6 + BLER达标 + UE POWER有效 | BLER={bler:.4f} raw={bler_raw!r} "
        f"RSRP={rsrp} TXPWR={txpwr} screen_saved={saved}"
    )
    await inst.end_call()
    await asyncio.sleep(1.0)
    return True, "OK"


async def main() -> int:
    args = parse_args()
    runtime = _load_runtime(args.profile, args.runs)
    mgr = InstrumentManager()
    phone = PhoneController(serial=args.phone_serial) if args.phone_serial else None

    try:
        inst = await mgr.connect(runtime["instrument_id"])
        if not isinstance(inst, MT8821C):
            print(f"错误：{runtime['instrument_id']} 不是 MT8821C")
            return 2

        missing = _check_phase1_api(inst)
        if missing:
            print("Phase1 API 缺失：", ", ".join(missing))
            return 2

        print(f"已连接: {runtime['instrument_id']}  IDN={inst.idn}")
        ok_count = 0
        for i in range(1, int(runtime["runs"]) + 1):
            ok, reason = await _run_once(inst, i, runtime, args.screen_prefix)
            if ok:
                ok_count += 1
            else:
                print(f"FAIL: {reason}")
                # 驻网失败时执行一次自动恢复，下一轮继续；不允许人工兜底
                if phone is not None and ("驻网失败" in reason or "Start Call" in reason):
                    try:
                        print("  自动恢复：phone.recover_network_registration()")
                        await phone.recover_network_registration()
                    except Exception as exc:
                        print(f"  自动恢复失败: {exc}")
            if i < int(runtime["runs"]):
                await inst.teardown_round()

        print(f"\n=== Phase1 验收结果: {ok_count}/{runtime['runs']} PASS ===")
        return 0 if ok_count == int(runtime["runs"]) else 1
    finally:
        try:
            await mgr.disconnect(runtime["instrument_id"])
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
