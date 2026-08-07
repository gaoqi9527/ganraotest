#!/usr/bin/env python3
"""Desktop launcher: start FastAPI backend and open embedded WebView window."""

from __future__ import annotations

import asyncio
import json
import multiprocessing
import os
import signal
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
_shutdown_lock = threading.Lock()
_shutdown_done = False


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
from app.services.app_settings import (  # noqa: E402
    active_run_file_path,
    database_file_path,
    launcher_log_path,
    migrate_legacy_database,
    runtime_files_dir,
)

HOST = "127.0.0.1"
PORT = 8000
APP_TITLE = "Desense 自动化测试平台"
PROGRESS_POLL_S = 30.0


def _log_path() -> Path:
    return launcher_log_path()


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

    db_path = database_file_path()
    migrate_legacy_database(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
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


def _fetch_json(path: str) -> dict | None:
    try:
        with urllib.request.urlopen(f"http://{HOST}:{PORT}{path}", timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception:
        return None


def _post_json(path: str, payload: dict | None = None, timeout_s: float = 20.0) -> dict | None:
    body = json.dumps(payload or {}).encode("utf-8")
    request = urllib.request.Request(
        f"http://{HOST}:{PORT}{path}",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        _log(f"POST {path} failed: {exc}")
        return None


def graceful_shutdown(reason: str) -> None:
    global _shutdown_done
    with _shutdown_lock:
        if _shutdown_done:
            return
        _shutdown_done = True
    _log(f"graceful shutdown: {reason}")
    print("[收尾] 正在保存 Excel 快照…", flush=True)
    result = _post_json("/api/lab/shutdown-flush", timeout_s=4.0)
    if result and result.get("saved_count", 0) > 0:
        for path in result.get("saved_paths") or []:
            print(f"[收尾] 已保存: {path}", flush=True)
    elif result and result.get("run_ids"):
        print("[收尾] 有进行中批次，但暂无可导出数据", flush=True)
    else:
        print("[收尾] 无进行中批次或保存跳过", flush=True)


def _register_shutdown_handlers(progress_stop: threading.Event | None = None) -> None:
    def _handle_signal(signum: int, _frame) -> None:
        if progress_stop is not None:
            progress_stop.set()
        graceful_shutdown(f"signal {signum}")
        raise SystemExit(0)

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    if sys.platform == "win32":
        import ctypes

        handler_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_uint)

        @handler_type
        def _console_ctrl_handler(ctrl_type: int) -> bool:
            if ctrl_type not in (0, 2):  # CTRL_C_EVENT, CTRL_CLOSE_EVENT
                return False

            def _shutdown_from_console() -> None:
                if progress_stop is not None:
                    progress_stop.set()
                graceful_shutdown(f"console ctrl {ctrl_type}")
                os._exit(0)

            threading.Thread(
                target=_shutdown_from_console,
                name="desense-shutdown",
                daemon=True,
            ).start()
            return True

        ctypes.windll.kernel32.SetConsoleCtrlHandler(_console_ctrl_handler, True)


def _headless_progress_loop(stop_event: threading.Event) -> None:
    """Every 30s print active batch progress to console."""
    while not stop_event.wait(PROGRESS_POLL_S):
        payload = _fetch_json("/api/lab/runs/active")
        if not payload or not payload.get("active"):
            print("[进度] 当前无进行中的测试批次", flush=True)
            continue
        line = payload.get("progress_line")
        if line:
            print(line, flush=True)
            continue
        run_id = str(payload.get("test_run_id") or "")[:8]
        status = payload.get("status") or "running"
        print(f"[进度] 批次 {run_id} | 状态 {status}", flush=True)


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


def _parse_launch_mode(argv: list[str]) -> tuple[bool, bool]:
    """返回 (headless, open_browser)。V2 默认 headless + 自动开浏览器。"""
    embedded = "--embedded" in argv or "--webview" in argv
    headless = not embedded
    if "--headless" in argv or "-H" in argv:
        headless = True
    if embedded:
        headless = False
    no_browser = "--no-browser" in argv
    open_browser = headless and not no_browser
    if headless and "--open-browser" in argv:
        open_browser = True
    return headless, open_browser


def main() -> None:
    headless, open_browser = _parse_launch_mode(sys.argv[1:])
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

    _log(f"backend ready, headless={headless}, open_browser={open_browser}")
    if headless:
        progress_stop = threading.Event()
        progress_thread = threading.Thread(
            target=_headless_progress_loop,
            args=(progress_stop,),
            daemon=True,
            name="desense-progress",
        )
        progress_thread.start()
        _register_shutdown_handlers(progress_stop)
        if open_browser:
            webbrowser.open(url)
        active_path = active_run_file_path()
        export_dir = runtime_files_dir()
        db_path = database_file_path()
        print(f"{APP_TITLE} 已在后台运行：{url}", flush=True)
        print("关闭本窗口或 Ctrl+C 会先保存 Excel 快照，再停止服务。", flush=True)
        print(f"数据目录（Excel / SQLite / active_run / launcher.log）：{export_dir}", flush=True)
        print(f"SQLite：{db_path}", flush=True)
        print(f"活动批次文件：{active_path}", flush=True)
        print(f"日志：{_log_path()}", flush=True)
        try:
            server_thread.join()
        except KeyboardInterrupt:
            progress_stop.set()
            graceful_shutdown("keyboard interrupt")
        finally:
            progress_stop.set()
        return

    _register_shutdown_handlers()
    try:
        open_embedded_window(url)
    except Exception as exc:
        _log(f"webview fallback: {exc}")
        webbrowser.open(url)
        server_thread.join()
    else:
        graceful_shutdown("embedded window closed")
        server_thread.join()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
