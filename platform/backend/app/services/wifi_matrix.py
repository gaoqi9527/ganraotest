"""WiFi 矩阵任务生成（802.11a/b/g × 信道 × 场景）。"""

from __future__ import annotations

from typing import Any, Literal

ChannelMode = Literal["scan", "top3"]

WIFI_STANDARD_CHANNELS: dict[str, dict[str, list[int]]] = {
    "802.11a": {
        "scan": [
            36, 40, 44, 48,
            52, 56, 60, 64,
            100, 104, 108, 112, 116, 120, 124, 128, 132, 136, 140, 144,
            149, 153, 157, 161, 165,
        ],
        "top3": [36, 40, 149],
    },
    "802.11b": {
        "scan": list(range(1, 14)),
        "top3": [1, 6, 11],
    },
    "802.11g": {
        "scan": list(range(1, 14)),
        "top3": [1, 6, 11],
    },
}


def normalize_wifi_standard(standard: str) -> str:
    token = str(standard or "").strip().lower()
    mapping = {
        "802.11a": "802.11a",
        "11a": "802.11a",
        "802.11b": "802.11b",
        "11b": "802.11b",
        "802.11g": "802.11g",
        "11g": "802.11g",
    }
    if token in mapping:
        return mapping[token]
    raise ValueError(f"不支持的 WiFi 标准: {standard}")


def wifi_channels_for_standard(standard: str, mode: ChannelMode) -> list[int]:
    std = normalize_wifi_standard(standard)
    table = WIFI_STANDARD_CHANNELS.get(std)
    if not table:
        raise ValueError(f"未配置 WiFi 标准 {std} 的信道表")
    if mode not in table:
        raise ValueError(f"WiFi 标准 {std} 不支持模式 {mode}")
    return list(table[mode])


def build_wifi_matrix_tasks(
    wifi_channels: list[dict[str, Any]],
    scenarios: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """生成 Standard × Channel × Scenario 任务列表。"""
    if not wifi_channels:
        raise ValueError("请至少选择一个 WiFi 信道")
    if not scenarios:
        raise ValueError("请至少选择一个测试场景")

    tasks: list[dict[str, Any]] = []
    for item in wifi_channels:
        standard = normalize_wifi_standard(str(item.get("standard") or item.get("band") or ""))
        channel = int(item["channel"])
        for scenario in scenarios:
            tasks.append(
                {
                    "technology": "WIFI",
                    "band": standard,
                    "duplex": "TDD",
                    "bandwidth_mhz": 20.0,
                    "ul_channel": channel,
                    "dl_channel": channel,
                    "channel_label": str(channel),
                    "scenario": scenario["name"],
                    "is_reference": bool(scenario.get("reference")),
                    "phone_state": dict(scenario.get("phone_state") or {}),
                    "display_name": scenario.get("display_name") or scenario["name"],
                }
            )
    return tasks
