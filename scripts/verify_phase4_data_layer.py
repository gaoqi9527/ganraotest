"""Phase4 数据层验证：边测边存 + 续测逻辑（无需仪表）。"""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "platform" / "backend"
sys.path.insert(0, str(BACKEND))

from app.instruments.setup import build_instrument_setup
from app.models import SessionLocal, SearchLog, TaskRecord, TestResult, create_tables
from app.services.lab_resume import (
    finalize_lab_run,
    get_run_status,
    list_incomplete_tasks,
    reset_stale_running_tasks,
)
from app.services.task_persistence import (
    compute_desense_for_result,
    create_lab_test_run,
    deserialize_channel_config,
    load_run_channel_config,
    reopen_channel_task,
    save_run_channel_config,
    start_channel_task,
)
from app.instruments.drivers.callbox.base import SensitivityResult
from app.test_engine.channel_runner import ChannelRunConfig


def main() -> int:
    create_tables()
    db = SessionLocal()
    setup = build_instrument_setup(
        "mt8821_lte",
        "B3",
        {"output_level_dbm": -55.0, "dl_channel": 1575, "ul_channel": 19575},
    )
    cfg = ChannelRunConfig(
        instrument_id="mt8821_lte",
        band="B3",
        phone_serial="verify-serial",
        dl_channel=1575,
        ul_channel=19575,
    )

    run_id = create_lab_test_run(db, instrument_id="mt8821_lte", phone_serial="verify-serial")
    save_run_channel_config(db, run_id, cfg)

    # reference task
    ref_handle = start_channel_task(
        db,
        instrument_id="mt8821_lte",
        phone_serial="verify-serial",
        band="B3",
        setup=setup,
        scenario="idle",
        is_reference=True,
        test_run_id=run_id,
        iteration=0,
    )
    ref_handle.record_point({"power_dbm": -85.0, "bler": 0.0, "stage": "linear"})
    ref_sens = SensitivityResult(
        sensitivity_dbm=-97.5,
        target_bler=0.05,
        achieved_bler=0.04,
        sweep_data=[],
        measurement_time_s=1.0,
    )
    ref_handle.complete(ref_sens, setup, finalize_run=False)

    # scenario task partial
    sc_handle = start_channel_task(
        db,
        instrument_id="mt8821_lte",
        phone_serial="verify-serial",
        band="B3",
        setup=setup,
        scenario="camera",
        is_reference=False,
        test_run_id=run_id,
        iteration=0,
    )
    sc_handle.record_point({"power_dbm": -86.0, "bler": 0.01, "stage": "linear"})
    sc_handle.fail("simulated crash", finalize_run=False)

    incomplete = list_incomplete_tasks(db, run_id)
    assert len(incomplete) == 1, incomplete
    assert incomplete[0].status == "partial"

    reset_stale_running_tasks(db, run_id)
    reopened = reopen_channel_task(db, run_id, sc_handle.task_record_id, clear_points=True)
    reopened.record_point({"power_dbm": -85.0, "bler": 0.0, "stage": "linear"})
    reopened.record_point({"power_dbm": -95.0, "bler": 0.06, "stage": "linear"})
    sc_sens = SensitivityResult(
        sensitivity_dbm=-94.0,
        target_bler=0.05,
        achieved_bler=0.06,
        sweep_data=[],
        measurement_time_s=2.0,
    )
    result_id = reopened.complete(sc_sens, setup, finalize_run=False)
    result = db.query(TestResult).filter_by(id=result_id).first()
    task = db.query(TaskRecord).filter_by(id=sc_handle.task_record_id).first()
    compute_desense_for_result(db, run_id, task, result)
    db.commit()
    assert result.desense_db is not None and abs(result.desense_db - 3.5) < 0.01

    # 续测默认保留 search_log（clear_points=False）
    sc_handle2 = start_channel_task(
        db,
        instrument_id="mt8821_lte",
        phone_serial="verify-serial",
        band="B3",
        setup=setup,
        scenario="camera",
        is_reference=False,
        test_run_id=run_id,
        iteration=1,
    )
    sc_handle2.record_point({"power_dbm": -87.0, "bler": 0.02, "stage": "linear"})
    sc_handle2.fail("simulated crash 2", finalize_run=False)
    reset_stale_running_tasks(db, run_id)
    preserved = reopen_channel_task(db, run_id, sc_handle2.task_record_id, clear_points=False)
    preserved.record_point({"power_dbm": -88.0, "bler": 0.03, "stage": "linear"})
    pt_preserve = db.query(SearchLog).filter_by(task_record_id=sc_handle2.task_record_id).count()
    assert pt_preserve == 2, pt_preserve

    cfg2 = deserialize_channel_config(
        load_run_channel_config(db, run_id),
        test_run_id=run_id,
        resume_task_id=sc_handle.task_record_id,
    )
    assert cfg2.resume_task_id == sc_handle.task_record_id

    finalize_lab_run(db, run_id)
    status = get_run_status(db, run_id)
    assert status["task_summary"].get("pass") == 2
    pt_count = db.query(SearchLog).filter_by(task_record_id=sc_handle.task_record_id).count()
    assert pt_count == 2

    db.close()
    print("PASS phase4 data layer:", run_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
