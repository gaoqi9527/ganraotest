"""Step1 验收：MT8821C Driver 单点 BLER（默认连续 3 次）。

用法（手机开机、白卡、关飞行模式）：
  cd platform\\backend
  .\\.venv\\Scripts\\python ..\\..\\scripts\\accept_step1_single_point.py
  .\\.venv\\Scripts\\python ..\\..\\scripts\\accept_step1_single_point.py --profile b3_m_step1
  .\\.venv\\Scripts\\python ..\\..\\scripts\\accept_step1_single_point.py --profile b3_m_step1 --runs 5
  .\\.venv\\Scripts\\python ..\\..\\scripts\\accept_step1_single_point.py --profile b3_m_step1 --band B1

通过标准：
  connect → 单点配置 → wait_attach → start_call → read_bler 有效
  连续 N 轮均通过。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import traceback
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "platform" / "backend"
sys.path.insert(0, str(BACKEND))

from app.config import load_yaml_config
from app.instruments.drivers.callbox.mt8821c import MT8821C
from app.instruments.manager import InstrumentManager
from app.instruments.setup import build_instrument_setup

DEFAULT_PROFILE = "b3_m_step1"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Step1 单点 BLER 验收（配置驱动）")
    parser.add_argument("--profile", default=DEFAULT_PROFILE, help="acceptance_step1.yaml 中的 profile 名")
    parser.add_argument("--band", default=None, help="覆盖 profile 中 band（例如 B1/B3/B40）")
    parser.add_argument("--runs", type=int, default=None, help="覆盖 profile 中 runs")
    return parser.parse_args()


def load_runtime_config(profile_name: str, band_override: str | None, runs_override: int | None) -> dict:
    cfg = load_yaml_config("acceptance_step1.yaml")
    defaults = cfg.get("defaults") or {}
    profiles = cfg.get("profiles") or {}
    profile = profiles.get(profile_name) or {}
    if not profile:
        raise ValueError(f"未找到 profile: {profile_name}（文件: platform/config/acceptance_step1.yaml）")

    merged = {**defaults, **profile}
    merged["profile_name"] = profile_name
    if band_override:
        merged["band"] = band_override.upper()
    else:
        merged["band"] = str(merged.get("band", "B3")).upper()
    if runs_override is not None:
        merged["runs"] = int(runs_override)
    merged["instrument_id"] = str(merged.get("instrument_id", "mt8821_lte"))
    return merged


def step1_bler_pass(bler: float, raw: str | None, max_bler: float) -> bool:
    """Step1 通过：读数有效且在强信号下 BLER 足够低。"""
    if not MT8821C.is_bler_measurement_valid(bler, raw):
        return False
    return bler <= max_bler


async def wait_attach_verbose(inst: MT8821C, timeout: float, poll_interval_s: float) -> bool:
    """等待稳态驻网（CALLSTATIC?=2）。"""
    import time

    start = time.monotonic()
    last_log = 0.0
    while time.monotonic() - start < timeout:
        static, _ = await inst.query_callstatic()
        if static == 2:
            return True
        dynamic, raw = await inst.query_callstat()
        now = time.monotonic()
        if now - last_log >= poll_interval_s:
            rsrp, _ = await inst.read_rssi()
            elapsed = int(now - start)
            print(
                f"  等待驻网 {elapsed}s  CALLSTATIC={static} CALLSTAT={dynamic} "
                f"raw={raw!r}  RSRP={rsrp}"
            )
            last_log = now
        await asyncio.sleep(0.5)
    return False


async def wait_attach_with_retry(inst: MT8821C, timeout: float, poll_interval_s: float) -> bool:
    """等待驻网；超时后仅重新起小区（不 PRESET）再试一次。"""
    if await wait_attach_verbose(inst, timeout, poll_interval_s):
        return True
    print("  驻网超时，重新起小区后再等一轮…")
    await inst.start_cell()
    await asyncio.sleep(3.0)
    return await wait_attach_verbose(inst, timeout, poll_interval_s)


async def measure_bler_once(inst: MT8821C, measurements: int) -> tuple[float, str | None, float | None, int | None]:
    """起呼 → 等 Connected（容忍 17 过渡态）→ BLER 测量一次。"""
    inst._bler_session_ready = False
    last_state = "unknown"
    for attempt in (1, 2):
        await inst.refresh_call_status()
        await inst.start_call()
        if await inst.wait_for_connected(30.0):
            break
        cs, _ = await inst.query_callstat()
        st, _ = await inst.query_callstatic()
        last_state = f"CALLSTAT={cs} CALLSTATIC={st}"
        print(f"  Start Call 第{attempt}次未进入 Connected（{last_state}）")
        await inst.end_call()
        await asyncio.sleep(1.5)
    else:
        raise RuntimeError(f"Start Call 后未进入 Connected，{last_state}")
    await asyncio.sleep(2.0)
    await inst.prepare_bler_measurement(measurements)
    bler, bler_raw = await inst.read_bler(measurements)
    tx_pwr, _ = await inst.read_tx_power()
    callstat_call, _ = await inst.query_callstat()
    return bler, bler_raw, tx_pwr, callstat_call


async def print_post_setup_snapshot(inst: MT8821C, setup) -> None:
    """起小区后打印关键配置，便于对照 lab_system.yaml。"""
    sim = await inst.scpi_query("SIMMODELNUM?")
    band = await inst.scpi_query("BAND?")
    olvl = await inst.scpi_query("OLVL?")
    stdsel = await inst.scpi_query("STDSEL?")
    print(
        f"配置快照: sim_model={setup.sim_model!r} SIMMODELNUM?={sim.strip()!r} "
        f"STDSEL?={stdsel.strip()!r} BAND?={band.strip()!r} OLVL?={olvl.strip()!r}"
    )


async def run_once(inst: MT8821C, run_index: int, runtime: dict) -> dict:
    """单轮验收流程。"""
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

    print(f"\n=== 第 {run_index}/{int(runtime['runs'])} 轮 ===")
    print(f"Band={setup.band} DL={setup.dl_channel} UL={setup.ul_channel} OLVL={setup.output_level_dbm} dBm")

    static_before, _ = await inst.query_callstatic()
    callstat_before, _ = await inst.query_callstat()
    if callstat_before == 6 or static_before == 6:
        print("  通话中，先 End Call…")
        await inst.end_call()
        await asyncio.sleep(1.5)
        await inst.refresh_call_status()
        static_before, _ = await inst.query_callstatic()
        callstat_before, _ = await inst.query_callstat()

    on_target = await inst.is_on_setup(setup)
    steady_registered = static_before == 2

    if on_target and steady_registered:
        print("  已在目标信道且 Idle(Regist) (CALLSTATIC=2)，跳过重配")
        attached = True
    elif on_target and callstat_before == 1:
        print("  已在目标信道但 CALLSTAT=1，仅重新起小区…")
        await inst.start_cell()
        attached = await wait_attach_with_retry(
            inst, float(runtime["attach_timeout_s"]), float(runtime["poll_interval_s"])
        )
        static_before, _ = await inst.query_callstatic()
        callstat_before, _ = await inst.query_callstat()
    else:
        await inst.apply_full_setup(setup, reset=(run_index == 1))
        await print_post_setup_snapshot(inst, setup)
        attached = await wait_attach_with_retry(
            inst, float(runtime["attach_timeout_s"]), float(runtime["poll_interval_s"])
        )
        static_before, _ = await inst.query_callstatic()
        callstat_before, _ = await inst.query_callstat()

    if setup.output_level_dbm is not None:
        await inst.set_cell_power(float(setup.output_level_dbm))
        olvl_now = (await inst.scpi_query("OLVL?") or "").strip()
        print(f"  校准注网功率: OLVL?={olvl_now!r} (target={setup.output_level_dbm:.1f})")

    if not attached:
        callstat_attach, callstat_raw = await inst.query_callstat()
        print(f"驻网: FAIL  CALLSTAT={callstat_attach} raw={callstat_raw!r}")
        return {
            "ok": False,
            "run": run_index,
            "stage": "attach",
            "callstat_attach": callstat_attach,
        }

    callstat_attach = callstat_before
    print(f"驻网: OK  CALLSTATIC=2 CALLSTAT={callstat_attach}")

    try:
        bler, bler_raw, tx_pwr, callstat_call = await measure_bler_once(
            inst, int(runtime["measurements_per_step"])
        )
    except RuntimeError as exc:
        print(f"BLER 测量失败: {exc}")
        return {
            "ok": False,
            "run": run_index,
            "stage": "call",
            "callstat_attach": callstat_attach,
        }

    valid = step1_bler_pass(bler, bler_raw, float(runtime["max_bler"]))
    if not valid:
        print(
            f"BLER 未达标 ({bler_raw!r}，{float(runtime['output_level_dbm']):.1f}dBm 下应 ≤{float(runtime['max_bler']):.0%})，"
            "End Call 后重测一次…"
        )
        try:
            await inst.end_call()
            await asyncio.sleep(2.0)
            bler, bler_raw, tx_pwr, callstat_call = await measure_bler_once(
                inst, int(runtime["measurements_per_step"])
            )
            valid = step1_bler_pass(bler, bler_raw, float(runtime["max_bler"]))
        except RuntimeError as exc:
            print(f"BLER 重测失败: {exc}")
            return {
                "ok": False,
                "run": run_index,
                "stage": "bler_retry",
                "callstat_attach": callstat_attach,
            }

    rsrp, _ = await inst.read_rssi()
    print(
        f"BLER={bler:.4f} raw={bler_raw!r} valid={valid} | "
        f"RSRP={rsrp} | TXPWR={tx_pwr} | CALLSTAT={callstat_call}"
    )

    return {
        "ok": valid,
        "run": run_index,
        "stage": "bler" if valid else "bler_invalid",
        "callstat_attach": callstat_attach,
        "callstat_call": callstat_call,
        "bler": bler,
        "bler_raw": bler_raw,
        "rsrp_report": rsrp,
        "tx_power": tx_pwr,
    }


async def main() -> int:
    args = parse_args()
    runtime = load_runtime_config(args.profile, args.band, args.runs)
    mgr = InstrumentManager()
    results: list[dict] = []
    cfg = mgr._resolve_config(runtime["instrument_id"]) or {}
    transport = cfg.get("transport") or {}
    host = transport.get("host", "?")
    port = transport.get("port", "?")
    print(f"Profile={runtime['profile_name']} band={runtime['band']} runs={runtime['runs']}")
    print(f"目标仪表: {runtime['instrument_id']}  TCP {host}:{port}")
    print("请确认：仪表已开机、网线/USB-LAN 已接、PC 与仪表同网段。")
    if port == 56002:
        print("[WARN] 当前使用 Phone2 端口 56002 -> 手机 RF 线必须接仪表 Phone2 口，面板显示 Phone 2。")
    print("请确认：手机开机、白卡、关飞行模式；若 RSRP 一直为 0，先重启手机再跑。")
    print("提示：probe 与验收不要连着秒开，间隔 2~3 秒，避免 56002 端口占用。")

    try:
        inst = await mgr.connect(runtime["instrument_id"])
        if not isinstance(inst, MT8821C):
            print(f"错误：{runtime['instrument_id']} 不是 MT8821C 驱动")
            return 2
        idn = inst.idn or "(unknown)"
        print(f"已连接 {runtime['instrument_id']}  IDN={idn}")

        pre_tc_inst = {
            "output_level_dbm": float(runtime["output_level_dbm"]),
            "ext_loss": {
                "ul_db": float(runtime["ext_loss_ul_db"]),
                "dl_db": float(runtime["ext_loss_dl_db"]),
            },
        }
        if runtime.get("dl_channel") is not None:
            pre_tc_inst["dl_channel"] = int(runtime["dl_channel"])
        if runtime.get("ul_channel") is not None:
            pre_tc_inst["ul_channel"] = int(runtime["ul_channel"])
        pre_setup = build_instrument_setup(runtime["instrument_id"], runtime["band"], pre_tc_inst)
        pre_cs, _ = await inst.query_callstat()
        pre_static, _ = await inst.query_callstatic()
        pre_on = await inst.is_on_setup(pre_setup)
        if pre_on and pre_static == 2:
            print(f"预检：已在 {runtime['band']} 目标信道且 CALLSTATIC=2，将跳过重配")
        elif pre_cs in MT8821C._TRANSIENT_CALLSTAT:
            print(f"预检：呼叫过渡态 CALLSTAT={pre_cs}（如 17=Setup），等待稳态…")
            if await inst.wait_for_steady_registered(30.0):
                print("预检：已进入稳态注册 CALLSTATIC=2")
            else:
                print("预检：过渡态超时，第 1 轮将完整配参")
        elif pre_on and pre_cs == 1:
            print(f"预检：{runtime['band']} 小区已起，CALLSTAT=1（等手机注册）")
            print("  → 不 PRESET、不关小区，跟 Lab S9 一样先等驻网…")
            if await wait_attach_verbose(inst, float(runtime["preflight_wait_s"]), float(runtime["poll_interval_s"])):
                print("预检：驻网成功 → CALLSTAT=2")
            else:
                print("预检：90s 内仍未驻网，进入轮次后会再起小区尝试")
                print("  → 请确认：飞行模式关、白卡、RF 接 Phone2；可重启手机后重跑")
        elif pre_on and inst._is_registered_callstat(pre_cs):
            print(f"预检：已在 {runtime['band']} 目标信道且 CALLSTAT={pre_cs}，将跳过重配")
        else:
            print(f"预检：CALLSTAT={pre_cs}，on_target_band={pre_on}")
            print("  → 第 1 轮将完整配参 + 起小区 + 等驻网")

        for i in range(1, int(runtime["runs"]) + 1):
            results.append(await run_once(inst, i, runtime))
            if i < int(runtime["runs"]):
                print("  轮次间：End Call，保持小区不关…")
                await inst.teardown_round()
    except TimeoutError:
        print(f"\n验收失败：连接仪表超时（{host}:{port}）")
        print("可能原因：")
        print("  1. 仪表未开机或未接网")
        print("  2. instruments.yaml 中 IP/端口与仪表实际不一致")
        print("  3. PC 与仪表不在同一网段（可先 ping 仪表 IP）")
        print(f"  4. 防火墙拦截了 {port} 端口")
        return 2
    except OSError as exc:
        print(f"\n验收失败：网络错误 {exc}")
        print(f"目标地址：{host}:{port}")
        return 2
    except Exception as exc:
        print(f"\n验收异常: {type(exc).__name__}: {exc or '(无详细信息)'}")
        traceback.print_exc()
        return 2
    finally:
        try:
            await mgr.disconnect(runtime["instrument_id"])
        except Exception:
            pass

    passed = sum(1 for r in results if r.get("ok"))
    print(f"\n=== Step1 验收结果: {passed}/{int(runtime['runs'])} 通过 ===")
    for r in results:
        status = "PASS" if r.get("ok") else "FAIL"
        cs = r.get("callstat_attach")
        print(f"  轮次 {r.get('run')}: {status}  stage={r.get('stage')}  callstat={cs}")

    if passed < int(runtime["runs"]):
        print(
            "\n驻网失败排查："
            "\n  1. 56002=Phone2 → RF 线必须接 Phone2，仪表面板选 Phone 2"
            "\n  2. 跑脚本前：手机开机、白卡、关飞行模式；可先手动等 CALLSTAT=2"
            "\n  3. 若 probe 显示 CALLSTAT=2 但验收失败 → 是 PRESET 打断了驻网；"
            "先跑 probe 确认已驻网再立刻跑验收（脚本会自动跳过 PRESET）"
            "\n  4. RSRP=0 在本台仪表上不代表未驻网（历史成功会话亦为 0）"
        )

    return 0 if passed == int(runtime["runs"]) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

