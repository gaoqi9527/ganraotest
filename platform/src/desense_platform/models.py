"""数据模型，对齐手机端 domain/model 与架构图测点流程。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class StepVerdict(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    SKIP = "SKIP"
    ERROR = "ERROR"


@dataclass
class DeviceConfig:
    serial: str = ""
    package: str = "com.emc.testtool"


@dataclass
class LimitsConfig:
    max_desense_db: float | None = None
    unit: str = "dBm"


@dataclass
class InstrumentConfig:
    type: str = "manual"
    metric: str = "RX Level"
    scpi_resource: str = ""


@dataclass
class BaselineConfig:
    settle_seconds: float
    module_id: str = ""
    screen_off: bool = False
    label: str = "baseline"


@dataclass
class PlanStep:
    module_id: str
    settle_seconds: float
    name: str = ""
    measure_seconds: float = 0
    enabled: bool = True


@dataclass
class TestPlan:
    name: str
    baseline: BaselineConfig
    steps: list[PlanStep]
    description: str = ""
    device: DeviceConfig = field(default_factory=DeviceConfig)
    limits: LimitsConfig = field(default_factory=LimitsConfig)
    instrument: InstrumentConfig = field(default_factory=InstrumentConfig)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TestPlan:
        device_raw = data.get("device") or {}
        limits_raw = data.get("limits") or {}
        instrument_raw = data.get("instrument") or {}
        baseline_raw = data["baseline"]
        steps_raw = data.get("steps") or []

        return cls(
            name=data["name"],
            description=data.get("description", ""),
            device=DeviceConfig(
                serial=device_raw.get("serial", ""),
                package=device_raw.get("package", "com.emc.testtool"),
            ),
            limits=LimitsConfig(
                max_desense_db=limits_raw.get("max_desense_db"),
                unit=limits_raw.get("unit", "dBm"),
            ),
            instrument=InstrumentConfig(
                type=instrument_raw.get("type", "manual"),
                metric=instrument_raw.get("metric", "RX Level"),
                scpi_resource=instrument_raw.get("scpi_resource", ""),
            ),
            baseline=BaselineConfig(
                module_id=baseline_raw.get("module_id", ""),
                screen_off=baseline_raw.get("screen_off", False),
                settle_seconds=float(baseline_raw["settle_seconds"]),
                label=baseline_raw.get("label", "baseline"),
            ),
            steps=[
                PlanStep(
                    module_id=s["module_id"],
                    name=s.get("name", s["module_id"]),
                    settle_seconds=float(s["settle_seconds"]),
                    measure_seconds=float(s.get("measure_seconds", 0)),
                    enabled=s.get("enabled", True),
                )
                for s in steps_raw
            ],
        )


@dataclass
class Measurement:
    label: str
    module_id: str
    value_db: float
    unit: str
    timestamp: datetime = field(default_factory=datetime.now)
    raw_note: str = ""


@dataclass
class StepResult:
    step_name: str
    module_id: str
    baseline_value_db: float
    interference_value_db: float
    delta_db: float
    verdict: StepVerdict
    limit_db: float | None
    unit: str
    message: str = ""
    phone_log_path: str = ""


@dataclass
class RunReport:
    plan_name: str
    device_serial: str
    started_at: datetime
    finished_at: datetime | None = None
    baseline: Measurement | None = None
    step_results: list[StepResult] = field(default_factory=list)
    overall_verdict: StepVerdict = StepVerdict.PASS
    output_dir: str = ""

    def finalize(self) -> None:
        self.finished_at = datetime.now()
        if any(r.verdict == StepVerdict.ERROR for r in self.step_results):
            self.overall_verdict = StepVerdict.ERROR
        elif any(r.verdict == StepVerdict.FAIL for r in self.step_results):
            self.overall_verdict = StepVerdict.FAIL
        elif self.step_results and all(r.verdict == StepVerdict.SKIP for r in self.step_results):
            self.overall_verdict = StepVerdict.SKIP
        else:
            self.overall_verdict = StepVerdict.PASS
