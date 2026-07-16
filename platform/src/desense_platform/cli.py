"""CLI 入口。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .adb import AdbClient
from .config import platform_root
from .orchestrator import Orchestrator
from .plan_loader import load_test_plan


def _default_plan_path() -> Path:
    return platform_root() / "plans" / "nothing_desense_default.json"


def cmd_devices(_args: argparse.Namespace) -> int:
    adb = AdbClient()
    devices = adb.devices()
    if not devices:
        print("未检测到设备")
        return 1
    for serial in devices:
        pid = AdbClient(serial=serial).pidof()
        status = f"pid={pid}" if pid else "APK 未运行"
        print(f"{serial}\t{status}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    plan_path = Path(args.plan)
    plan = load_test_plan(plan_path)
    output_dir = Path(args.output) if args.output else None

    orchestrator = Orchestrator(
        plan=plan,
        device_serial=args.device or "",
        output_dir=output_dir,
        dry_run=args.dry_run,
    )
    report = orchestrator.run()
    return 0 if report.overall_verdict.value in ("PASS", "SKIP") else 2


def cmd_ui(args: argparse.Namespace) -> int:
    from .web import run_server

    run_server(
        host=args.host,
        port=args.port,
        open_browser=not args.no_browser,
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="desense",
        description="Nothing Desense 自动化测试 PC 中控台",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_devices = sub.add_parser("devices", help="列出 ADB 设备")
    p_devices.set_defaults(func=cmd_devices)

    p_run = sub.add_parser("run", help="执行 Desense 测试计划")
    p_run.add_argument(
        "--plan", "-p",
        default=str(_default_plan_path()),
        help="测试计划 JSON 路径",
    )
    p_run.add_argument("--device", "-s", default="", help="设备序列号")
    p_run.add_argument("--output", "-o", default="", help="报告输出目录")
    p_run.add_argument(
        "--dry-run",
        action="store_true",
        help="干跑模式（mock 仪表，不连手机）",
    )
    p_run.set_defaults(func=cmd_run)

    p_ui = sub.add_parser("ui", help="启动 Web 图形中控台")
    p_ui.add_argument("--host", default="127.0.0.1", help="监听地址")
    p_ui.add_argument("--port", type=int, default=8765, help="监听端口")
    p_ui.add_argument(
        "--no-browser",
        action="store_true",
        help="不自动打开浏览器",
    )
    p_ui.set_defaults(func=cmd_ui)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
