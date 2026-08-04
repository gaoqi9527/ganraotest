"""自动探底 / 矩阵测试：仪表驻网等待（含第 20s 飞行模式开关）。"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

logger = logging.getLogger(__name__)

RegistrationLogFn = Callable[[str, dict[str, Any] | None, str], None]
PostAirplaneHook = Callable[[Any], Awaitable[None]]

DEFAULT_REGISTRATION_TIMEOUT_S = 60.0
DEFAULT_REGISTRATION_POLL_S = 2.0
DEFAULT_AIRPLANE_NUDGE_AT_S = 20.0
DEFAULT_AIRPLANE_GAP_S = 2.0


async def wait_for_cell_registration(
    inst,
    phone,
    *,
    timeout_s: float = DEFAULT_REGISTRATION_TIMEOUT_S,
    poll_interval_s: float = DEFAULT_REGISTRATION_POLL_S,
    airplane_nudge_at_s: float = DEFAULT_AIRPLANE_NUDGE_AT_S,
    airplane_gap_s: float = DEFAULT_AIRPLANE_GAP_S,
    require_phone: bool = True,
    band: str = "",
    dl_channel: int | None = None,
    ul_channel: int | None = None,
    log: RegistrationLogFn | None = None,
    test_run_id: str | None = None,
    post_airplane_hook: PostAirplaneHook | None = None,
) -> tuple[bool, dict[str, Any]]:
    """轮询等待仪表 CALLSTATIC=2；timeout 内第 20s 触发飞行模式开/关（间隔 2s）。

    飞行模式关闭后会重新起小区（CALLPROC ON + CALLSO）；LTE 初始握手可通过
    ``post_airplane_hook`` 额外下发 Start Call（CALLSA）以拉 UE attach。
    """
    from app.services.lab_run_control import lab_run_control

    loop = asyncio.get_running_loop()
    start = loop.time()
    deadline = start + max(float(timeout_s), 5.0)
    airplane_done = False
    poll_seq = 0
    last_state: dict[str, Any] = {
        "band": band,
        "dl_channel": dl_channel,
        "ul_channel": ul_channel,
        "timeout_s": timeout_s,
    }

    def emit(message: str, payload: dict[str, Any] | None = None, level: str = "info") -> None:
        if test_run_id and not lab_run_control.should_persist_logs(test_run_id):
            return
        merged = {**last_state, **(payload or {})}
        logger.info("[仪表驻网] %s | %s", message, merged)
        if log:
            log(message, merged, level)

    emit(
        "开始等待仪表驻网",
        {
            "timeout_s": timeout_s,
            "airplane_nudge_at_s": airplane_nudge_at_s,
            "airplane_gap_s": airplane_gap_s,
        },
    )

    while loop.time() < deadline:
        await lab_run_control.checkpoint(test_run_id)
        elapsed = loop.time() - start
        remaining = deadline - loop.time()

        if (
            not airplane_done
            and phone is not None
            and elapsed >= airplane_nudge_at_s
            and timeout_s >= airplane_nudge_at_s
        ):
            airplane_done = True
            emit(
                f"第 {airplane_nudge_at_s:.0f}s 触发飞行模式开关（间隔 {airplane_gap_s:.0f}s）",
                {"elapsed_s": round(elapsed, 1), "action": "airplane_nudge_start"},
            )
            try:
                await phone.set_airplane_mode(True)
                emit(
                    "飞行模式已打开",
                    {"elapsed_s": round(loop.time() - start, 1), "action": "airplane_on"},
                )
                await asyncio.sleep(airplane_gap_s)
                await phone.set_airplane_mode(False)
                emit(
                    "飞行模式已关闭",
                    {"elapsed_s": round(loop.time() - start, 1), "action": "airplane_off"},
                )
                await asyncio.sleep(0.5)
                try:
                    if post_airplane_hook is not None:
                        await post_airplane_hook(inst)
                        emit(
                            "飞行模式后仪表侧重配完成",
                            {
                                "elapsed_s": round(loop.time() - start, 1),
                                "action": "post_airplane_hook_done",
                            },
                        )
                    elif hasattr(inst, "start_cell"):
                        await inst.start_cell()
                        emit(
                            "飞行模式后重新起小区",
                            {
                                "elapsed_s": round(loop.time() - start, 1),
                                "action": "post_airplane_start_cell",
                            },
                        )
                        await asyncio.sleep(2.0)
                except Exception as exc:
                    emit(
                        "飞行模式后仪表侧动作失败",
                        {"error": str(exc), "action": "post_airplane_failed"},
                        level="warning",
                    )
                last_state["airplane_nudge_completed"] = True
            except Exception as exc:
                emit(
                    "飞行模式切换失败",
                    {"error": str(exc), "action": "airplane_failed"},
                    level="warning",
                )

        callstatic = None
        callstat = None
        callstatic_raw = None
        callstat_raw = None
        if hasattr(inst, "query_callstatic"):
            callstatic, callstatic_raw = await inst.query_callstatic()
        if hasattr(inst, "query_callstat"):
            callstat, callstat_raw = await inst.query_callstat()

        phone_registered: bool | None = None
        if phone is not None:
            try:
                phone_registered = await phone.is_network_registered()
            except Exception as exc:
                phone_registered = False
                last_state["phone_check_error"] = str(exc)

        # LTE/WCDMA 默认 Idle Regist=2；GSM profile 为 Idle=1（经 _is_registered_callstat）。
        if hasattr(inst, "_is_registered_callstat"):
            instrument_registered = bool(
                inst._is_registered_callstat(callstatic)
                if callstatic is not None
                else (
                    inst._is_registered_callstat(callstat)
                    if callstat is not None
                    else False
                )
            )
        else:
            instrument_registered = callstatic == 2
        poll_seq += 1
        poll_state: dict[str, Any] = {
            "band": band,
            "dl_channel": dl_channel,
            "ul_channel": ul_channel,
            "poll_seq": poll_seq,
            "elapsed_s": round(elapsed, 1),
            "remaining_s": round(max(0.0, remaining), 1),
            "callstatic": callstatic,
            "callstat": callstat,
            "callstatic_raw": callstatic_raw,
            "callstat_raw": callstat_raw,
            "phone_registered": phone_registered,
            "instrument_registered": instrument_registered,
        }
        last_state = poll_state

        phone_label = (
            "已注册"
            if phone_registered
            else ("未注册" if phone_registered is not None else "N/A")
        )
        emit(
            f"仪表驻网轮询 #{poll_seq}: CALLSTATIC={callstatic} CALLSTAT={callstat} 手机={phone_label}",
            {**poll_state, "action": "registration_poll"},
        )

        phone_ok = phone_registered if require_phone and phone is not None else True
        if instrument_registered and phone_ok:
            emit("仪表驻网成功", {**poll_state, "action": "registration_ok"})
            return True, poll_state

        sleep_s = min(poll_interval_s, max(0.5, remaining))
        await asyncio.sleep(sleep_s)

    emit("仪表驻网超时", {**last_state, "action": "registration_timeout"}, level="warning")
    return False, last_state
