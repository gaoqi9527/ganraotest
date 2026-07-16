"""测试计划 JSON 加载。"""

from __future__ import annotations

import json
from pathlib import Path

from .models import TestPlan


def load_test_plan(path: Path | str) -> TestPlan:
    plan_path = Path(path)
    if not plan_path.exists():
        raise FileNotFoundError(f"测试计划不存在: {plan_path}")
    with plan_path.open(encoding="utf-8") as f:
        data = json.load(f)
    return TestPlan.from_dict(data)
