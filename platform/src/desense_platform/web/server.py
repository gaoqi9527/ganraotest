"""Flask Web 中控台。"""

from __future__ import annotations

import webbrowser
from pathlib import Path

from flask import Flask, jsonify, render_template, request

from ..adb import AdbClient
from ..config import platform_root
from .session import SESSION

TEMPLATE_DIR = Path(__file__).parent / "templates"


def create_app() -> Flask:
    app = Flask(__name__, template_folder=str(TEMPLATE_DIR))

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/api/devices")
    def api_devices():
        adb = AdbClient()
        items = []
        for serial in adb.devices():
            pid = AdbClient(serial=serial).pidof()
            items.append({
                "serial": serial,
                "apk_running": bool(pid),
                "pid": pid or "",
            })
        return jsonify(items)

    @app.get("/api/plans")
    def api_plans():
        plans_dir = platform_root() / "plans"
        items = []
        for path in sorted(plans_dir.glob("*.json")):
            items.append({"name": path.stem, "path": str(path)})
        return jsonify(items)

    @app.get("/api/state")
    def api_state():
        return jsonify(SESSION.to_dict())

    @app.post("/api/start")
    def api_start():
        data = request.get_json(force=True) or {}
        plan_path = Path(data.get("plan", ""))
        if not plan_path.exists():
            return jsonify({"error": "测试计划不存在"}), 400
        try:
            SESSION.start(
                plan_path=plan_path,
                device_serial=data.get("device", ""),
                dry_run=bool(data.get("dry_run", False)),
                output_dir=Path(data["output_dir"]) if data.get("output_dir") else None,
            )
        except RuntimeError as exc:
            return jsonify({"error": str(exc)}), 409
        return jsonify({"ok": True})

    @app.post("/api/confirm-setup")
    def api_confirm_setup():
        SESSION.confirm_setup()
        return jsonify({"ok": True})

    @app.post("/api/measure")
    def api_measure():
        data = request.get_json(force=True) or {}
        try:
            value = float(data.get("value"))
        except (TypeError, ValueError):
            return jsonify({"error": "无效读数"}), 400
        SESSION.submit_measure(value)
        return jsonify({"ok": True})

    return app


def run_server(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    url = f"http://{host}:{port}"
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    app = create_app()
    print("")
    print("=" * 44)
    print("  Desense 中控台已启动")
    print(f"  请在浏览器打开: {url}")
    print("  若未自动打开，请手动复制上述地址")
    print("  按 Ctrl+C 停止服务")
    print("=" * 44)
    print("")
    app.run(host=host, port=port, debug=False, threaded=True)
