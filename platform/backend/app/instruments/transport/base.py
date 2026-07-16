"""Abstract base class for instrument transport."""

from abc import ABC, abstractmethod


class BaseTransport(ABC):
    """Abstract transport for SCPI communication."""

    @abstractmethod
    async def connect(self) -> None:
        """Establish connection to the instrument."""

    @abstractmethod
    async def disconnect(self) -> None:
        """Close the connection."""

    @abstractmethod
    async def write(self, data: str) -> None:
        """Send a command without reading response."""

    @abstractmethod
    async def read(self) -> str:
        """Read response from instrument."""

    @abstractmethod
    async def query(self, command: str) -> str:
        """Write a command and return the response."""

    @property
    @abstractmethod
    def is_connected(self) -> bool:
        """Return whether the transport is currently connected."""
