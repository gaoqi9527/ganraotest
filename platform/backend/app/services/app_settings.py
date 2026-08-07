"""Persistent user preferences (export directory, etc.)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from app.runtime_paths import user_data_dir

_SETTINGS_FILE = "app_settings.json"


def _settings_path() -> Path:
    return user_data_dir() / _SETTINGS_FILE


def load_settings() -> dict[str, Any]:
    path = _settings_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def save_settings(data: dict[str, Any]) -> None:
    path = _settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def normalize_export_dir(path_text: str) -> Path:
    raw = str(path_text or "").strip().strip('"').strip("'")
    if not raw:
        raise ValueError("路径不能为空")
    path = Path(raw).expanduser().resolve()
    return path


def validate_export_dir(path: Path) -> None:
    if not path.is_absolute():
        raise ValueError("请提供绝对路径")
    if path.is_file():
        raise ValueError("路径必须是文件夹，不能是文件")
    path.mkdir(parents=True, exist_ok=True)
    probe = path / ".desense_write_probe"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
    except OSError as exc:
        raise ValueError(f"文件夹不可写：{exc}") from exc


def default_export_dir() -> Path:
    path = user_data_dir() / "exports"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_export_dir() -> Path:
    custom = load_settings().get("export_dir")
    if isinstance(custom, str) and custom.strip():
        try:
            path = normalize_export_dir(custom)
            validate_export_dir(path)
            return path
        except ValueError:
            pass
    return default_export_dir()


def get_export_dir_setting() -> str:
    custom = load_settings().get("export_dir")
    if isinstance(custom, str) and custom.strip():
        return custom.strip()
    return str(default_export_dir())


def set_export_dir(path_text: str) -> str:
    old_dir = get_export_dir()
    path = normalize_export_dir(path_text)
    validate_export_dir(path)
    data = load_settings()
    data["export_dir"] = str(path)
    save_settings(data)
    old_db = old_dir / "desense_test.db"
    new_db = path / "desense_test.db"
    if old_db.is_file() and not new_db.is_file() and old_dir.resolve() != path.resolve():
        try:
            _copy_sqlite_bundle(old_db, new_db)
        except OSError:
            pass
    return str(path)


def runtime_files_dir() -> Path:
    """User-facing export folder: Excel、active_run.txt、launcher.log 共用。"""
    path = get_export_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path


def active_run_file_path() -> Path:
    return runtime_files_dir() / "active_run.txt"


def launcher_log_path() -> Path:
    path = runtime_files_dir() / "launcher.log"
    legacy = user_data_dir() / "launcher.log"
    if not path.is_file() and legacy.is_file():
        try:
            path.write_text(legacy.read_text(encoding="utf-8"), encoding="utf-8")
        except OSError:
            pass
    return path


def database_file_path() -> Path:
    return runtime_files_dir() / "desense_test.db"


def _copy_sqlite_bundle(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{source}{suffix}")
        if sidecar.is_file():
            shutil.copy2(sidecar, Path(f"{target}{suffix}"))


def migrate_legacy_database(target: Path) -> None:
    """首次启动：从 %APPDATA% 或 dev 目录迁移 SQLite 到导出文件夹。"""
    if target.is_file():
        return
    candidates = [
        user_data_dir() / "desense_test.db",
        user_data_dir() / "exports" / "desense_test.db",
    ]
    backend_root = Path(__file__).resolve().parent.parent
    candidates.append(backend_root / "desense_test.db")
    repo_backend = backend_root.parent.parent / "desense_test.db"
    candidates.append(repo_backend)
    for legacy in candidates:
        if legacy.is_file():
            try:
                _copy_sqlite_bundle(legacy, target)
            except OSError:
                continue
            return


def pick_export_dir_dialog(initial_dir: str | None = None) -> str | None:
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    root.update()
    try:
        root.attributes("-topmost", True)
    except tk.TclError:
        pass
    kwargs: dict[str, str] = {"title": "选择 Excel 自动保存文件夹"}
    if initial_dir:
        initial = Path(initial_dir)
        if initial.is_dir():
            kwargs["initialdir"] = str(initial)
    selected = filedialog.askdirectory(**kwargs)
    root.destroy()
    if not selected:
        return None
    return set_export_dir(selected)
