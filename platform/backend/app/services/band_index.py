"""Band/Channel Excel 索引：LTE / WCDMA / GSM 矩阵任务生成。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from openpyxl import load_workbook

from app.runtime_paths import bandlist_dir

Technology = Literal["LTE", "WCDMA", "GSM"]
ChannelMode = Literal["scan", "top3"]

BAND_INDEX_WORKBOOKS: dict[str, Path] = {
    "LTE": bandlist_dir() / "LTE_requested_bands_bandlist.xlsx",
    "WCDMA": bandlist_dir() / "WCDMA_requested_bands_bandlist.xlsx",
    "GSM": bandlist_dir() / "GSM_requested_bands_bandlist.xlsx",
}

# 兼容旧代码引用。
BAND_INDEX_WORKBOOK = BAND_INDEX_WORKBOOKS["LTE"]


def normalize_technology(technology: str | None) -> Technology:
    tech = str(technology or "LTE").strip().upper()
    if tech in {"LTE", "WCDMA", "GSM"}:
        return tech  # type: ignore[return-value]
    raise ValueError(f"不支持的制式: {technology}")


def workbook_for(technology: str | None = "LTE") -> Path:
    tech = normalize_technology(technology)
    return BAND_INDEX_WORKBOOKS[tech]


def _normalize_band_name(raw: str) -> str:
    return str(raw or "").strip().upper()


def _default_scan_step(technology: Technology, band: str, bandwidth_mhz: float) -> int:
    band_u = _normalize_band_name(band)
    if technology == "GSM":
        if band_u in {"GSM850", "GSM900", "E-GSM", "P-GSM", "R-GSM"}:
            return 5
        if band_u in {"GSM1800", "DCS1800", "GSM1900", "PCS1900"}:
            return 10
        return 5
    if technology == "WCDMA":
        return 25
    return 50 if float(bandwidth_mhz) <= 5.0 else 100


def _is_gsm900_wrap(band: str, ul_start: int, ul_end: int) -> bool:
    """E-GSM：Low 在 975–1023，High 在 0–124，扫频需跨 ARFCN 回绕。"""
    band_u = _normalize_band_name(band)
    return band_u in {"GSM900", "E-GSM"} and ul_start >= 975 and 0 <= ul_end <= 124


def _iter_scan_ul_channels(band_entry: dict[str, Any]) -> list[int]:
    ul_start = int(band_entry["ul_start"])
    ul_end = int(band_entry["ul_end"])
    step = int(band_entry["scan_step"])
    if step <= 0:
        raise ValueError(f"{band_entry['band']} 扫频步进无效: {step}")

    if _is_gsm900_wrap(str(band_entry["band"]), ul_start, ul_end):
        channels: list[int] = []
        for ch in range(ul_start, 1024, step):
            channels.append(ch)
        for ch in range(0, ul_end + 1, step):
            channels.append(ch)
        if not channels or channels[-1] != ul_end:
            channels.append(ul_end)
        seen: set[int] = set()
        ordered: list[int] = []
        for ch in channels:
            if ch in seen:
                continue
            seen.add(ch)
            ordered.append(ch)
        return ordered

    if ul_end < ul_start:
        ul_start, ul_end = ul_end, ul_start
    ul_list = list(range(ul_start, ul_end + 1, step))
    if not ul_list or ul_list[-1] != ul_end:
        ul_list.append(ul_end)
    seen = set()
    ordered = []
    for ch in ul_list:
        if ch in seen:
            continue
        seen.add(ch)
        ordered.append(ch)
    return ordered


def load_band_index(
    technology: str | None = "LTE",
    workbook_path: Path | None = None,
) -> list[dict[str, Any]]:
    """读取 Channel_Details，返回按 Band 聚合的索引。"""
    tech = normalize_technology(technology)
    path = workbook_path or workbook_for(tech)
    if not path.exists():
        raise FileNotFoundError(f"未找到 {tech} Band 索引表: {path.name}")

    workbook = load_workbook(path, read_only=True, data_only=True)
    if "Channel_Details" not in workbook.sheetnames:
        raise ValueError("缺少 Channel_Details 工作表")

    sheet = workbook["Channel_Details"]
    header = {
        str(cell.value).strip(): index
        for index, cell in enumerate(next(sheet.iter_rows(min_row=1, max_row=1)))
        if cell.value is not None
    }
    required = {"band", "duplex", "position", "ul_channel", "dl_channel", "bandwidth_mhz"}
    missing = required - set(header)
    if missing:
        raise ValueError(f"Channel_Details 缺少列: {', '.join(sorted(missing))}")

    grouped: dict[str, dict[str, Any]] = {}
    for row in sheet.iter_rows(min_row=2, values_only=True):
        band = _normalize_band_name(str(row[header["band"]] or ""))
        if not band:
            continue
        ul = int(row[header["ul_channel"]])
        dl = int(row[header["dl_channel"]])
        position = str(row[header["position"]] or "").strip()
        entry = grouped.setdefault(
            band,
            {
                "band": band,
                "technology": tech,
                "duplex": str(row[header["duplex"]] or ""),
                "bandwidth_mhz": float(row[header["bandwidth_mhz"]]),
                "channels": [],
            },
        )
        entry["channels"].append(
            {
                "position": position,
                "ul_channel": ul,
                "dl_channel": dl,
            }
        )

    for entry in grouped.values():
        channels = entry["channels"]
        by_pos = {str(item["position"]).lower(): item for item in channels}
        low = by_pos.get("low") or channels[0]
        high = by_pos.get("high") or channels[-1]
        entry["ul_start"] = int(low["ul_channel"])
        entry["ul_end"] = int(high["ul_channel"])
        entry["dl_start"] = int(low["dl_channel"])
        entry["dl_end"] = int(high["dl_channel"])
        entry["scan_step"] = _default_scan_step(tech, entry["band"], float(entry["bandwidth_mhz"]))
        entry["channel_count_top3"] = len(channels)
        entry["channel_count_scan"] = len(_iter_scan_ul_channels(entry))

    return list(grouped.values())


def load_lte_band_index(workbook_path: Path | None = None) -> list[dict[str, Any]]:
    """兼容旧接口。"""
    return load_band_index("LTE", workbook_path)


def _dl_for_ul(band_entry: dict[str, Any], ul_channel: int) -> int:
    """按 Band 起止 UL/DL 线性映射推导当前 UL 对应的 DL。"""
    ul_start = int(band_entry["ul_start"])
    ul_end = int(band_entry["ul_end"])
    dl_start = int(band_entry["dl_start"])
    dl_end = int(band_entry["dl_end"])
    if str(band_entry.get("duplex", "")).upper() == "TDD" or ul_start == dl_start:
        return int(ul_channel)
    if _is_gsm900_wrap(str(band_entry["band"]), ul_start, ul_end):
        # GSM ARFCN UL/DL 同号。
        return int(ul_channel)
    if ul_end == ul_start:
        return dl_start
    ratio = (ul_channel - ul_start) / (ul_end - ul_start)
    return int(round(dl_start + ratio * (dl_end - dl_start)))


def build_channel_points(
    band_entry: dict[str, Any],
    mode: ChannelMode,
) -> list[dict[str, Any]]:
    """按扫频或 3 top channel 模式生成待测信道点。"""
    if mode == "top3":
        points = []
        for item in band_entry["channels"]:
            points.append(
                {
                    "position": item.get("position") or "",
                    "ul_channel": int(item["ul_channel"]),
                    "dl_channel": int(item["dl_channel"]),
                    "channel_label": str(item.get("position") or "")[:1].upper() or None,
                }
            )
        return points

    ul_list = _iter_scan_ul_channels(band_entry)
    points: list[dict[str, Any]] = []
    last_ul = ul_list[-1] if ul_list else None
    for index, ul in enumerate(ul_list):
        label = "L" if index == 0 else ("H" if ul == last_ul else "M")
        points.append(
            {
                "position": label,
                "ul_channel": int(ul),
                "dl_channel": _dl_for_ul(band_entry, int(ul)),
                "channel_label": label,
            }
        )
    return points


def build_matrix_tasks(
    selected_bands: list[str],
    mode: ChannelMode,
    scenarios: list[dict[str, Any]],
    workbook_path: Path | None = None,
    technology: str | None = "LTE",
) -> list[dict[str, Any]]:
    """生成 Band → Channel → Scenario 有序任务列表。"""
    tech = normalize_technology(technology)
    if tech == "WCDMA" and mode != "top3":
        raise ValueError("WCDMA 仅支持 3 信道测试（top3）")

    index = {
        item["band"]: item
        for item in load_band_index(tech, workbook_path or workbook_for(tech))
    }
    tasks: list[dict[str, Any]] = []
    for band in selected_bands:
        band_name = _normalize_band_name(str(band))
        entry = index.get(band_name)
        if entry is None:
            raise ValueError(f"{tech} Excel 索引中不存在频段 {band_name}")
        points = build_channel_points(entry, mode)
        if not points:
            raise ValueError(f"频段 {band_name} 未生成任何信道点")
        for point in points:
            for scenario in scenarios:
                tasks.append(
                    {
                        "technology": tech,
                        "band": band_name,
                        "duplex": entry["duplex"],
                        "bandwidth_mhz": float(entry["bandwidth_mhz"]),
                        "ul_channel": int(point["ul_channel"]),
                        "dl_channel": int(point["dl_channel"]),
                        "channel_label": point.get("channel_label"),
                        "scenario": scenario["name"],
                        "is_reference": bool(scenario.get("reference")),
                        "phone_state": dict(scenario.get("phone_state") or {}),
                        "display_name": scenario.get("display_name") or scenario["name"],
                    }
                )
    return tasks
