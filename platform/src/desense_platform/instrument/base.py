"""仪表驱动抽象层。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from ..models import InstrumentConfig, Measurement


@dataclass
class UiHooks:
    """Web UI 回调：仪表配置确认与读数输入。"""

    confirm_setup: Callable[[], None]
    prompt_measure: Callable[[str, str, str], float]


class InstrumentDriver(ABC):
    @abstractmethod
    def setup(self) -> None:
        """配置仪表（对应流程 ①）。"""

    @abstractmethod
    def measure(self, label: str, module_id: str = "") -> Measurement:
        """读取一次测量值（对应流程 ②⑤）。"""

    @abstractmethod
    def teardown(self) -> None:
        """测试结束清理。"""


class ManualInstrument(InstrumentDriver):
    """半自动：操作员在终端输入仪表读数。"""

    def __init__(self, config: InstrumentConfig):
        self.config = config

    def setup(self) -> None:
        print("\n[仪表] 请按测试 SOP 配置仪表（频率、带宽、参考电平等）。")
        input("[仪表] 配置完成后按 Enter 继续...")

    def measure(self, label: str, module_id: str = "") -> Measurement:
        metric = self.config.metric
        while True:
            raw = input(
                f"[仪表] 请输入 {label} ({metric}) 读数 [{module_id}]: "
            ).strip()
            try:
                value = float(raw)
                return Measurement(
                    label=label,
                    module_id=module_id,
                    value_db=value,
                    unit="dBm",
                    timestamp=datetime.now(),
                )
            except ValueError:
                print("  无效数字，请重新输入。")

    def teardown(self) -> None:
        print("[仪表] 测试结束，可按 SOP 恢复仪表默认状态。")


class UiInstrument(InstrumentDriver):
    """半自动：通过 Web UI 确认配置与输入读数。"""

    def __init__(self, config: InstrumentConfig, hooks: UiHooks):
        self.config = config
        self.hooks = hooks

    def setup(self) -> None:
        self.hooks.confirm_setup()

    def measure(self, label: str, module_id: str = "") -> Measurement:
        value = self.hooks.prompt_measure(label, module_id, self.config.metric)
        return Measurement(
            label=label,
            module_id=module_id,
            value_db=value,
            unit="dBm",
            timestamp=datetime.now(),
        )

    def teardown(self) -> None:
        pass


class MockInstrument(InstrumentDriver):
    """干跑：返回预设递增值，无需手机与仪表。"""

    def __init__(self, config: InstrumentConfig, baseline: float = -95.0, step_delta: float = 0.5):
        self.config = config
        self._baseline = baseline
        self._step_delta = step_delta
        self._count = 0

    def setup(self) -> None:
        self._count = 0

    def measure(self, label: str, module_id: str = "") -> Measurement:
        if label.lower().startswith("baseline") or module_id in ("", "baseline"):
            value = self._baseline
        else:
            self._count += 1
            value = self._baseline + self._count * self._step_delta
        return Measurement(
            label=label,
            module_id=module_id,
            value_db=value,
            unit="dBm",
            timestamp=datetime.now(),
            raw_note="mock",
        )

    def teardown(self) -> None:
        pass


class ScpiInstrument(InstrumentDriver):
    """SCPI 驱动占位，Phase 4 后续接入 pyvisa。"""

    def __init__(self, config: InstrumentConfig, resource: str = ""):
        self.config = config
        self.resource = resource or config.scpi_resource
        self._instrument = None

    def setup(self) -> None:
        try:
            import pyvisa  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "SCPI 模式需要安装可选依赖: pip install -e \".[instrument]\""
            ) from exc
        rm = pyvisa.ResourceManager("@py")
        self._instrument = rm.open_resource(self.resource)
        self._instrument.timeout = 10_000

    def measure(self, label: str, module_id: str = "") -> Measurement:
        if self._instrument is None:
            raise RuntimeError("仪表未初始化，请先 setup()")
        raw = self._instrument.query(":READ?")
        return Measurement(
            label=label,
            module_id=module_id,
            value_db=float(raw),
            unit="dBm",
            timestamp=datetime.now(),
            raw_note=raw.strip(),
        )

    def teardown(self) -> None:
        if self._instrument is not None:
            self._instrument.close()
            self._instrument = None


def create_instrument(
    config: InstrumentConfig,
    ui_hooks: UiHooks | None = None,
) -> InstrumentDriver:
    driver_type = (config.type or "manual").lower()
    if driver_type == "mock":
        return MockInstrument(config)
    if driver_type == "scpi":
        return ScpiInstrument(config)
    if ui_hooks is not None:
        return UiInstrument(config, ui_hooks)
    return ManualInstrument(config)
