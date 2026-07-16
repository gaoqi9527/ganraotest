"""Test sequencer — state machine that orchestrates desense testing."""

import asyncio
import json
import time
import yaml
from datetime import datetime, timezone
from dataclasses import dataclass, field
from sqlalchemy.orm import Session

from app.models import SessionLocal, TestRun, TestPlan, TestResult, TaskRecord
from app.instruments.drivers.callbox.base import BaseCallBox, SensitivityResult
from app.instruments.manager import InstrumentManager
from app.instruments.setup import build_instrument_setup, resolve_instrument_id
from app.phone.controller import PhoneController, PhoneState
from app.test_engine.recovery import RecoveryContext, RecoveryEngine
from app.test_engine.scheduler import build_scheduled_tasks


@dataclass
class Scenario:
    name: str
    display_name: str
    reference: bool = False
    phone_state: dict = field(default_factory=dict)


@dataclass
class TestConfig:
    technologies: list[str]
    bands: list[str]
    scenarios: list[Scenario]
    instrument: dict = field(default_factory=dict)
    auto_configure_instrument: bool = True
    stabilisation_delay_s: float = 3.0
    iterations: int = 3
    target_bler: float = 0.05
    power_start_dbm: float = -80.0
    power_stop_dbm: float = -110.0
    power_step_db: float = 1.0
    subframes_per_step: int = 200
    attach_timeout_s: float = 20.0
    attach_retry_count: int = 2
    measure_retry_count: int = 1
    floor_margin_db: float = 0.5
    recovery_profile: str = "default"
    task_overrides: list[dict] = field(default_factory=list)


def load_test_config(yaml_text: str) -> TestConfig:
    """Parse a YAML test plan into a TestConfig."""
    data = yaml.safe_load(yaml_text)
    settings = data.get("settings", {})
    scenarios = []
    for s in data.get("scenarios", []):
        scenarios.append(Scenario(
            name=s["name"],
            display_name=s.get("display_name", s["name"]),
            reference=s.get("reference", False),
            phone_state=s.get("phone_state", {}),
        ))

    # Collect all bands from all technologies
    bands = []
    for tech in data.get("technologies", []):
        for b in tech.get("bands", []):
            bands.append(b)

    return TestConfig(
        technologies=[t["name"] for t in data.get("technologies", [])],
        bands=bands,
        scenarios=scenarios,
        instrument=data.get("instrument") or {},
        auto_configure_instrument=bool(settings.get("auto_configure_instrument", True)),
        stabilisation_delay_s=settings.get("stabilisation_delay_s", 3.0),
        iterations=settings.get("iterations", 3),
        target_bler=float(settings.get("target_bler", 0.05)),
        power_start_dbm=float(settings.get("power_sweep", {}).get("start_dbm", -80)),
        power_stop_dbm=float(settings.get("power_sweep", {}).get("stop_dbm", -110)),
        power_step_db=float(settings.get("power_sweep", {}).get("step_db", 1)),
        subframes_per_step=int(settings.get("power_sweep", {}).get("measurements_per_step", 200)),
        attach_timeout_s=float(settings.get("attach_timeout_s", 20.0)),
        attach_retry_count=int(settings.get("attach_retry_count", 2)),
        measure_retry_count=int(settings.get("measure_retry_count", 1)),
        floor_margin_db=float(settings.get("floor_margin_db", 0.5)),
        recovery_profile=str(settings.get("recovery_profile", "default")),
        task_overrides=list(settings.get("task_overrides", []) or []),
    )


class TestSequencer:
    """Executes a desense test plan asynchronously."""

    def __init__(
        self,
        run_id: str,
        event_callback=None,
        resume: bool = False,
        include_failed: bool = False,
    ):
        self.run_id = run_id
        self._event_callback = event_callback or (lambda rid, evt: None)
        self._cancel = asyncio.Event()
        self._resume = resume
        self._include_failed = include_failed

    async def run(self) -> None:
        db = SessionLocal()
        try:
            run = db.query(TestRun).filter_by(id=self.run_id).first()
            plan = db.query(TestPlan).filter_by(id=run.test_plan_id).first()

            config = load_test_config(plan.yaml_config)
            callbox_name = run.callbox_name

            # Connect to callbox
            inst_mgr = InstrumentManager()
            self._emit("initializing", "Connecting to callbox...")
            callbox: BaseCallBox = await inst_mgr.connect(callbox_name)

            # Connect to phone
            phone = PhoneController(serial=run.phone_serial)
            recovery = RecoveryEngine(profile=config.recovery_profile)
            self._emit("initializing", "Phone connected")

            scenario_map = {s.name: s for s in config.scenarios}
            all_tasks = build_scheduled_tasks(config)
            task_record_map, pending_keys, completed_count = self._load_or_create_task_records(
                db=db,
                run_id=run.id,
                tasks=all_tasks,
                resume=self._resume,
                include_failed=self._include_failed,
            )
            if pending_keys:
                tasks = [t for t in all_tasks if self._task_key(t) in pending_keys]
            else:
                tasks = all_tasks
            total_measurements = len(all_tasks)
            step = completed_count
            ref_sensitivity_map: dict[tuple[str, str], float] = {}
            current_key: tuple[str, int, int] | None = None
            inst_id = resolve_instrument_id(callbox_name)
            # resume 时，用历史参考结果恢复 ref 映射，避免 test 点 desense 丢失
            if self._resume:
                self._hydrate_reference_cache(db, run.id, ref_sensitivity_map)

            for task in tasks:
                if self._cancel.is_set():
                    break

                task_key = self._task_key(task)
                rec_id = task_record_map.get(task_key)
                if rec_id is not None:
                    self._update_task_record(
                        db,
                        rec_id,
                        status="running",
                        started_at=datetime.now(timezone.utc),
                    )

                scenario = scenario_map[task.scenario_name]
                tech = task.technology
                ch_key = (task.band, task.channel_label)
                point_key = (task.band, task.dl_channel, task.ul_channel)

                if point_key != current_key:
                    self._emit(
                        "configuring",
                        f"自动配置仪表 {tech} {task.band}-{task.channel_label}",
                        band=task.band,
                        technology=tech,
                        channel_label=task.channel_label,
                        dl_channel=task.dl_channel,
                        ul_channel=task.ul_channel,
                    )
                    setup = build_instrument_setup(
                        inst_id,
                        task.band,
                        {
                            **(config.instrument or {}),
                            "dl_channel": task.dl_channel,
                            "ul_channel": task.ul_channel,
                        },
                    )
                    await callbox.apply_full_setup(setup)
                    current_key = point_key

                label = "Ref" if task.is_reference else scenario.display_name
                self._emit(
                    "measuring",
                    f"{label} {task.band}-{task.channel_label} (iter {task.iteration}/{config.iterations if not task.is_reference else 1})",
                    band=task.band,
                    scenario=scenario.name,
                    iteration=task.iteration,
                    channel_label=task.channel_label,
                )

                attach_ok, retry_count, fail_reason = await self._prepare_and_attach(
                    phone=phone,
                    callbox=callbox,
                    scenario=scenario,
                    config=config,
                    band_name=task.band,
                    iteration=task.iteration,
                    recovery=recovery,
                )

                if not attach_ok:
                    fail_result = self._build_attach_fail_result(
                        db=db,
                        run_id=run.id,
                        tech=tech,
                        band=task.band,
                        channel_label=task.channel_label,
                        scenario=scenario.name,
                        is_ref=task.is_reference,
                        iteration=max(task.iteration - 1, 0),
                        target_bler=config.target_bler,
                        retry_count=retry_count,
                        failure_reason=fail_reason,
                    )
                    if rec_id is not None:
                        self._finalize_task_record(
                            db=db,
                            record_id=rec_id,
                            result=fail_result,
                            status="fail",
                            retry_count=retry_count,
                            failure_reason=fail_reason,
                        )
                    else:
                        db.commit()
                    step += 1
                    self._emit_progress(step, total_measurements)
                    continue

                result = None
                meas_err = None
                for meas_attempt in range(max(config.measure_retry_count, 0) + 1):
                    try:
                        result = await callbox.measure_sensitivity(
                            target_bler=config.target_bler,
                            start_power=config.power_start_dbm,
                            stop_power=config.power_stop_dbm,
                            step=config.power_step_db,
                            measurements_per_step=config.subframes_per_step,
                            progress_callback=lambda p, b, _task=task, _sc=scenario: self._emit(
                                "measuring_progress",
                                f"{_sc.name} {_task.band}-{_task.channel_label}: {p:.1f} dBm",
                                band=_task.band,
                                scenario=_sc.name,
                                power_dbm=p,
                                bler=b,
                                channel_label=_task.channel_label,
                            ),
                        )
                        meas_err = None
                        break
                    except RuntimeError as exc:
                        meas_err = exc
                        if meas_attempt >= max(config.measure_retry_count, 0):
                            break
                        summary = await recovery.execute(
                            phone=phone,
                            callbox=callbox,
                            ctx=RecoveryContext(
                                failure_type="measure_fail",
                                attempt_index=meas_attempt,
                                band_name=task.band,
                                scenario_name=scenario.name,
                                iteration=task.iteration,
                            ),
                        )
                        self._emit(
                            "recovery",
                            f"Measure recovery L{summary['level']}: {', '.join(summary['actions'])}",
                            band=task.band,
                            scenario=scenario.name,
                            iteration=task.iteration,
                            retry_index=meas_attempt + 1,
                            channel_label=task.channel_label,
                        )

                if meas_err is not None or result is None:
                    fail_result = self._build_measurement_fail_result(
                        db=db,
                        run_id=run.id,
                        tech=tech,
                        band=task.band,
                        channel_label=task.channel_label,
                        scenario=scenario.name,
                        is_ref=task.is_reference,
                        iteration=max(task.iteration - 1, 0),
                        target_bler=config.target_bler,
                        retry_count=retry_count,
                        failure_reason=str(meas_err),
                    )
                    if rec_id is not None:
                        self._finalize_task_record(
                            db=db,
                            record_id=rec_id,
                            result=fail_result,
                            status="fail",
                            retry_count=retry_count,
                            failure_reason=str(meas_err),
                        )
                    else:
                        db.commit()
                    step += 1
                    self._emit_progress(step, total_measurements)
                    continue

                floor_hit = self._is_floor_hit(result, config)
                censored_type = "LOWER_BOUND" if floor_hit else None
                if task.is_reference:
                    ref_sensitivity_map[ch_key] = result.sensitivity_dbm
                    ref_sens = result.sensitivity_dbm
                    desense = None
                else:
                    ref_sens = ref_sensitivity_map.get(ch_key)
                    desense = None if (ref_sens is None or floor_hit) else round(ref_sens - result.sensitivity_dbm, 2)

                ok_result = self._build_success_result(
                    db,
                    run.id,
                    tech,
                    task.band,
                    task.channel_label,
                    scenario.name,
                    task.is_reference,
                    max(task.iteration - 1, 0),
                    result,
                    ref_sens,
                    desense,
                    attach_status="OK",
                    retry_count=retry_count,
                    floor_hit=floor_hit,
                    censored_type=censored_type,
                )
                if rec_id is not None:
                    self._finalize_task_record(
                        db=db,
                        record_id=rec_id,
                        result=ok_result,
                        status="pass",
                        retry_count=retry_count,
                        failure_reason=None,
                    )
                else:
                    db.commit()

                step += 1
                self._emit_progress(step, total_measurements)

            # Clean up
            await callbox.close()
            self._emit("completed", "Test completed", progress_pct=100.0)

        except Exception as e:
            err = str(e).strip() or f"{type(e).__name__}"
            self._emit("error", err)
            raise
        finally:
            db.close()

    def cancel(self) -> None:
        self._cancel.set()

    @staticmethod
    def _task_key(task) -> tuple:
        return (
            task.technology,
            task.band,
            task.channel_label,
            int(task.dl_channel),
            int(task.ul_channel),
            task.scenario_name,
            bool(task.is_reference),
            int(task.iteration),
        )

    def _create_task_records(self, db: Session, run_id: str, tasks: list) -> dict[tuple, int]:
        """为本次 run 的任务队列创建 TaskRecord，返回 task_key -> record_id。"""
        records: list[TaskRecord] = []
        for task in tasks:
            rec = TaskRecord(
                test_run_id=run_id,
                technology=task.technology,
                band=task.band,
                channel_label=task.channel_label,
                dl_channel=int(task.dl_channel),
                ul_channel=int(task.ul_channel),
                scenario=task.scenario_name,
                is_reference=bool(task.is_reference),
                iteration=int(task.iteration),
                status="pending",
            )
            records.append(rec)
            db.add(rec)
        db.commit()
        mapping = {}
        for task, rec in zip(tasks, records):
            mapping[self._task_key(task)] = rec.id
        return mapping

    def _load_or_create_task_records(
        self,
        db: Session,
        run_id: str,
        tasks: list,
        resume: bool,
        include_failed: bool,
    ) -> tuple[dict[tuple, int], set[tuple], int]:
        """加载或创建任务账本，返回映射、待执行 key 集、已完成计数。"""
        existing = db.query(TaskRecord).filter_by(test_run_id=run_id).all()
        if not existing:
            mapping = self._create_task_records(db, run_id, tasks)
            pending = set(mapping.keys())
            return mapping, pending, 0

        mapping: dict[tuple, int] = {}
        pending: set[tuple] = set()
        completed_count = 0
        for r in existing:
            key = (
                r.technology,
                r.band,
                r.channel_label,
                int(r.dl_channel),
                int(r.ul_channel),
                r.scenario,
                bool(r.is_reference),
                int(r.iteration),
            )
            mapping[key] = r.id
            if r.status == "pass":
                completed_count += 1
            elif r.status in ("pending", "running"):
                pending.add(key)
                if resume and r.status == "running":
                    r.status = "pending"
            elif include_failed and r.status == "fail":
                pending.add(key)
        if resume:
            db.commit()
        return mapping, pending, completed_count

    @staticmethod
    def _hydrate_reference_cache(db: Session, run_id: str, cache: dict[tuple[str, str], float]) -> None:
        refs = (
            db.query(TestResult)
            .filter_by(test_run_id=run_id, is_reference=True, attach_status="OK")
            .all()
        )
        for r in refs:
            cache[(r.band, r.channel_label or "M")] = r.sensitivity_dbm

    @staticmethod
    def _update_task_record(db: Session, record_id: int, commit: bool = True, **updates) -> None:
        rec = db.query(TaskRecord).filter_by(id=record_id).first()
        if not rec:
            return
        for k, v in updates.items():
            setattr(rec, k, v)
        if commit:
            db.commit()

    @staticmethod
    def _finalize_task_record(
        db: Session,
        record_id: int,
        result: TestResult,
        status: str,
        retry_count: int,
        failure_reason: str | None,
    ) -> None:
        """单任务原子提交：结果 + TaskRecord 终态一次性提交。"""
        db.flush()
        TestSequencer._update_task_record(
            db,
            record_id,
            commit=False,
            status=status,
            retry_count=retry_count,
            failure_reason=failure_reason,
            ended_at=datetime.now(timezone.utc),
            result_id=result.id,
        )
        db.commit()

    async def _apply_scenario(self, phone: PhoneController, scenario: Scenario) -> None:
        """Apply phone state from scenario config."""
        ps = scenario.phone_state
        state = PhoneState(
            screen=ps.get("screen", "off"),
            brightness=ps.get("brightness", 50),
            camera=ps.get("camera", "off"),
            vibration=ps.get("vibration", False),
            audio=ps.get("audio", False),
            cpu_load=ps.get("cpu_load", False),
            glyph=ps.get("glyph", False),
            charging=ps.get("charging", False),
            usb_data=ps.get("usb_data", False),
            emc_module=ps.get("emc_module", ""),
        )
        await phone.apply_state(state)

    async def _prepare_and_attach(
        self,
        phone: PhoneController,
        callbox: BaseCallBox,
        scenario: Scenario,
        config: TestConfig,
        band_name: str,
        iteration: int = 0,
        recovery: RecoveryEngine | None = None,
    ) -> tuple[bool, int, str | None]:
        """应用场景并等待注册，失败时按策略恢复重试。"""
        retries = max(config.attach_retry_count, 0)
        fail_detail = "ATTACH_TIMEOUT"
        for attempt in range(retries + 1):
            await self._apply_scenario(phone, scenario)
            await asyncio.sleep(config.stabilisation_delay_s)
            inst_ok = await callbox.wait_for_connection(timeout=config.attach_timeout_s)
            phone_ok = await phone.is_network_registered()
            if inst_ok and phone_ok:
                return True, attempt, None

            reasons = []
            if not inst_ok:
                reasons.append("仪表未驻网")
            if not phone_ok:
                reasons.append("手机未驻网")
            fail_detail = " / ".join(reasons) or "ATTACH_TIMEOUT"
            if not inst_ok and not phone_ok:
                failure_type = "attach_fail_both"
            elif not inst_ok:
                failure_type = "attach_fail_instrument"
            else:
                failure_type = "attach_fail_phone"

            self._emit(
                "attach_retry",
                f"Attach failed: {band_name}/{scenario.name} ({fail_detail}), retry {attempt + 1}/{retries}",
                band=band_name,
                scenario=scenario.name,
                iteration=iteration,
                retry_index=attempt + 1,
            )
            if attempt < retries:
                if recovery is not None:
                    summary = await recovery.execute(
                        phone=phone,
                        callbox=callbox,
                        ctx=RecoveryContext(
                            failure_type=failure_type,
                            attempt_index=attempt,
                            band_name=band_name,
                            scenario_name=scenario.name,
                            iteration=iteration,
                        ),
                    )
                    self._emit(
                        "recovery",
                        f"Recovery L{summary['level']}: {', '.join(summary['actions'])}",
                        band=band_name,
                        scenario=scenario.name,
                        iteration=iteration,
                        retry_index=attempt + 1,
                    )
                else:
                    await phone.recover_network_registration()

        return False, retries, fail_detail

    def _is_floor_hit(self, sens_result: SensitivityResult, config: TestConfig) -> bool:
        """灵敏度探底：结果触达扫频下限附近。"""
        return sens_result.sensitivity_dbm <= (config.power_stop_dbm + config.floor_margin_db)

    def _build_success_result(self, db: Session, run_id: str, tech: str, band: str, channel_label: str | None,
                              scenario: str, is_ref: bool, iteration: int,
                              sens_result: SensitivityResult,
                              ref_sens: float | None = None,
                              desense: float | None = None,
                              attach_status: str | None = None,
                              retry_count: int = 0,
                              failure_reason: str | None = None,
                              floor_hit: bool = False,
                              censored_type: str | None = None) -> TestResult:
        tr = TestResult(
            test_run_id=run_id,
            technology=tech,
            band=band,
            channel_label=channel_label,
            scenario=scenario,
            is_reference=is_ref,
            iteration=iteration,
            sensitivity_dbm=sens_result.sensitivity_dbm,
            target_bler=sens_result.target_bler,
            achieved_bler=sens_result.achieved_bler,
            reference_sensitivity_dbm=ref_sens,
            desense_db=desense,
            measured_at=datetime.now(timezone.utc),
            measurement_duration_s=sens_result.measurement_time_s,
            sweep_data_json=json.dumps(sens_result.sweep_data),
            attach_status=attach_status,
            retry_count=retry_count,
            failure_reason=failure_reason,
            floor_hit=floor_hit,
            censored_type=censored_type,
        )
        db.add(tr)
        return tr

    def _build_measurement_fail_result(
        self,
        db: Session,
        run_id: str,
        tech: str,
        band: str,
        channel_label: str | None,
        scenario: str,
        is_ref: bool,
        iteration: int,
        target_bler: float,
        retry_count: int,
        failure_reason: str | None,
    ) -> TestResult:
        tr = TestResult(
            test_run_id=run_id,
            technology=tech,
            band=band,
            channel_label=channel_label,
            scenario=scenario,
            is_reference=is_ref,
            iteration=iteration,
            sensitivity_dbm=0.0,
            target_bler=target_bler,
            achieved_bler=None,
            reference_sensitivity_dbm=None,
            desense_db=None,
            measured_at=datetime.now(timezone.utc),
            measurement_duration_s=0.0,
            sweep_data_json="[]",
            attach_status="MEASUREMENT_FAIL",
            retry_count=retry_count,
            failure_reason=failure_reason or "MEASUREMENT_FAIL",
            floor_hit=False,
            censored_type="N_A",
        )
        db.add(tr)
        return tr

    def _build_attach_fail_result(
        self,
        db: Session,
        run_id: str,
        tech: str,
        band: str,
        channel_label: str | None,
        scenario: str,
        is_ref: bool,
        iteration: int,
        target_bler: float,
        retry_count: int,
        failure_reason: str | None,
    ) -> TestResult:
        tr = TestResult(
            test_run_id=run_id,
            technology=tech,
            band=band,
            channel_label=channel_label,
            scenario=scenario,
            is_reference=is_ref,
            iteration=iteration,
            sensitivity_dbm=0.0,
            target_bler=target_bler,
            achieved_bler=None,
            reference_sensitivity_dbm=None,
            desense_db=None,
            measured_at=datetime.now(timezone.utc),
            measurement_duration_s=0.0,
            sweep_data_json="[]",
            attach_status="ATTACH_FAIL",
            retry_count=retry_count,
            failure_reason=failure_reason or "ATTACH_FAIL",
            floor_hit=False,
            censored_type="N_A",
        )
        db.add(tr)
        return tr

    def _emit(self, state: str, message: str, **kwargs) -> None:
        event = {"state": state, "message": message, "timestamp": time.time(), **kwargs}
        self._event_callback(self.run_id, event)

    def _emit_progress(self, step: int, total: int) -> None:
        pct = round(step / total * 100, 1) if total > 0 else 0
        self._emit("progress", f"Progress: {step}/{total}", progress_pct=pct)
