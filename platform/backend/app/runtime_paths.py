"""Resolve bundle and user-data paths for dev runs and PyInstaller builds."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    return getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")


def bundle_root() -> Path:
    """Read-only bundled resources (frontend dist, config, bandlist)."""
    if is_frozen():
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent.parent


def repo_root() -> Path:
    """Repository root in dev; same as bundle root when frozen."""
    if is_frozen():
        return bundle_root()
    return Path(__file__).resolve().parent.parent.parent.parent


def user_data_dir() -> Path:
    """Writable app config (app_settings.json only in normal use)."""
    override = os.environ.get("DESENSE_USER_DATA_DIR")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path.home() / ".local" / "share"
    return base / "DesensePlatform"


def config_dir() -> Path:
    override = os.environ.get("DESENSE_CONFIG_DIR")
    if override:
        return Path(override)
    return bundle_root() / "config"


def frontend_dist_dir() -> Path:
    override = os.environ.get("DESENSE_FRONTEND_DIST")
    if override:
        return Path(override)
    return bundle_root() / "frontend" / "dist"


def bandlist_dir() -> Path:
    override = os.environ.get("DESENSE_BANDLIST_DIR")
    if override:
        return Path(override)
    return repo_root() / "bandlist"


def lab_sessions_dir() -> Path:
    from app.services.app_settings import runtime_files_dir

    path = runtime_files_dir() / "lab_sessions"
    path.mkdir(parents=True, exist_ok=True)
    return path


def database_path() -> Path:
    from app.services.app_settings import database_file_path, migrate_legacy_database

    path = database_file_path()
    migrate_legacy_database(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def database_url() -> str:
    override = os.environ.get("DESENSE_DATABASE_URL")
    if override:
        return override
    db_path = database_path()
    return f"sqlite:///{db_path.as_posix()}"


def emc_apk_path() -> Path:
    bundled = bundle_root() / "EMC_Test.apk"
    if bundled.is_file():
        return bundled
    return repo_root() / "EMC_Test.apk"
