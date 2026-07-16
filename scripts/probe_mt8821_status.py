"""读取 MT8821C 当前状态（实验室调试用）。"""
import asyncio
import sys
import traceback

sys.path.insert(0, r"C:\Users\james.wang\EMCTestTool\platform\backend")

from app.instruments.manager import InstrumentManager

QUERIES = [
    "STDSEL?",
    "CALLSTAT?",
    "CALLSTATIC?",
    "BAND?",
    "DLCHAN?",
    "ULCHAN?",
    "BANDWIDTH?",
    "OLVL?",
    "RSRP?",
    "TPUT_BLER?",
    "CALLREP?",
    "CALLRSLT? 4",
]


async def main() -> None:
    mgr = InstrumentManager()
    cfg = mgr._resolve_config("mt8821_lte") or {}
    transport = cfg.get("transport") or {}
    host = transport.get("host", "?")
    port = transport.get("port", "?")
    print(f"连接目标: TCP {host}:{port}")
    try:
        inst = await mgr.connect("mt8821_lte")
        print(f"=== MT8821C 已连接  probe={inst.idn!r} ===")
        for cmd in QUERIES:
            try:
                resp = await asyncio.wait_for(inst.scpi_query(cmd), timeout=10.0)
                text = (resp or "").strip()
                print(f"{cmd:20s} -> {text!r}")
            except Exception as exc:
                print(f"{cmd:20s} -> ERROR: {type(exc).__name__}: {exc}")
    except TimeoutError:
        print(f"\n失败：连接或读响应超时（{host}:{port}）")
        print("请检查：仪表 Remote 模式、IP/端口、是否有其他程序占用 56001")
    except Exception:
        traceback.print_exc()
    finally:
        await mgr.disconnect("mt8821_lte")


if __name__ == "__main__":
    asyncio.run(main())
