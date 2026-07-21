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
    """Writable app data (SQLite DB, lab session JSON)."""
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
    path = user_data_dir() / "lab_sessions"
    path.mkdir(parents=True, exist_ok=True)
    return path


def database_url() -> str:
    override = os.environ.get("DESENSE_DATABASE_URL")
    if override:
        return override
    if is_frozen():
        db_dir = user_data_dir()
        db_dir.mkdir(parents=True, exist_ok=True)
        db_path = db_dir / "desense_test.db"
        return f"sqlite:///{db_path.as_posix()}"
    return "sqlite:///./desense_test.db"


def emc_apk_path() -> Path:
    bundled = bundle_root() / "EMC_Test.apk"
    if bundled.is_file():
        return bundled
    return repo_root() / "EMC_Test.apk"
