"""WiFi 关联流程：对齐分步 W9（手机连 AP）+ W10（双侧完成检测）。"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from app.phone.controller import PhoneController


async def wifi_connect_phone_ap(
    phone: PhoneController,
    *,
    ssid: str,
    security: str = "open",
    password: str = "",
) -> dict[str, Any]:
    """W9：ADB 连接 CMW500 SoftAP。"""
    connect_out = await phone.connect_wifi_network(
        ssid,
        security=security,
        password=password,
    )
    return connect_out


async def wifi_wait_association_w10(
    inst,
    phone: PhoneController | None,
    *,
    ap_ssid: str,
    timeout_s: float,
    poll_interval_s: float = 1.0,
    skip_phone_connect: bool = False,
    phone_already_connected: bool | None = None,
) -> tuple[bool, dict[str, Any]]:
    """W10：轮询仪表 ASS + 手机已连目标 SSID，直到双侧就绪或超时。"""
    queries: list[str] = []
    if hasattr(inst, "_render_commands"):
        queries = inst._render_commands("connection_state_query")
    if not queries:
        queries = ["FETCh:WLAN:SIGN:STATe?"]

    deadline = time.monotonic() + max(float(timeout_s), 10.0)
    interval = max(float(poll_interval_s), 0.5)
    inst_associated = False
    phone_connected = False if phone else None
    if phone is not None and skip_phone_connect:
        phone_connected = True if phone_already_connected is not False else False
    last_state: str | None = None
    last_phone_info: dict[str, Any] = {}
    poll_count = 0

    while time.monotonic() < deadline:
        poll_count += 1
        for query in queries:
            if hasattr(inst, "scpi_query"):
                try:
                    response = await inst.scpi_query(query)
                except Exception as exc:
                    response = str(exc)
            elif hasattr(inst, "_try_query_many"):
                response = await inst._try_query_many([query])
            else:
                response = ""
            text = (response or "").strip()
            last_state = text.upper() if text else None
            if hasattr(inst, "_is_associated_state"):
                if inst._is_associated_state(text):
                    inst_associated = True

        if phone is not None and not skip_phone_connect:
            try:
                phone_connected, last_phone_info = await phone.is_wifi_connected_to(ap_ssid)
            except Exception as exc:
                last_phone_info = {"error": str(exc)}
                phone_connected = False

        if phone is not None:
            if inst_associated and phone_connected:
                break
        elif inst_associated:
            break
        await asyncio.sleep(interval)

    ok = inst_associated and (phone_connected if phone is not None else True)
    return ok, {
        "instrument_associated": inst_associated,
        "phone_wifi_connected": phone_connected,
        "parsed_state": last_state,
        "phone_wifi": last_phone_info or None,
        "poll_count": poll_count,
        "timeout_s": float(timeout_s),
        "skip_phone_connect": skip_phone_connect,
    }


async def wifi_associate_dut(
    inst,
    phone: PhoneController | None,
    *,
    ap_ssid: str,
    ap_security: str = "open",
    ap_password: str = "",
    timeout_s: float,
    poll_interval_s: float = 1.0,
    skip_phone_connect: bool = False,
) -> tuple[bool, dict[str, Any]]:
    """W9 → W10：先连手机（可选），再双侧轮询至关联完成。"""
    connect_out: dict[str, Any] | None = None
    if phone is not None and not skip_phone_connect:
        connect_out = await wifi_connect_phone_ap(
            phone,
            ssid=ap_ssid,
            security=ap_security,
            password=ap_password,
        )

    ok, state = await wifi_wait_association_w10(
        inst,
        phone,
        ap_ssid=ap_ssid,
        timeout_s=timeout_s,
        poll_interval_s=poll_interval_s,
        skip_phone_connect=skip_phone_connect,
        phone_already_connected=None if phone is None else skip_phone_connect,
    )
    if connect_out:
        state["phone_connect"] = connect_out
    return ok, state


def is_wifi_association_error(error: str | None) -> bool:
    text = str(error or "")
    return any(token in text for token in ("关联超时", "SoftAP", "连 CMW"))


def is_wifi_link_lost_error(error: str | None) -> bool:
    return "关联丢失" in str(error or "")


def is_wifi_initial_association_error(error: str | None) -> bool:
    text = str(error or "")
    return "关联超时" in text or ("关联" in text and "丢失" not in text and "超时" in text)
