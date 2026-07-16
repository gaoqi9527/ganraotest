"""单元测试：模型与 Desense 分析。"""

from datetime import datetime

from desense_platform.analysis import compute_delta, judge_step
from desense_platform.models import LimitsConfig, Measurement, StepVerdict, TestPlan


def test_test_plan_from_dict():
    plan = TestPlan.from_dict({
        "name": "测试",
        "baseline": {"settle_seconds": 5},
        "steps": [{"module_id": "cpu_stress", "settle_seconds": 10}],
    })
    assert plan.name == "测试"
    assert plan.steps[0].module_id == "cpu_stress"


def test_compute_delta():
    baseline = Measurement("b", "", -95.0, "dBm")
    interference = Measurement("i", "cpu_stress", -92.0, "dBm")
    assert compute_delta(baseline, interference) == 3.0


def test_judge_pass():
    baseline = Measurement("b", "", -95.0, "dBm")
    interference = Measurement("i", "music", -94.0, "dBm")
    result = judge_step("音乐", "music", baseline, interference, LimitsConfig(max_desense_db=3.0))
    assert result.verdict == StepVerdict.PASS
    assert result.delta_db == 1.0


def test_judge_fail():
    baseline = Measurement("b", "", -95.0, "dBm")
    interference = Measurement("i", "cpu_stress", -90.0, "dBm")
    result = judge_step("CPU", "cpu_stress", baseline, interference, LimitsConfig(max_desense_db=3.0))
    assert result.verdict == StepVerdict.FAIL
