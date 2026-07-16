"""Desense Δ 计算与判定。"""

from __future__ import annotations

from ..models import LimitsConfig, Measurement, StepResult, StepVerdict


def compute_delta(baseline: Measurement, interference: Measurement) -> float:
    return interference.value_db - baseline.value_db


def judge_step(
    step_name: str,
    module_id: str,
    baseline: Measurement,
    interference: Measurement,
    limits: LimitsConfig,
    phone_log_path: str = "",
) -> StepResult:
    delta = compute_delta(baseline, interference)
    limit = limits.max_desense_db
    if limit is None:
        verdict = StepVerdict.PASS
        message = f"Δ={delta:+.2f} dB（未配置限值）"
    elif delta <= limit:
        verdict = StepVerdict.PASS
        message = f"Δ={delta:+.2f} dB ≤ 限值 {limit} dB"
    else:
        verdict = StepVerdict.FAIL
        message = f"Δ={delta:+.2f} dB 超过限值 {limit} dB"

    return StepResult(
        step_name=step_name,
        module_id=module_id,
        baseline_value_db=baseline.value_db,
        interference_value_db=interference.value_db,
        delta_db=delta,
        verdict=verdict,
        limit_db=limit,
        unit=limits.unit,
        message=message,
        phone_log_path=phone_log_path,
    )
