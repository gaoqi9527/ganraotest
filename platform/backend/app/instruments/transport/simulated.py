"""Simulated transport for development/testing without physical instruments."""

import asyncio
import random


class SimulatedTransport:
    """Fake transport that returns simulated SCPI responses."""

    def __init__(self, host: str = "sim", port: int = 5025, timeout: float = 5.0):
        self.host = host
        self.port = port
        self.timeout = timeout
        self._connected = False

    async def connect(self) -> None:
        await asyncio.sleep(0.01)
        self._connected = True

    async def disconnect(self) -> None:
        self._connected = False

    async def write(self, data: str) -> None:
        if not self._connected:
            raise ConnectionError("Not connected")

    async def read(self) -> str:
        await asyncio.sleep(0.02)
        return "0"

    async def query(self, command: str) -> str:
        if "*IDN?" in command:
            return "Rohde&Schwarz,CMW500,1200.0000k00/000000,4.80"
        if "BLER" in command or "BER" in command:
            return str(round(random.uniform(0.01, 0.15), 6))
        if "POWer" in command and "?" in command:
            return str(round(random.uniform(-95, -105), 2))
        await asyncio.sleep(0.03)
        return "1"

    @property
    def is_connected(self) -> bool:
        return self._connected
