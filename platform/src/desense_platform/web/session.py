"""Web UI 运行会话：后台线程 + 状态轮询。"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from ..instrument import UiHooks
from ..models import RunReport, StepVerdict
from ..orchestrator import Orchestrator
from ..plan_loader import load_test_plan


@dataclass
class MeasurePrompt:
    label: str
    module_id: str
    metric: str


@dataclass
class UiSession:
    phase: str = "idle"
    logs: list[str] = field(default_factory=list)
    measure_prompt: MeasurePrompt | None = None
    report: dict[str, Any] | None = None
    error: str | None = None
    started_at: str | None = None

    _setup_event: threading.Event = field(default_factory=threading.Event, repr=False)
    _measure_event: threading.Event = field(default_factory=threading.Event, repr=False)
    _measure_value: float | None = field(default=None, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _thread: threading.Thread | None = field(default=None, repr=False)

    def append_log(self, message: str) -> None:
        with self._lock:
            ts = datetime.now().strftime("%H:%M:%S")
            self.logs.append(f"[{ts}] {message}")

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            return {
                "phase": self.phase,
                "logs": list(self.logs),
                "measure_prompt": {
                    "label": self.measure_prompt.label,
                    "module_id": self.measure_prompt.module_id,
                    "metric": self.measure_prompt.metric,
                } if self.measure_prompt else None,
                "report": self.report,
                "error": self.error,
                "started_at": self.started_at,
            }

    def start(
        self,
        plan_path: Path,
        device_serial: str,
        dry_run: bool,
        output_dir: Path | None,
    ) -> None:
        with self._lock:
            if self.phase == "running":
                raise RuntimeError("测试正在进行中")
            self._reset_locked()

        def worker() -> None:
            try:
                plan = load_test_plan(plan_path)
                hooks = UiHooks(
                    confirm_setup=self._confirm_setup,
                    prompt_measure=self._prompt_measure,
                )
                orchestrator = Orchestrator(
                    plan=plan,
                    device_serial=device_serial,
                    output_dir=output_dir,
                    dry_run=dry_run,
                    on_log=self.append_log,
                    ui_hooks=None if dry_run else hooks,
                )
                report = orchestrator.run()
                self._finish(report)
            except Exception as exc:
                with self._lock:
                    self.phase = "error"
                    self.error = str(exc)
                    self.append_log(f"[错误] {exc}")

        self._thread = threading.Thread(target=worker, daemon=True)
        self._thread.start()

    def _reset_locked(self) -> None:
        self.phase = "running"
        self.logs = []
        self.measure_prompt = None
        self.report = None
        self.error = None
        self.started_at = datetime.now().isoformat(timespec="seconds")
        self._setup_event.clear()
        self._measure_event.clear()
        self._measure_value = None

    def _confirm_setup(self) -> None:
        with self._lock:
            self.phase = "wait_setup"
            self.append_log("[仪表] 请在界面确认仪表已按 SOP 配置完成")
        self._setup_event.wait()

    def confirm_setup(self) -> None:
        self._setup_event.set()
        with self._lock:
            if self.phase == "wait_setup":
                self.phase = "running"

    def _prompt_measure(self, label: str, module_id: str, metric: str) -> float:
        with self._lock:
            self.phase = "wait_measure"
            self.measure_prompt = MeasurePrompt(label, module_id, metric)
            self._measure_value = None
            self._measure_event.clear()
            self.append_log(f"[仪表] 请输入读数: {label} ({metric})")
        self._measure_event.wait()
        with self._lock:
            self.phase = "running"
            self.measure_prompt = None
            return float(self._measure_value or 0.0)

    def submit_measure(self, value: float) -> None:
        with self._lock:
            self._measure_value = value
        self._measure_event.set()

    def _finish(self, report: RunReport) -> None:
        with self._lock:
            self.phase = "done"
            self.measure_prompt = None
            self.report = {
                "plan_name": report.plan_name,
                "device_serial": report.device_serial,
                "overall_verdict": report.overall_verdict.value,
                "output_dir": report.output_dir,
                "baseline_db": report.baseline.value_db if report.baseline else None,
                "steps": [
                    {
                        "name": s.step_name,
                        "module_id": s.module_id,
                        "baseline_db": s.baseline_value_db,
                        "interference_db": s.interference_value_db,
                        "delta_db": s.delta_db,
                        "verdict": s.verdict.value,
                        "message": s.message,
                    }
                    for s in report.step_results
                ],
            }
            if report.overall_verdict == StepVerdict.FAIL:
                self.error = "部分场景超过限值"


# 全局单会话（实验室单工位）
SESSION = UiSession()
