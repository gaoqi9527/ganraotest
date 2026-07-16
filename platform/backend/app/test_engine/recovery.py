"""Recovery Engine：注册失败/测量异常的分级恢复策略。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any
import logging

from app.config import load_yaml_config

logger = logging.getLogger(__name__)


@dataclass
class RecoveryContext:
    """恢复上下文。"""

    failure_type: str
    attempt_index: int
    band_name: str
    scenario_name: str
    iteration: int


class RecoveryEngine:
    """按配置执行 Level1~Level5 恢复动作。"""

    def __init__(self, profile: str = "default"):
        self.profile = profile
        cfg = load_yaml_config("recovery.yaml")
        defaults = cfg.get("defaults") or {}
        profiles = cfg.get("profiles") or {}
        self._profile_cfg = {**defaults, **(profiles.get(profile) or {})}

    def _choose_level(self, failure_type: str, attempt_index: int) -> int:
        level_map = self._profile_cfg.get("level_by_attempt") or {}
        seq = level_map.get(failure_type) or level_map.get("default") or [1, 2, 3]
        idx = min(max(attempt_index, 0), len(seq) - 1)
        level = int(seq[idx])
        return max(1, min(5, level))

    async def _safe_call(self, obj: Any, method_name: str, *args, **kwargs) -> bool:
        fn = getattr(obj, method_name, None)
        if not callable(fn):
            return False
        try:
            await fn(*args, **kwargs)
            return True
        except Exception as exc:
            logger.warning("Recovery action failed: %s.%s -> %s", type(obj).__name__, method_name, exc)
            return False

    async def execute(self, phone, callbox, ctx: RecoveryContext) -> dict:
        """执行一次恢复动作，返回动作摘要。"""
        level = self._choose_level(ctx.failure_type, ctx.attempt_index)
        wait_s = float(self._profile_cfg.get("post_action_wait_s", 2.0))
        actions: list[str] = []
        cfg = self._profile_cfg or {}

        # Level 1: 手机网络恢复（最轻）
        if level >= 1:
            if await self._safe_call(phone, "recover_network_registration"):
                actions.append("phone.recover_network_registration")

        # Level 2: 清呼叫状态 + End Call
        if level >= 2:
            if await self._safe_call(callbox, "refresh_call_status"):
                actions.append("callbox.refresh_call_status")
            if await self._safe_call(callbox, "end_call"):
                actions.append("callbox.end_call")

        # Level 3: 起小区
        if level >= 3:
            if await self._safe_call(callbox, "start_cell"):
                actions.append("callbox.start_cell")

        # Level 4: 小区重启（先关后开）
        if level >= 4:
            if await self._safe_call(callbox, "stop_cell"):
                actions.append("callbox.stop_cell")
            if await self._safe_call(callbox, "start_cell"):
                actions.append("callbox.start_cell")

        # Level 5: 重动作（ADB 重连 / 仪表重连 / 可选手机重启）
        if level >= 5:
            if await self._safe_call(phone, "adb_reconnect", float(cfg.get("adb_reconnect_wait_s", 2.0))):
                actions.append("phone.adb_reconnect")
            if await self._safe_call(callbox, "rebuild_connection"):
                actions.append("callbox.rebuild_connection")
            # 手机重启放在最后，避免每次 L5 都必定重启；由配置控制是否启用
            if bool(cfg.get("enable_phone_reboot_level5", True)):
                if await self._safe_call(
                    phone,
                    "reboot_and_wait",
                    float(cfg.get("phone_reboot_timeout_s", 180.0)),
                    float(cfg.get("phone_reboot_poll_s", 3.0)),
                ):
                    actions.append("phone.reboot_and_wait")

        await asyncio.sleep(wait_s)
        return {"level": level, "actions": actions}

