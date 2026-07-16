"""Instrument driver registry with auto-registration decorator."""

from app.instruments.base import BaseInstrument
from app.instruments.transport.base import BaseTransport
from app.instruments.transport.tcpip_raw import TCPIPRawTransport
from app.instruments.transport.simulated import SimulatedTransport

_registry: dict[str, type[BaseInstrument]] = {}


def register(instrument_type: str):
    """Decorator to register an instrument driver class."""
    def wrapper(cls: type[BaseInstrument]):
        _registry[instrument_type] = cls
        return cls
    return wrapper


def create_instrument(instrument_type: str, name: str, transport_config: dict) -> BaseInstrument:
    """Factory: create an instrument from config."""
    transport_type = transport_config.get("type", "simulated")
    if transport_type == "tcpip_raw":
        transport = TCPIPRawTransport(
            host=transport_config["host"],
            port=transport_config.get("port", 5025),
            timeout=transport_config.get("timeout", 5.0),
            write_terminator=transport_config.get("write_terminator", "\n"),
            read_timeout_s=transport_config.get("read_timeout_s"),
        )
    else:
        transport = SimulatedTransport()

    driver_cls = _registry.get(instrument_type)
    if driver_cls is None:
        raise ValueError(f"Unknown instrument type: {instrument_type}")

    return driver_cls(name=name, transport=transport)


def list_registered() -> list[str]:
    return list(_registry.keys())
