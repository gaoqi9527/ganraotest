"""Desense 测点调度引擎（架构图 8 步流程）。"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from .adb import AdbClient, AdbError
from .analysis import judge_step
from .config import load_config
from .instrument import UiHooks, create_instrument
from .models import RunReport, StepResult, StepVerdict, TestPlan
from .report import export_report


class Orchestrator:
    def __init__(
        self,
        plan: TestPlan,
        device_serial: str = "",
        output_dir: Path | None = None,
        dry_run: bool = False,
        on_log: Callable[[str], None] | None = None,
        ui_hooks: UiHooks | None = None,
    ):
        self.plan = plan
        self.dry_run = dry_run
        self.serial = device_serial or plan.device.serial
        self._log = on_log or print
        self._ui_hooks = ui_hooks

        cfg = load_config()
        report_cfg = cfg.get("report", {})
        orch_cfg = cfg.get("orchestrator", {})

        self.output_dir = output_dir or Path(report_cfg.get("output_dir", "desense_reports"))
        self.launch_delay = float(orch_cfg.get("launch_delay_seconds", 2))
        self.stop_delay = float(orch_cfg.get("stop_delay_seconds", 1))

        instrument_cfg = plan.instrument
        if dry_run:
            instrument_cfg.type = "mock"
        elif ui_hooks is not None:
            instrument_cfg.type = "manual"

        self.instrument = create_instrument(
            instrument_cfg,
            ui_hooks=ui_hooks if not dry_run else None,
        )

        self.adb: AdbClient | None = None
        if not dry_run:
            self.adb = AdbClient(
                serial=self.serial,
                package=plan.device.package,
            )

    def run(self) -> RunReport:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        session_dir = self.output_dir / stamp
        session_dir.mkdir(parents=True, exist_ok=True)

        report = RunReport(
            plan_name=self.plan.name,
            device_serial=self.serial,
            started_at=datetime.now(),
            output_dir=str(session_dir),
        )

        self._log("=== Desense 测试开始 ===")
        self._log(f"计划: {self.plan.name}")
        self._log(f"设备: {self.serial or '（干跑）'}")
        self._log(f"报告目录: {session_dir}")

        try:
            self._prepare_phone()
            self.instrument.setup()

            baseline_measurement = self._measure_baseline(session_dir)
            report.baseline = baseline_measurement

            for step in self.plan.steps:
                if not step.enabled:
                    report.step_results.append(StepResult(
                        step_name=step.name,
                        module_id=step.module_id,
                        baseline_value_db=baseline_measurement.value_db,
                        interference_value_db=baseline_measurement.value_db,
                        delta_db=0.0,
                        verdict=StepVerdict.SKIP,
                        limit_db=self.plan.limits.max_desense_db,
                        unit=self.plan.limits.unit,
                        message="步骤已禁用",
                    ))
                    continue

                result = self._run_step(step, baseline_measurement, session_dir)
                report.step_results.append(result)
                self._log(f"→ {result.step_name}: {result.message} [{result.verdict.value}]")

        except Exception as exc:
            report.step_results.append(StepResult(
                step_name="(异常)",
                module_id="",
                baseline_value_db=report.baseline.value_db if report.baseline else 0.0,
                interference_value_db=0.0,
                delta_db=0.0,
                verdict=StepVerdict.ERROR,
                limit_db=self.plan.limits.max_desense_db,
                unit=self.plan.limits.unit,
                message=str(exc),
            ))
            self._log(f"[错误] {exc}")
        finally:
            self._cleanup_phone()
            try:
                self.instrument.teardown()
            except Exception:
                pass
            report.finalize()
            csv_path, html_path = export_report(report, session_dir)
            self._log(f"=== 测试结束 · {report.overall_verdict.value} ===")
            self._log(f"CSV:  {csv_path}")
            self._log(f"HTML: {html_path}")

        return report

    def _prepare_phone(self) -> None:
        if self.adb is None:
            return
        devices = self.adb.devices()
        if not devices:
            raise AdbError("未检测到 ADB 设备，请连接手机并开启 USB 调试")
        if self.serial and self.serial not in devices:
            raise AdbError(f"设备 {self.serial} 未连接，当前: {', '.join(devices)}")
        if not self.serial and len(devices) == 1:
            self.serial = devices[0]
            self.adb.serial = self.serial

        self._log("[手机] 启动 APK MainActivity...")
        self.adb.launch_main_activity()
        time.sleep(self.launch_delay)
        self.adb.stop_all()
        time.sleep(self.stop_delay)

    def _cleanup_phone(self) -> None:
        if self.adb is None:
            return
        try:
            self.adb.stop_all()
        except AdbError:
            pass

    def _measure_baseline(self, session_dir: Path):
        baseline = self.plan.baseline
        self._log(f"[基准] {baseline.label}，稳定 {baseline.settle_seconds}s ...")

        if self.adb is not None:
            self.adb.stop_all()
            if baseline.module_id:
                self.adb.start_module(baseline.module_id)
            if baseline.screen_off:
                self.adb.screen_off()

        time.sleep(baseline.settle_seconds)
        measurement = self.instrument.measure(baseline.label, baseline.module_id or "baseline")

        log_path = self._pull_phone_log(session_dir, "baseline")
        if log_path:
            self._log(f"[手机] 日志: {log_path}")

        if self.adb is not None and baseline.module_id:
            self.adb.stop_all()
            time.sleep(self.stop_delay)

        self._log(f"[基准] {measurement.value_db:.2f} dBm")
        return measurement

    def _run_step(self, step, baseline_measurement, session_dir: Path) -> StepResult:
        self._log(f"[场景] {step.name} ({step.module_id})，稳定 {step.settle_seconds}s ...")

        if self.adb is not None:
            self.adb.start_module(step.module_id)

        time.sleep(step.settle_seconds)

        if step.measure_seconds > 0:
            time.sleep(step.measure_seconds)

        interference = self.instrument.measure(step.name, step.module_id)
        log_path = self._pull_phone_log(session_dir, step.module_id)
        log_str = str(log_path) if log_path else ""

        if self.adb is not None:
            self.adb.stop_all()
            time.sleep(self.stop_delay)

        return judge_step(
            step_name=step.name,
            module_id=step.module_id,
            baseline=baseline_measurement,
            interference=interference,
            limits=self.plan.limits,
            phone_log_path=log_str,
        )

    def _pull_phone_log(self, session_dir: Path, tag: str) -> Path | None:
        if self.adb is None:
            return None
        dest = session_dir / "phone_logs" / tag
        try:
            return self.adb.pull_logs(dest)
        except AdbError:
            return None
