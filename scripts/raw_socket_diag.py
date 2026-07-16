"""MT8821C 底层 Socket 诊断（不经过 asyncio 驱动）。

用于排查：TCP 能连上但 SCPI 无响应。
"""
from __future__ import annotations

import socket
import sys
import time

HOST = "192.168.20.4"
PORTS = [56001, 56002]
COMMANDS = ["*CLS", "*IDN?", "CALLSTAT?", "*OPC?"]
TERMINATORS = [b"\r\n", b"\n", b"\r"]


def try_once(host: str, port: int, cmd: str, term: bytes, timeout: float = 5.0) -> bool:
    label = f"{host}:{port} cmd={cmd!r} term={term!r}"
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect((host, port))
        print(f"[TCP OK] connected {host}:{port}")
        payload = (cmd + term.decode("latin1")).encode("latin1")
        sock.sendall(payload)
        time.sleep(0.2)
        chunks: list[bytes] = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                data = sock.recv(4096)
                if data:
                    chunks.append(data)
                    if len(data) < 4096:
                        break
                else:
                    break
            except socket.timeout:
                if chunks:
                    break
        raw = b"".join(chunks)
        if raw:
            print(f"[SCPI OK] {label}")
            print(f"          send={payload!r}")
            print(f"          recv={raw!r} -> {raw.decode(errors='replace')!r}")
            return True
        print(f"[NO DATA] {label}  send={payload!r}")
        return False
    except Exception as exc:
        print(f"[TCP FAIL] {label}  {type(exc).__name__}: {exc}")
        return False
    finally:
        sock.close()


def main() -> int:
    host = sys.argv[1] if len(sys.argv) > 1 else HOST
    print(f"=== MT8821C Raw Socket 诊断  target={host} ===")
    print("若全部 NO DATA：检查仪表 System Config 是否为 Raw Socket、Remote 灯、网线/IP。\n")

    any_ok = False
    for port in PORTS:
        print(f"--- port {port} ---")
        port_ok = False
        for cmd in COMMANDS:
            for term in TERMINATORS:
                if try_once(host, port, cmd, term):
                    port_ok = True
                    any_ok = True
                    break
            if port_ok:
                break
        print()

    if not any_ok:
        print("结论：TCP 能连但 SCPI 完全无响应 → 99% 是仪表 Remote 接口配置问题。")
        print("请到仪表面板：System Config → Remote(Phone1) → 接口选 Raw Socket（不是 HiSLIP）")
        print("改完后重启仪表，再跑本脚本。")

    return 0 if any_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
