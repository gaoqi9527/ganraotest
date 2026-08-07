"""Lab 矩阵/场景批次：协作式暂停 / 继续与停止控制。"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from app.services.active_run_store import clear_active_run, set_active_run

logger = logging.getLogger(__name__)


@dataclass
class LabRunSession:
    task: asyncio.Task
    instrument_name: str
    phone_serial: str
    output_level_dbm: float = -55.0
    paused: bool = False
    stop_requested: bool = False
    _resume_event: asyncio.Event = field(default_factory=asyncio.Event)

    def mark_running(self) -> None:
        self.paused = False
        self._resume_event.set()

    def mark_paused(self) -> None:
        self.paused = True
        self._resume_event.clear()


class LabRunControl:
    """跟踪后台批次；pause 仅阻塞后续控制动作，stop 取消任务并收尾。"""

    def __init__(self) -> None:
        self._sessions: dict[str, LabRunSession] = {}
        self._stop_modes: set[str] = set()

    def register(
        self,
        test_run_id: str,
        task: asyncio.Task,
        *,
        instrument_name: str,
        phone_serial: str,
        output_level_dbm: float,
    ) -> None:
        session = LabRunSession(
            task=task,
            instrument_name=instrument_name,
            phone_serial=phone_serial,
            output_level_dbm=float(output_level_dbm),
        )
        session.mark_running()
        self._sessions[test_run_id] = session
        self._stop_modes.discard(test_run_id)
        set_active_run(
            test_run_id,
            instrument_id=instrument_name,
            phone_serial=phone_serial,
            source="matrix",
        )

    def request_pause(self, test_run_id: str) -> bool:
        session = self._sessions.get(test_run_id)
        if session is None or session.task.done() or session.paused:
            return False
        session.mark_paused()
        logger.info("[LabRun] pause requested run=%s", test_run_id)
        return True

    def request_resume(self, test_run_id: str) -> bool:
        session = self._sessions.get(test_run_id)
        if session is None or session.task.done() or not session.paused:
            return False
        session.mark_running()
        logger.info("[LabRun] resume requested run=%s", test_run_id)
        return True

    def request_stop(self, test_run_id: str, *, output_level_dbm: float | None = None) -> bool:
        session = self._sessions.get(test_run_id)
        if session is None:
            return False
        if output_level_dbm is not None:
            session.output_level_dbm = float(output_level_dbm)
        session.stop_requested = True
        session.mark_running()
        self._stop_modes.add(test_run_id)
        if not session.task.done():
            session.task.cancel()
        logger.info("[LabRun] stop requested run=%s", test_run_id)
        return True

    def is_stop_requested(self, test_run_id: str | None) -> bool:
        if not test_run_id:
            return False
        session = self._sessions.get(test_run_id)
        return bool(session and session.stop_requested)

    def is_paused(self, test_run_id: str | None) -> bool:
        if not test_run_id:
            return False
        session = self._sessions.get(test_run_id)
        return bool(session and session.paused)

    def should_persist_logs(self, test_run_id: str | None) -> bool:
        """暂停期间不落库、不推送监控日志。"""
        return not self.is_paused(test_run_id)

    def get_mode(self, test_run_id: str) -> str | None:
        if test_run_id in self._stop_modes:
            return "stop"
        if self.is_paused(test_run_id):
            return "pause"
        return None

    def pop_stop_mode(self, test_run_id: str) -> bool:
        return test_run_id in self._stop_modes.pop(test_run_id, None) or test_run_id in self._stop_modes

    def consume_stop_mode(self, test_run_id: str) -> bool:
        stopped = test_run_id in self._stop_modes
        self._stop_modes.discard(test_run_id)
        return stopped

    def get_session(self, test_run_id: str) -> LabRunSession | None:
        return self._sessions.get(test_run_id)

    def unregister(self, test_run_id: str) -> LabRunSession | None:
        self._stop_modes.discard(test_run_id)
        session = self._sessions.pop(test_run_id, None)
        clear_active_run(test_run_id)
        return session

    def is_active(self, test_run_id: str) -> bool:
        session = self._sessions.get(test_run_id)
        return session is not None and not session.task.done()

    def list_active_run_ids(self) -> list[str]:
        return [
            test_run_id
            for test_run_id, session in self._sessions.items()
            if not session.task.done()
        ]

    def get_control_state(self, test_run_id: str) -> dict[str, bool]:
        session = self._sessions.get(test_run_id)
        if session is None:
            return {"active": False, "paused": False, "stop_requested": False}
        return {
            "active": not session.task.done(),
            "paused": session.paused,
            "stop_requested": session.stop_requested,
        }

    async def checkpoint(self, test_run_id: str | None) -> None:
        """在控制动作边界调用：暂停时阻塞，停止时抛出 CancelledError。"""
        if not test_run_id:
            return
        session = self._sessions.get(test_run_id)
        if session is None:
            return
        if session.stop_requested:
            raise asyncio.CancelledError("用户停止测试")
        if not session.paused:
            return
        logger.info("[LabRun] run=%s waiting at checkpoint (paused)", test_run_id)
        while session.paused:
            if session.stop_requested:
                raise asyncio.CancelledError("用户停止测试")
            try:
                await asyncio.wait_for(session._resume_event.wait(), timeout=0.5)
            except asyncio.TimeoutError:
                continue
        if session.stop_requested:
            raise asyncio.CancelledError("用户停止测试")


lab_run_control = LabRunControl()
