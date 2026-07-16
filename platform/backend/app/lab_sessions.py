"""Lab 联调会话结果落盘（S12 单点 / S13 扫功率），供灵敏度判读页回看。"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# 与 backend 运行目录同级的 data/lab_sessions
_SESSIONS_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "lab_sessions"


def _ensure_dir() -> Path:
    _SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    return _SESSIONS_DIR


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def session_path(session_id: str) -> Path:
    return _ensure_dir() / f"{session_id}.json"


def analyze_sweep(
    sweep_data: list[dict] | None,
    target_bler: float,
    sensitivity_dbm: float | None,
    stop_dbm: float | None = None,
    floor_margin_db: float = 0.5,
    sensitivity_rsrp_report: float | None = None,
) -> dict[str, Any]:
    """生成便于判读的摘要字段。"""
    points = sweep_data or []
    blers = [float(p.get("bler", 1.0)) for p in points]
    analysis: dict[str, Any] = {
        "point_count": len(points),
        "target_bler": target_bler,
        "all_near_100pct": bool(blers) and all(b >= 0.99 for b in blers),
        "all_below_target": bool(blers) and all(b <= target_bler for b in blers),
        "crosses_target": False,
        "floor_hit": False,
        "sensitivity_rsrp_report": sensitivity_rsrp_report,
        "judge_hint": "",
    }
    if not points:
        analysis["judge_hint"] = "无扫功率数据"
        return analysis

    crossed = any(b <= target_bler for b in blers) and any(b > target_bler for b in blers)
    analysis["crosses_target"] = crossed

    if stop_dbm is not None and sensitivity_dbm is not None:
        analysis["floor_hit"] = float(sensitivity_dbm) <= float(stop_dbm) + floor_margin_db

    if analysis["all_near_100pct"]:
        analysis["judge_hint"] = (
            "全程 BLER≈100%：多半未起呼/未 Connected，或测量无效（先查 CALLSTAT / CALLSA / RXMSTAT）"
        )
    elif analysis["all_below_target"]:
        analysis["judge_hint"] = (
            "扫到下限仍低于目标 BLER：可把起始功率再往弱调，或减小步进"
        )
    elif analysis["floor_hit"]:
        analysis["judge_hint"] = "贴仪表下限（约 -120 dBm）：真实灵敏度可能更低"
    elif crossed and sensitivity_dbm is not None:
        rsrp_txt = (
            f"，对应 RSRP 报告值≈ {sensitivity_rsrp_report:.1f}"
            if sensitivity_rsrp_report is not None
            else ""
        )
        analysis["judge_hint"] = (
            f"已跨越目标 BLER 并提前停止，灵敏度约 {sensitivity_dbm:.1f} dBm{rsrp_txt}"
        )
    else:
        analysis["judge_hint"] = "请对照曲线与表格人工确认"

    return analysis


def save_session(payload: dict[str, Any]) -> dict[str, Any]:
    """写入一次 lab 测量会话，返回完整会对象。"""
    session_id = payload.get("id") or str(uuid.uuid4())
    record = {
        **payload,
        "id": session_id,
        "created_at": payload.get("created_at") or _now_iso(),
        "updated_at": _now_iso(),
    }
    if record.get("kind") in ("bler_sweep", "channel_e2e"):
        record["analysis"] = analyze_sweep(
            record.get("sweep_data"),
            float(record.get("target_bler") or 0.05),
            record.get("sensitivity_dbm"),
            record.get("sweep_stop_dbm"),
            sensitivity_rsrp_report=record.get("sensitivity_rsrp_report"),
        )
    path = session_path(session_id)
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return record


def update_session(session_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
    """增量更新会话（长跑任务进度落盘）。"""
    data = get_session(session_id)
    if not data:
        return None
    merged = {**data, **patch, "id": session_id, "updated_at": _now_iso()}
    if merged.get("kind") == "bler_sweep" and "sweep_data" in patch:
        merged["analysis"] = analyze_sweep(
            merged.get("sweep_data"),
            float(merged.get("target_bler") or 0.05),
            merged.get("sensitivity_dbm"),
            merged.get("sweep_stop_dbm"),
            sensitivity_rsrp_report=merged.get("sensitivity_rsrp_report"),
        )
    path = session_path(session_id)
    path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    return merged


def list_sessions(limit: int = 50) -> list[dict[str, Any]]:
    _ensure_dir()
    files = sorted(_SESSIONS_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    out: list[dict[str, Any]] = []
    for path in files[:limit]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        out.append(
            {
                "id": data.get("id", path.stem),
                "kind": data.get("kind"),
                "title": data.get("title"),
                "band": data.get("band"),
                "instrument_id": data.get("instrument_id"),
                "created_at": data.get("created_at"),
                "sensitivity_dbm": data.get("sensitivity_dbm"),
                "sensitivity_rsrp_report": data.get("sensitivity_rsrp_report"),
                "parsed_bler": data.get("parsed_bler"),
                "judge_hint": (data.get("analysis") or {}).get("judge_hint"),
                "floor_hit": (data.get("analysis") or {}).get("floor_hit"),
                "passed": data.get("passed"),
                "spread_db": (data.get("stats") or {}).get("spread_db"),
                "runs": data.get("runs"),
                "status": data.get("status"),
            }
        )
    return out


def get_session(session_id: str) -> dict[str, Any] | None:
    path = session_path(session_id)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
