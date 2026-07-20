"""LTE Band/Channel Excel 索引：供测试配置矩阵生成使用。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from openpyxl import load_workbook

BAND_INDEX_WORKBOOK = (
    Path(__file__).resolve().parents[4]
    / "bandlist"
    / "LTE_requested_bands_bandlist.xlsx"
)

ChannelMode = Literal["scan", "top3"]


def load_lte_band_index(workbook_path: Path | None = None) -> list[dict[str, Any]]:
    """读取 Channel_Details，返回按 Band 聚合的索引。"""
    path = workbook_path or BAND_INDEX_WORKBOOK
    if not path.exists():
        raise FileNotFoundError(f"未找到 LTE Band 索引表: {path.name}")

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
        band = str(row[header["band"]] or "").strip().upper()
        if not band:
            continue
        ul = int(row[header["ul_channel"]])
        dl = int(row[header["dl_channel"]])
        position = str(row[header["position"]] or "").strip()
        entry = grouped.setdefault(
            band,
            {
                "band": band,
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
        bw = float(entry["bandwidth_mhz"])
        entry["scan_step"] = 50 if bw <= 5.0 else 100

    return list(grouped.values())


def _dl_for_ul(band_entry: dict[str, Any], ul_channel: int) -> int:
    """按 Band 起止 UL/DL 线性映射推导当前 UL 对应的 DL。"""
    ul_start = int(band_entry["ul_start"])
    ul_end = int(band_entry["ul_end"])
    dl_start = int(band_entry["dl_start"])
    dl_end = int(band_entry["dl_end"])
    if str(band_entry.get("duplex", "")).upper() == "TDD" or ul_start == dl_start:
        return int(ul_channel)
    if ul_end == ul_start:
        return dl_start
    # FDD：保持起止信道的线性偏移关系。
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

    ul_start = int(band_entry["ul_start"])
    ul_end = int(band_entry["ul_end"])
    step = int(band_entry["scan_step"])
    if ul_end < ul_start:
        ul_start, ul_end = ul_end, ul_start
    if step <= 0:
        raise ValueError(f"{band_entry['band']} 扫频步进无效: {step}")

    ul_list: list[int] = list(range(ul_start, ul_end + 1, step))
    if not ul_list or ul_list[-1] != ul_end:
        ul_list.append(ul_end)

    # 去重并保持顺序。
    seen: set[int] = set()
    points: list[dict[str, Any]] = []
    for index, ul in enumerate(ul_list):
        if ul in seen:
            continue
        seen.add(ul)
        label = "L" if index == 0 else ("H" if ul == ul_end else "M")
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
) -> list[dict[str, Any]]:
    """生成 Band → Channel → Scenario 有序任务列表。"""
    index = {item["band"]: item for item in load_lte_band_index(workbook_path)}
    tasks: list[dict[str, Any]] = []
    for band in selected_bands:
        band_name = str(band).strip().upper()
        entry = index.get(band_name)
        if entry is None:
            raise ValueError(f"Excel 索引中不存在频段 {band_name}")
        points = build_channel_points(entry, mode)
        if not points:
            raise ValueError(f"频段 {band_name} 未生成任何信道点")
        for point in points:
            for scenario in scenarios:
                tasks.append(
                    {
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
