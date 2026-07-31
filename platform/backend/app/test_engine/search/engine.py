"""SearchEngine：粗扫 / 二分 / 精扫 三阶段探底。"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

MeasureFn = Callable[[float], Awaitable[dict]]
PointRecordedFn = Callable[[dict], None]


@dataclass
class SearchConfig:
    """探底搜索参数。"""

    target_bler: float = 0.05
    upper_limit: float = -80.0
    lower_limit: float = -120.0
    coarse_step: float = 2.0
    fine_step: float = 0.2
    binary_threshold_db: float = 0.2
    debounce_repeat_count: int = 1
    max_fine_steps: int = 5
    gray_low: float = 0.04
    gray_high: float = 0.06


@dataclass
class SearchResult:
    """统一输出结构。"""

    sensitivity: float
    bler: float
    target_bler: float
    sweep_data: list[dict] = field(default_factory=list)
    measurement_time_s: float = 0.0
    sensitivity_rsrp_report: float | None = None

    def as_dict(self) -> dict:
        return {"sensitivity": round(self.sensitivity, 2), "bler": round(self.bler, 4)}


class LinkLostError(RuntimeError):
    """探底过程中 UE 掉链或发射功率过低，测量无效。"""


class SearchEngine:
    """探底搜索引擎：LinearSearch -> BinarySearch -> FineSearch。"""

    @staticmethod
    def _link_abort_reason(point: dict) -> str | None:
        if point.get("link_lost"):
            return str(point.get("link_abort_reason") or "链路失效")
        return None

    @staticmethod
    def _premature_call_drop_reason(
        fail_point: dict | None,
        pass_point: dict | None,
        cfg: SearchConfig,
    ) -> str | None:
        """掉线但未真正摸到 BER 门限时，禁止把掉线邻点当灵敏度。

        判定：fail 带 call_dropped，且无 PASS，或上一 PASS 的 BER 仍低于
        0.8×target（尚未接近门限）。仅当上一 PASS 已很接近目标时，才允许
        把弱场掉线当作 FAIL 边界继续探底。
        """
        if not fail_point or not fail_point.get("call_dropped"):
            return None
        detail = str(
            fail_point.get("call_drop_reason")
            or fail_point.get("link_abort_reason")
            or "呼叫已断开"
        )
        if pass_point is None:
            return f"{detail}（无有效 PASS，未达 BER 门限）"
        pass_ber = float(pass_point.get("bler") or 0.0)
        # 收紧：必须已接近目标门限（80%），避免 BER≈0 时掉线把上一 PASS 当成灵敏度。
        near_threshold = float(cfg.target_bler) * 0.8
        if pass_ber < near_threshold:
            return (
                f"{detail}（上一 PASS BER={pass_ber:.4f} 远低于目标 "
                f"{cfg.target_bler:.4f}，不作为灵敏度）"
            )
        return None

    @staticmethod
    def _is_false_fail_confirm(
        confirmed: dict,
        is_pass: Callable[[float], bool],
    ) -> bool:
        """首个 FAIL 确认复测若仍 PASS（且未掉线），视为假 FAIL，应继续粗扫。"""
        if confirmed.get("link_lost") or confirmed.get("call_dropped"):
            return False
        if confirmed.get("all_fail") is True:
            return False
        raw = confirmed.get("bler")
        bler = float(raw) if raw is not None else 1.0
        return bool(is_pass(bler))

    @staticmethod
    def _record_point(on_point_recorded: PointRecordedFn | None, point: dict) -> None:
        if on_point_recorded:
            on_point_recorded(point)

    async def search(
        self,
        measure_at_power: MeasureFn,
        *,
        measure_debounced: MeasureFn | None = None,
        pass_condition: Callable[[float], bool] | None = None,
        upper_limit: float | None = None,
        lower_limit: float | None = None,
        config: SearchConfig | None = None,
        progress_callback: Callable[[float, float], None] | None = None,
        on_point_recorded: PointRecordedFn | None = None,
    ) -> SearchResult:
        """执行三阶段探底，返回统一结果。"""
        cfg = config or SearchConfig()
        if upper_limit is not None:
            cfg.upper_limit = float(upper_limit)
        if lower_limit is not None:
            cfg.lower_limit = float(lower_limit)
        is_pass = pass_condition or (lambda b: b < cfg.target_bler)
        debounced = measure_debounced or measure_at_power

        t0 = time.monotonic()
        sweep_data: list[dict] = []
        last_bler = 1.0
        pass_point: dict | None = None
        fail_point: dict | None = None
        confirmed_fail: dict | None = None
        start_power = float(cfg.upper_limit)
        step = max(0.05, float(cfg.coarse_step))
        max_rounds = int((float(cfg.upper_limit) - float(cfg.lower_limit)) / step) + 8

        for _round in range(max(1, max_rounds)):
            lin_pass, lin_fail, linear_data = await self._linear_search(
                measure_at_power,
                is_pass,
                cfg,
                progress_callback,
                on_point_recorded,
                start_power=start_power,
                seed_pass=pass_point,
            )
            sweep_data.extend(linear_data)
            if linear_data:
                last_bler = linear_data[-1]["bler"]
            if lin_pass is not None:
                pass_point = lin_pass
            fail_point = lin_fail

            # 链路失效：不得用断链前 PASS 点代替算法结果，交由上层 Recovery 后整轮重测。
            if linear_data and linear_data[-1].get("link_lost"):
                reason = self._link_abort_reason(linear_data[-1]) or "链路失效"
                raise LinkLostError(f"探底中链路失效: {reason}")

            if fail_point and fail_point.get("link_lost"):
                reason = self._link_abort_reason(fail_point) or "链路失效"
                raise LinkLostError(f"探底中链路失效: {reason}")

            premature = self._premature_call_drop_reason(fail_point, pass_point, cfg)
            if premature:
                raise LinkLostError(f"探底中链路失效: {premature}")

            if fail_point is None:
                sensitivity = round(
                    float(pass_point["power_dbm"]) if pass_point else cfg.lower_limit, 1
                )
                return SearchResult(
                    sensitivity=round(sensitivity, 2),
                    bler=last_bler,
                    target_bler=cfg.target_bler,
                    sweep_data=sweep_data,
                    measurement_time_s=time.monotonic() - t0,
                    sensitivity_rsrp_report=(
                        pass_point.get("rsrp_report") if pass_point else None
                    ),
                )

            # 首个 FAIL：debounce>1 时才同功率复测；=1 时沿用粗扫结果
            if int(cfg.debounce_repeat_count or 1) <= 1:
                confirmed_fail = {**fail_point, "stage": "first_fail_confirm"}
                if sweep_data:
                    sweep_data[-1] = confirmed_fail
            else:
                confirmed_fail = await debounced(float(fail_point["power_dbm"]))
                confirmed_fail = {**confirmed_fail, "stage": "first_fail_confirm"}
                sweep_data.append(confirmed_fail)
                self._record_point(on_point_recorded, confirmed_fail)
            last_bler = confirmed_fail["bler"]
            if progress_callback:
                progress_callback(
                    float(confirmed_fail["power_dbm"]), confirmed_fail["bler"]
                )
            if confirmed_fail.get("link_lost"):
                reason = self._link_abort_reason(confirmed_fail) or "链路失效"
                raise LinkLostError(f"探底中链路失效: {reason}")
            premature = self._premature_call_drop_reason(
                confirmed_fail, pass_point, cfg
            )
            if premature:
                raise LinkLostError(f"探底中链路失效: {premature}")

            # 假 FAIL：确认复测 PASS → 撤销该 FAIL，从下一档继续粗扫
            if self._is_false_fail_confirm(confirmed_fail, is_pass):
                confirmed_fail = {
                    **confirmed_fail,
                    "false_fail_revoked": True,
                }
                sweep_data[-1] = confirmed_fail
                if pass_point is None or float(confirmed_fail["power_dbm"]) <= float(
                    pass_point["power_dbm"]
                ):
                    pass_point = confirmed_fail
                start_power = round(
                    float(fail_point["power_dbm"]) - float(cfg.coarse_step), 4
                )
                if start_power < float(cfg.lower_limit):
                    fail_point = None
                    confirmed_fail = None
                    break
                continue

            # 确认仍为 FAIL：进入二分/精扫
            break
        else:
            raise LinkLostError("粗扫假 FAIL 撤销次数过多，测量无效")

        if fail_point is None or confirmed_fail is None:
            sensitivity = round(
                float(pass_point["power_dbm"]) if pass_point else cfg.lower_limit, 1
            )
            return SearchResult(
                sensitivity=round(sensitivity, 2),
                bler=last_bler,
                target_bler=cfg.target_bler,
                sweep_data=sweep_data,
                measurement_time_s=time.monotonic() - t0,
                sensitivity_rsrp_report=(
                    pass_point.get("rsrp_report") if pass_point else None
                ),
            )

        # 方案 B：有 PASS/FAIL 邻点则一律先二分再短精扫
        if pass_point is not None:
            best_pass, extra, last_bler = await self._binary_then_fine(
                measure_at_power,
                debounced,
                pass_point,
                confirmed_fail,
                cfg,
                progress_callback,
                on_point_recorded,
            )
            sweep_data.extend(extra)
        else:
            best_pass, extra, last_bler = await self._fine_search(
                measure_at_power,
                debounced,
                float(fail_point["power_dbm"]),
                pass_point,
                cfg,
                progress_callback,
                on_point_recorded=on_point_recorded,
                stage="fine_from_first_fail",
                from_pass_side=False,
            )
            sweep_data.extend(extra)

        sensitivity = (
            round(float(best_pass["power_dbm"]), 1) if best_pass else cfg.lower_limit
        )
        rsrp = best_pass.get("rsrp_report") if best_pass else None
        # achieved_bler：取灵敏度点自身 BER，避免最后一次 FAIL/掉线把结果写成 1.0
        achieved = (
            float(best_pass["bler"])
            if best_pass is not None and best_pass.get("bler") is not None
            else last_bler
        )
        if sweep_data:
            sweep_data[-1] = {
                **sweep_data[-1],
                "sensitivity_dbm": round(sensitivity, 2),
                "sensitivity_rsrp_report": rsrp,
            }
        return SearchResult(
            sensitivity=round(sensitivity, 2),
            bler=achieved,
            target_bler=cfg.target_bler,
            sweep_data=sweep_data,
            measurement_time_s=time.monotonic() - t0,
            sensitivity_rsrp_report=rsrp,
        )

    async def _linear_search(
        self,
        measure_fn: MeasureFn,
        is_pass: Callable[[float], bool],
        cfg: SearchConfig,
        progress_callback,
        on_point_recorded: PointRecordedFn | None = None,
        *,
        start_power: float | None = None,
        seed_pass: dict | None = None,
    ) -> tuple[dict | None, dict | None, list[dict]]:
        """LinearSearch：粗步进找首个 fail 点。"""
        sweep_data: list[dict] = []
        pass_point: dict | None = seed_pass
        fail_point: dict | None = None
        power = float(cfg.upper_limit if start_power is None else start_power)
        while power >= cfg.lower_limit:
            point = await measure_fn(power)
            point = {**point, "stage": "linear"}
            sweep_data.append(point)
            self._record_point(on_point_recorded, point)
            if progress_callback:
                progress_callback(power, point["bler"])
            abort = self._link_abort_reason(point)
            if abort:
                if pass_point is not None:
                    fail_point = point
                break
            if not is_pass(point["bler"]):
                fail_point = point
                break
            pass_point = point
            power = round(power - cfg.coarse_step, 4)
        return pass_point, fail_point, sweep_data

    async def _binary_then_fine(
        self,
        measure_fn: MeasureFn,
        debounced_fn: MeasureFn,
        pass_point: dict,
        confirmed_fail: dict,
        cfg: SearchConfig,
        progress_callback,
        on_point_recorded: PointRecordedFn | None = None,
    ) -> tuple[dict, list[dict], float]:
        """BinarySearch + FineSearch。"""
        left_fail = float(confirmed_fail["power_dbm"])
        right_pass = float(pass_point["power_dbm"])
        best_pass = pass_point
        extra: list[dict] = []
        last_bler = confirmed_fail["bler"]

        while right_pass - left_fail > cfg.binary_threshold_db:
            mid = round((right_pass + left_fail) / 2.0, 1)
            mid_once = await measure_fn(mid)
            if (
                int(cfg.debounce_repeat_count or 1) > 1
                and cfg.gray_low <= mid_once["bler"] <= cfg.gray_high
            ):
                mid_point = await debounced_fn(mid)
            else:
                mid_point = {
                    **mid_once,
                    "samples": [mid_once["bler"]],
                    "all_fail": mid_once["bler"] >= cfg.target_bler,
                    "has_pass": mid_once["bler"] < cfg.target_bler,
                }
            mid_point = {**mid_point, "stage": "binary"}
            extra.append(mid_point)
            self._record_point(on_point_recorded, mid_point)
            last_bler = mid_point["bler"]
            if progress_callback:
                progress_callback(mid, mid_point["bler"])
            if self._link_abort_reason(mid_point):
                reason = self._link_abort_reason(mid_point) or "链路失效"
                raise LinkLostError(f"探底中链路失效: {reason}")
            premature = self._premature_call_drop_reason(mid_point, best_pass, cfg)
            if premature:
                raise LinkLostError(f"探底中链路失效: {premature}")
            if mid_point.get("all_fail") or mid_point["bler"] >= cfg.target_bler:
                left_fail = mid
            else:
                right_pass = mid
                best_pass = mid_point

        fine_best, fine_extra, fine_bler = await self._fine_search(
            measure_fn,
            debounced_fn,
            right_pass,
            best_pass,
            cfg,
            progress_callback,
            on_point_recorded=on_point_recorded,
            stage="fine",
            left_bound=left_fail,
            from_pass_side=True,
        )
        extra.extend(fine_extra)
        return fine_best, extra, fine_bler

    @staticmethod
    def _needs_fine_debounce(bler: float, cfg: SearchConfig) -> bool:
        """精扫：debounce>1 且 FAIL/灰区才复测。"""
        if int(cfg.debounce_repeat_count or 1) <= 1:
            return False
        if bler >= cfg.target_bler:
            return True
        return cfg.gray_low <= bler <= cfg.gray_high

    async def _measure_fine_point(
        self,
        probe: float,
        measure_fn: MeasureFn,
        debounced_fn: MeasureFn,
        cfg: SearchConfig,
    ) -> dict:
        """精扫测点：PASS 单次测量；出现 FAIL/灰区再防抖。"""
        once = await measure_fn(probe)
        bler = float(once["bler"])
        if not SearchEngine._needs_fine_debounce(bler, cfg):
            return {
                **once,
                "samples": [bler],
                "all_fail": False,
                "has_pass": True,
                "fine_debounced": False,
            }
        confirmed = await debounced_fn(probe)
        return {**confirmed, "fine_debounced": True}

    async def _fine_search(
        self,
        measure_fn: MeasureFn,
        debounced_fn: MeasureFn,
        start_power: float,
        pass_point: dict | None,
        cfg: SearchConfig,
        progress_callback,
        on_point_recorded: PointRecordedFn | None = None,
        *,
        stage: str = "fine",
        left_bound: float | None = None,
        from_pass_side: bool = True,
    ) -> tuple[dict | None, list[dict], float]:
        """FineSearch：0.2 dB 短精扫；PASS 不防抖，FAIL 才防抖。"""
        extra: list[dict] = []
        best_pass = pass_point
        consecutive_fail = 0
        last_bler = 1.0
        floor = left_bound if left_bound is not None else cfg.lower_limit
        if from_pass_side:
            probe = round(float(start_power) - cfg.fine_step, 1)
        else:
            probe = round(float(start_power), 1)
        stop_after_fails = max(1, min(3, int(cfg.debounce_repeat_count or 1)))
        max_steps = max(1, int(cfg.max_fine_steps))
        steps_done = 0

        while probe >= floor and probe >= cfg.lower_limit and steps_done < max_steps:
            p = await self._measure_fine_point(probe, measure_fn, debounced_fn, cfg)
            p = {**p, "stage": stage}
            extra.append(p)
            self._record_point(on_point_recorded, p)
            last_bler = p["bler"]
            steps_done += 1
            if progress_callback:
                progress_callback(probe, p["bler"])
            if self._link_abort_reason(p):
                reason = self._link_abort_reason(p) or "链路失效"
                raise LinkLostError(f"探底中链路失效: {reason}")
            premature = self._premature_call_drop_reason(p, best_pass, cfg)
            if premature:
                raise LinkLostError(f"探底中链路失效: {premature}")
            is_fail = bool(p.get("all_fail")) or float(p["bler"]) >= cfg.target_bler
            if is_fail:
                consecutive_fail += 1
            else:
                consecutive_fail = 0
                best_pass = p
            if consecutive_fail >= stop_after_fails:
                break
            probe = round(probe - cfg.fine_step, 1)

        return best_pass, extra, last_bler
