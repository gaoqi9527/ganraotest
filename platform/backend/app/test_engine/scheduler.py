"""Task Scheduler：将测试计划展开为可执行任务队列。"""

from __future__ import annotations

from dataclasses import dataclass

from app.test_engine.band_checklist import get_checklist_lte_band
from app.test_engine.bands import get_band


@dataclass(frozen=True)
class ChannelPoint:
    """频段内的单个测试信道点。"""

    label: str  # L / M / H / M1...
    dl_channel: int
    ul_channel: int


@dataclass(frozen=True)
class ScheduledTask:
    """展开后的最小执行单元。"""

    technology: str
    band: str
    channel_label: str
    dl_channel: int
    ul_channel: int
    scenario_name: str
    scenario_display_name: str
    is_reference: bool
    iteration: int  # 非 reference 从 1 开始；reference 固定 0


def _channel_points_for_band(band_name: str) -> list[ChannelPoint]:
    """根据 checklist 展开 L/M/H（若无范围则退化为单点 M）。"""
    band_cfg = get_band(band_name)
    cfg = get_checklist_lte_band(band_name)

    # 先尝试使用 checklist 给出的范围（优先 UL）
    ul_start = cfg.get("ul_channel_start")
    ul_end = cfg.get("ul_channel_end")
    dl_start = cfg.get("dl_channel_start")
    dl_end = cfg.get("dl_channel_end")
    offset = int(band_cfg.ul_earfcn) - int(band_cfg.dl_earfcn)

    def _mk_lmh(start: int, end: int, kind: str) -> list[ChannelPoint]:
        mid = (int(start) + int(end)) // 2
        if kind == "ul":
            uls = [int(start), mid, int(end)]
            return [
                ChannelPoint("L", dl_channel=ul - offset, ul_channel=ul)
                for ul in uls
            ]
        dls = [int(start), mid, int(end)]
        return [
            ChannelPoint("L" if i == 0 else "M" if i == 1 else "H", dl_channel=dl, ul_channel=dl + offset)
            for i, dl in enumerate(dls)
        ]

    if ul_start is not None and ul_end is not None:
        pts = _mk_lmh(int(ul_start), int(ul_end), "ul")
        # 修正标签
        return [
            ChannelPoint("L", pts[0].dl_channel, pts[0].ul_channel),
            ChannelPoint("M", pts[1].dl_channel, pts[1].ul_channel),
            ChannelPoint("H", pts[2].dl_channel, pts[2].ul_channel),
        ]
    if dl_start is not None and dl_end is not None:
        pts = _mk_lmh(int(dl_start), int(dl_end), "dl")
        return pts

    # 退化到单点中信道（checklist 明确值 > bands 默认值）
    dl = int(cfg.get("dl_channel", band_cfg.dl_earfcn))
    ul = int(cfg.get("ul_channel", band_cfg.ul_earfcn))
    return [ChannelPoint("M", dl_channel=dl, ul_channel=ul)]


def build_scheduled_tasks(config) -> list[ScheduledTask]:
    """展开 Band × Channel × Scenario × Iteration。"""
    # 精确任务重跑：settings.task_overrides 优先
    if getattr(config, "task_overrides", None):
        return _build_override_tasks(config)

    tasks: list[ScheduledTask] = []
    ref = next((s for s in config.scenarios if s.reference), None)
    scenarios = [s for s in config.scenarios if not s.reference]

    for band_name in config.bands:
        tech = get_band(band_name).technology
        for cp in _channel_points_for_band(band_name):
            if ref is not None:
                tasks.append(
                    ScheduledTask(
                        technology=tech,
                        band=band_name,
                        channel_label=cp.label,
                        dl_channel=cp.dl_channel,
                        ul_channel=cp.ul_channel,
                        scenario_name=ref.name,
                        scenario_display_name=ref.display_name,
                        is_reference=True,
                        iteration=0,
                    )
                )
            for sc in scenarios:
                for it in range(1, int(config.iterations) + 1):
                    tasks.append(
                        ScheduledTask(
                            technology=tech,
                            band=band_name,
                            channel_label=cp.label,
                            dl_channel=cp.dl_channel,
                            ul_channel=cp.ul_channel,
                            scenario_name=sc.name,
                            scenario_display_name=sc.display_name,
                            is_reference=False,
                            iteration=it,
                        )
                    )
    return tasks


def _build_override_tasks(config) -> list[ScheduledTask]:
    """按 task_overrides 构建精确任务队列。"""
    tasks: list[ScheduledTask] = []
    scenario_map = {s.name: s for s in config.scenarios}

    for item in config.task_overrides:
        band = str(item.get("band", "")).upper()
        if not band:
            continue
        scenario_name = str(item.get("scenario", ""))
        scenario = scenario_map.get(scenario_name)
        if scenario is None:
            continue

        channel_label = str(item.get("channel_label", "M")).upper()
        cps = {cp.label.upper(): cp for cp in _channel_points_for_band(band)}
        cp = cps.get(channel_label) or next(iter(cps.values()))

        is_ref = bool(item.get("is_reference", False))
        iteration = int(item.get("iteration", 0 if is_ref else 1))
        if not is_ref and iteration <= 0:
            iteration = 1

        tasks.append(
            ScheduledTask(
                technology=get_band(band).technology,
                band=band,
                channel_label=cp.label,
                dl_channel=cp.dl_channel,
                ul_channel=cp.ul_channel,
                scenario_name=scenario.name,
                scenario_display_name=scenario.display_name,
                is_reference=is_ref,
                iteration=iteration,
            )
        )
    return tasks

