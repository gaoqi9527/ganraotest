"""平台配置加载。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

_PLATFORM_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_CONFIG = _PLATFORM_ROOT / "config" / "default.yaml"


def platform_root() -> Path:
    return _PLATFORM_ROOT


def load_config(path: Path | None = None) -> dict[str, Any]:
    config_path = path or _DEFAULT_CONFIG
    if not config_path.exists():
        return {}
    with config_path.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def resolve_adb_path(config: dict[str, Any] | None = None) -> str:
    cfg = (config or load_config()).get("adb", {})
    adb_path = cfg.get("path", "adb")
    if adb_path != "adb":
        return adb_path

    # Windows 常见 SDK 路径
    candidates = [
        Path.home() / "AppData/Local/Android/Sdk/platform-tools/adb.exe",
        Path("C:/Android/Sdk/platform-tools/adb.exe"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return "adb"
