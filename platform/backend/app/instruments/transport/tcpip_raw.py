"""Raw TCP socket transport for SCPI instruments."""

import asyncio
import logging
import time

logger = logging.getLogger(__name__)


class TCPIPRawTransport:
    """Transport over raw TCP socket.

    MT8821C Raw Socket 常见：命令以 \\r\\n 结尾，响应可能为 \\r、\\n 或整包一次返回。
    """

    def __init__(
        self,
        host: str,
        port: int = 5025,
        timeout: float = 5.0,
        write_terminator: str = "\n",
        read_timeout_s: float | None = None,
    ):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.read_timeout_s = read_timeout_s if read_timeout_s is not None else timeout
        self.write_terminator = write_terminator
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None

    async def connect(self) -> None:
        self._reader, self._writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, self.port), timeout=self.timeout
        )
        await self._drain_input()

    async def disconnect(self) -> None:
        if self._writer:
            self._writer.close()
            await self._writer.wait_closed()
        self._reader = None
        self._writer = None

    async def _drain_input(self) -> None:
        """清空连接时可能残留的旧数据。"""
        if not self._reader:
            return
        try:
            while True:
                chunk = await asyncio.wait_for(self._reader.read(4096), timeout=0.15)
                if not chunk:
                    break
                logger.debug("drain %d bytes from %s:%s", len(chunk), self.host, self.port)
        except TimeoutError:
            pass

    async def write(self, data: str) -> None:
        if not self._writer:
            raise ConnectionError("Not connected")
        payload = f"{data}{self.write_terminator}".encode()
        self._writer.write(payload)
        await self._writer.drain()
        logger.debug("write %r -> %s:%s", payload, self.host, self.port)

    async def read(self) -> str:
        """读取仪表响应（整包读取，兼容无换行结束符）。"""
        if not self._reader:
            raise ConnectionError("Not connected")
        # 部分仪表在命令处理后需短暂时间才回包
        await asyncio.sleep(0.05)
        try:
            data = await asyncio.wait_for(
                self._reader.read(4096),
                timeout=self.read_timeout_s,
            )
        except TimeoutError as exc:
            raise TimeoutError(
                f"读取仪表响应超时（{self.read_timeout_s}s），目标 {self.host}:{self.port}"
            ) from exc
        if not data:
            raise TimeoutError(
                f"仪表无响应数据（连接已建立但 recv 为空），目标 {self.host}:{self.port}"
            )
        text = data.decode(errors="replace").strip()
        logger.debug("read %r <- %s:%s", text, self.host, self.port)
        return text

    async def query(self, command: str) -> str:
        await self.write(command)
        return await self.read()

    @property
    def is_connected(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()
