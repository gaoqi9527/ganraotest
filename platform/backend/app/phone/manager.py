"""Phone device manager — discovery and device info."""

import asyncio


class PhoneManager:
    """Manages ADB-connected phones."""

    async def list_devices(self) -> list[dict]:
        """List ADB-connected devices."""
        proc = await asyncio.create_subprocess_exec(
            "adb", "devices", "-l",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await proc.communicate()
        lines = stdout.decode().strip().split("\n")[1:]  # Skip "List of devices attached"
        devices = []
        for line in lines:
            if not line.strip():
                continue
            parts = line.split()
            if len(parts) >= 2:
                serial = parts[0]
                model = None
                for p in parts[2:]:
                    if p.startswith("model:"):
                        model = p.split(":", 1)[1]
                        break
                devices.append({"serial": serial, "model": model, "status": parts[1]})
        return devices

    async def get_device_info(self, serial: str) -> dict:
        """Get detailed device info via ADB."""
        info = {"serial": serial}
        props = {
            "ro.product.model": "model",
            "ro.build.version.release": "android_version",
            "ro.product.manufacturer": "manufacturer",
        }
        for prop, key in props.items():
            proc = await asyncio.create_subprocess_exec(
                "adb", "-s", serial, "shell", "getprop", prop,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await proc.communicate()
            info[key] = stdout.decode().strip()
        return info
