"""ADB 客户端：封装 EMC APK 广播控制与日志拉取。"""

from __future__ import annotations

import subprocess
from datetime import date
from pathlib import Path

from ..config import load_config, resolve_adb_path

ACTION_START = "com.emc.test.START"
ACTION_STOP = "com.emc.test.STOP"
ACTION_SCENARIO = "com.emc.test.SCENARIO"
EXTRA_MODULE = "module"


class AdbError(RuntimeError):
    pass


class AdbClient:
    def __init__(
        self,
        serial: str | None = None,
        package: str | None = None,
        adb_path: str | None = None,
    ):
        cfg = load_config().get("adb", {})
        self.serial = serial or ""
        self.package = package or cfg.get("package", "com.emc.testtool")
        self.receiver = cfg.get("receiver", "com.emc.automation.adb.AdbControlReceiver")
        self.activity = cfg.get("activity", f"{self.package}/.MainActivity")
        self.adb_path = adb_path or resolve_adb_path()
        self.log_remote_dirs = cfg.get("log_remote_dirs", [
            "/data/local/tmp/emc",
            f"/data/data/{self.package}/files/emc_logs",
        ])

    def _base_cmd(self) -> list[str]:
        cmd = [self.adb_path]
        if self.serial:
            cmd.extend(["-s", self.serial])
        return cmd

    def run(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        cmd = self._base_cmd() + list(args)
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if check and result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            raise AdbError(f"ADB 失败: {' '.join(cmd)}\n{detail}")
        return result

    def shell(self, command: str, check: bool = True) -> str:
        result = self.run("shell", command, check=check)
        return (result.stdout or "").strip()

    def devices(self) -> list[str]:
        output = self.run("devices").stdout or ""
        serials: list[str] = []
        for line in output.splitlines()[1:]:
            line = line.strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) >= 2 and parts[1] == "device":
                serials.append(parts[0])
        return serials

    def launch_main_activity(self) -> None:
        self.run("shell", "am", "start", "-n", self.activity)

    def broadcast(self, action: str, extras: dict[str, str] | None = None) -> None:
        cmd = [
            "shell", "am", "broadcast",
            "-a", action,
            "-n", f"{self.package}/{self.receiver}",
        ]
        for key, value in (extras or {}).items():
            cmd.extend(["--es", key, value])
        self.run(*cmd)

    def start_module(self, module_id: str) -> None:
        self.broadcast(ACTION_START, {EXTRA_MODULE: module_id})

    def stop_all(self) -> None:
        self.broadcast(ACTION_STOP)

    def start_scenario(self) -> None:
        self.broadcast(ACTION_SCENARIO)

    def screen_off(self) -> None:
        self.shell("input keyevent 26")

    def pidof(self) -> str | None:
        pid = self.shell(f"pidof {self.package}", check=False)
        return pid or None

    def pull_logs(self, dest_dir: Path) -> Path | None:
        dest_dir.mkdir(parents=True, exist_ok=True)
        today = date.today().isoformat()

        for remote in self.log_remote_dirs:
            local_target = dest_dir / Path(remote).name
            result = self.run("pull", remote, str(local_target), check=False)
            if result.returncode == 0:
                csv_files = list(local_target.rglob("*.csv"))
                if csv_files:
                    return csv_files[0]

        # run-as 降级拉取
        fallback = dest_dir / f"emc_log_{today}.csv"
        content = self.shell(
            f"run-as {self.package} cat files/emc_logs/emc_log_{today}.csv",
            check=False,
        )
        if content and "time,module" in content:
            fallback.write_text(content, encoding="utf-8")
            return fallback
        return None
