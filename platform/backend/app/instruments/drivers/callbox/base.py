"""Abstract base class for call box instruments (CMW500, CMX500, etc.)."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from app.instruments.base import BaseInstrument

if TYPE_CHECKING:
    from app.instruments.setup import InstrumentSetup


@dataclass
class SensitivityResult:
    sensitivity_dbm: float
    target_bler: float
    achieved_bler: float
    sweep_data: list[dict]  # [{power_dbm, bler, subframes, rsrp_report?}, ...]
    measurement_time_s: float
    sensitivity_rsrp_report: float | None = None  # 5% BLER 灵敏度点对应的 RSRP 原始报码
    # 分步调试：每点 SCPI / 判据过程（供前端 SCPI 日志窗）
    scpi_trace: list[dict] = field(default_factory=list)


class BaseCallBox(BaseInstrument, ABC):
    """Abstraction for cellular call box instruments."""

    @abstractmethod
    async def set_technology(self, tech: str) -> None:
        """Set RAT: 'LTE', 'NR'."""

    @abstractmethod
    async def set_band(self, band: str, dl_channel: int, ul_channel: int) -> None:
        """Configure band with specific channels."""

    @abstractmethod
    async def set_cell_power(self, power_dbm: float) -> None:
        """Set downlink cell power."""

    @abstractmethod
    async def wait_for_connection(self, timeout: float = 10.0) -> bool:
        """Wait for device to register on the cell."""

    async def apply_full_setup(self, setup: "InstrumentSetup") -> None:
        """下发完整仪表配置（默认仅频段/功率；子类可扩展 SIM/PLMN/Loss 等）。"""
        await self.set_technology(setup.technology)
        await self.set_band(setup.band, setup.dl_channel, setup.ul_channel)
        if setup.output_level_dbm is not None:
            await self.set_cell_power(float(setup.output_level_dbm))

    async def save_screen(self, remote_path: str) -> bool:
        """保存仪表截图（默认不支持；子类可覆盖实现）。"""
        _ = remote_path
        return False

    @abstractmethod
    async def measure_sensitivity(
        self,
        target_bler: float = 0.05,
        start_power: float = -80.0,
        stop_power: float = -110.0,
        step: float = 1.0,
        measurements_per_step: int = 200,
        debounce_repeat_count: int = 3,
        progress_callback=None,
        on_point_recorded=None,
        before_step=None,
        skip_fine_on_first_fail_no_pass: bool = False,
    ) -> SensitivityResult:
        """Perform BLER sweep to find receiver sensitivity at target BLER."""
