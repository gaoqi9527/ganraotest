"""Manages instrument connections from config."""

from app.config import load_yaml_config
from app.instruments.registry import create_instrument, list_registered
from app.instruments.base import BaseInstrument
# Ensure built-in drivers are registered even outside FastAPI app startup.
import app.instruments.drivers.callbox.cmw500  # noqa: F401
import app.instruments.drivers.callbox.mt8821c  # noqa: F401


class InstrumentManager:
    """Manages instrument lifecycle — discovery, connection, status."""

    def __init__(self):
        self._instances: dict[str, BaseInstrument] = {}
        self._configs: list[dict] = []

    def list_configs(self) -> list[dict]:
        """Return instrument configurations from instruments.yaml."""
        if not self._configs:
            data = load_yaml_config("instruments.yaml")
            instruments = data.get("instruments", {})
            self._configs = [
                {
                    "id": k,
                    "name": v.get("name", k),
                    **{kk: vv for kk, vv in v.items() if kk != "name"},
                }
                for k, v in instruments.items()
            ]
        return self._configs

    def is_online(self, name: str) -> bool:
        key = self._resolve_instance_key(name)
        inst = self._instances.get(key)
        if inst:
            return inst.transport.is_connected
        return False

    async def connect(self, name: str) -> BaseInstrument:
        cfg = self._resolve_config(name)
        if not cfg:
            raise ValueError(f"Instrument '{name}' not found in config")
        key = cfg["id"]
        # MT8821C 等仪表通常只允许单连接，重连前先释放旧会话
        if key in self._instances:
            await self._instances[key].close()
            del self._instances[key]
        inst = create_instrument(cfg["instrument_type"], key, cfg.get("transport", {}))
        await inst.initialize()
        await inst.configure(cfg)
        self._instances[key] = inst
        return inst

    async def get_or_connect(self, name: str) -> BaseInstrument:
        """实验室分步：已连接则复用，避免每步断开重连。"""
        key = self._resolve_instance_key(name)
        inst = self._instances.get(key)
        if inst and inst.transport.is_connected:
            return inst
        return await self.connect(name)

    def get_instance(self, name: str) -> BaseInstrument | None:
        return self._instances.get(self._resolve_instance_key(name))

    async def disconnect(self, name: str) -> None:
        key = self._resolve_instance_key(name)
        inst = self._instances.pop(key, None)
        if inst:
            await inst.close()

    def _resolve_config(self, name: str) -> dict | None:
        for cfg in self.list_configs():
            if cfg["id"] == name or cfg["name"] == name:
                return cfg
        return None

    def _resolve_instance_key(self, name: str) -> str:
        cfg = self._resolve_config(name)
        if cfg:
            return cfg["id"]
        return name
