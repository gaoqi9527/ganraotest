"""Phone device management endpoints."""

from fastapi import APIRouter
from app.phone.manager import PhoneManager

router = APIRouter()
phone_manager = PhoneManager()


@router.get("/")
async def list_devices():
    """List ADB-connected devices."""
    devices = await phone_manager.list_devices()
    return devices


@router.get("/{serial}")
async def get_device(serial: str):
    """Get device info by serial."""
    info = await phone_manager.get_device_info(serial)
    return info
