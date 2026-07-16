"""Base instrument abstraction."""

from abc import ABC
from app.instruments.transport.base import BaseTransport


class BaseInstrument(ABC):
    """Base class for all instruments."""

    def __init__(self, name: str, transport: BaseTransport):
        self.name = name
        self.transport = transport
        self._idn: str | None = None

    async def initialize(self) -> None:
        await self.transport.connect()
        self._idn = await self.transport.query("*IDN?")

    async def configure(self, config: dict) -> None:
        """Inject runtime config loaded from instruments.yaml."""
        # 默认无配置项；具体驱动按需覆写
        _ = config

    async def close(self) -> None:
        await self.transport.disconnect()

    async def scpi_query(self, command: str) -> str:
        return await self.transport.query(command)

    async def scpi_write(self, command: str) -> None:
        await self.transport.write(command)

    @property
    def idn(self) -> str | None:
        return self._idn
