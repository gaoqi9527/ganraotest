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
        self._transport_overrides: dict[str, dict[str, str | int]] = {}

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

    def get_active_transport(self, name: str) -> dict:
        """返回当前生效的 transport（含运行时 host/port 覆盖）。"""
        cfg = self._resolve_config(name) or {}
        transport = dict(cfg.get("transport") or {})
        key = cfg.get("id") or name
        override = self._transport_overrides.get(key)
        if override:
            transport.update(override)
        return transport

    async def connect(
        self,
        name: str,
        transport_override: dict[str, str | int | None] | None = None,
    ) -> BaseInstrument:
        cfg = self._resolve_config(name)
        if not cfg:
            raise ValueError(f"Instrument '{name}' not found in config")
        key = cfg["id"]
        transport = dict(cfg.get("transport") or {})
        if transport_override:
            host = transport_override.get("host")
            port = transport_override.get("port")
            if host is not None and str(host).strip():
                transport["host"] = str(host).strip()
            if port is not None:
                transport["port"] = int(port)
            self._transport_overrides[key] = {
                "host": transport["host"],
                "port": transport["port"],
            }
        elif key in self._transport_overrides:
            transport.update(self._transport_overrides[key])

        # 同一 host:port 只允许一个会话。LTE/WCDMA 是两个 profile，但共用一台 MT8821。
        await self._disconnect_same_endpoint(
            host=str(transport.get("host") or ""),
            port=int(transport.get("port") or 0),
            keep_key=key,
        )

        # 本 profile 旧会话也先释放
        if key in self._instances:
            await self._instances[key].close()
            del self._instances[key]
        inst = create_instrument(cfg["instrument_type"], key, transport)
        await inst.initialize()
        await inst.configure(cfg)
        self._instances[key] = inst
        return inst

    async def _disconnect_same_endpoint(
        self,
        *,
        host: str,
        port: int,
        keep_key: str,
    ) -> None:
        """断开占用同一 TCP 端点的其它仪表会话（例如 mt8821_lte ↔ mt8821_wcdma）。"""
        if not host or not port:
            return
        victim_keys: list[str] = []
        for inst_key, inst in list(self._instances.items()):
            if inst_key == keep_key:
                continue
            other = self.get_active_transport(inst_key)
            if str(other.get("host") or "") == host and int(other.get("port") or 0) == port:
                victim_keys.append(inst_key)
        for inst_key in victim_keys:
            await self.disconnect(inst_key)

    async def get_or_connect(self, name: str) -> BaseInstrument:
        """实验室分步：已连接则复用，避免每步断开重连。"""
        key = self._resolve_instance_key(name)
        inst = self._instances.get(key)
        if inst and inst.transport.is_connected:
            # 热更新 scpi_profile（例如 WCDMA 去掉 SWP），避免旧会话残留 LTE 命令
            cfg = self._resolve_config(name)
            if cfg and hasattr(inst, "configure"):
                await inst.configure(cfg)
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
