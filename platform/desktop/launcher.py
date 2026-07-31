#!/usr/bin/env python3
"""Desktop launcher: start FastAPI backend and open embedded WebView window."""

from __future__ import annotations

import asyncio
import multiprocessing
import os
import socket
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

_server_error: BaseException | None = None


def _resolve_app_root() -> Path:
    """Dev: platform/backend. Frozen: PyInstaller extract dir (_MEIPASS)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent / "backend"


APP_ROOT = _resolve_app_root()
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from app.runtime_paths import (  # noqa: E402
    bandlist_dir,
    bundle_root,
    config_dir,
    frontend_dist_dir,
    is_frozen,
    user_data_dir,
)

HOST = "127.0.0.1"
PORT = 8000
APP_TITLE = "Desense 自动化测试平台"


def _log_path() -> Path:
    return user_data_dir() / "launcher.log"


def _log(message: str) -> None:
    try:
        path = _log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")
    except Exception:
        pass


def _show_error(message: str) -> None:
    _log(f"ERROR: {message}")
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, message, APP_TITLE, 0x10)
            return
        except Exception:
            pass
    print(message, file=sys.stderr)


def setup_environment() -> None:
    """Configure bundled resource paths and user-writable data directory."""
    data_dir = user_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "lab_sessions").mkdir(parents=True, exist_ok=True)

    db_path = data_dir / "desense_test.db"
    os.environ.setdefault("DESENSE_USER_DATA_DIR", str(data_dir))
    os.environ.setdefault("DESENSE_DATABASE_URL", f"sqlite:///{db_path.as_posix()}")

    if is_frozen():
        root = bundle_root()
        os.environ.setdefault("DESENSE_CONFIG_DIR", str(root / "config"))
        os.environ.setdefault("DESENSE_FRONTEND_DIST", str(root / "frontend" / "dist"))
        os.environ.setdefault("DESENSE_BANDLIST_DIR", str(root / "bandlist"))
    else:
        os.environ.setdefault("DESENSE_CONFIG_DIR", str(config_dir()))
        os.environ.setdefault("DESENSE_FRONTEND_DIST", str(frontend_dist_dir()))
        os.environ.setdefault("DESENSE_BANDLIST_DIR", str(bandlist_dir()))

    os.environ["PYTHONPATH"] = str(APP_ROOT)
    _log(f"startup frozen={is_frozen()} app_root={APP_ROOT}")


def _working_dir() -> Path:
    """Use writable user dir when frozen; backend dir in dev."""
    if is_frozen():
        return user_data_dir()
    return APP_ROOT


def _port_available(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def wait_for_server(url: str, server_thread: threading.Thread, timeout_s: float = 90.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if _server_error is not None:
            return False
        if not server_thread.is_alive():
            _log("server thread exited before health check passed")
            return False
        try:
            with urllib.request.urlopen(f"{url}/api/health", timeout=2) as response:
                if response.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            time.sleep(0.25)
    return False


def run_server() -> None:
    global _server_error
    try:
        import uvicorn
        from app.main import app as fastapi_app

        config = uvicorn.Config(
            fastapi_app,
            host=HOST,
            port=PORT,
            log_level="info",
            access_log=False,
            log_config=None,
        )
        server = uvicorn.Server(config)
        asyncio.run(server.serve())
    except BaseException as exc:
        _server_error = exc
        _log("server crash:\n" + traceback.format_exc())
        raise


def open_embedded_window(url: str) -> None:
    import webview

    webview.create_window(
        APP_TITLE,
        url,
        width=1440,
        height=900,
        min_size=(1024, 720),
        text_select=True,
    )
    webview.start()


def main() -> None:
    setup_environment()
    work_dir = _working_dir()
    work_dir.mkdir(parents=True, exist_ok=True)
    os.chdir(work_dir)

    dist_index = frontend_dist_dir() / "index.html"
    if not dist_index.is_file():
        _show_error(
            "前端未构建，找不到 index.html。\n"
            "请先在 platform/frontend 执行 npm run build，"
            "或运行 scripts/build_desense_exe.ps1。"
        )
        raise SystemExit(1)

    if not _port_available(HOST, PORT):
        _show_error(
            f"端口 {PORT} 已被占用。\n"
            "请关闭旧的 Desense Platform 或浏览器测试实例后重试。"
        )
        raise SystemExit(1)

    url = f"http://{HOST}:{PORT}/config"
    server_thread = threading.Thread(target=run_server, daemon=True, name="desense-backend")
    server_thread.start()

    if not wait_for_server(url, server_thread):
        detail = str(_server_error) if _server_error else "后端未在超时时间内就绪"
        _show_error(
            f"后端启动失败：{detail}\n\n"
            f"详细日志：{_log_path()}"
        )
        raise SystemExit(1)

    _log("backend ready, opening webview")
    try:
        open_embedded_window(url)
    except Exception as exc:
        _log(f"webview fallback: {exc}")
        webbrowser.open(url)
        server_thread.join()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
