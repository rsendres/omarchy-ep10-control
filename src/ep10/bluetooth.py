"""BlueZ discovery and direct RFCOMM transport."""

from __future__ import annotations

import json
import socket
import subprocess
from dataclasses import dataclass

TARGET_NAME = "baseus bass ep10 pro"
RFCOMM_CHANNEL = 1


class BluetoothError(RuntimeError):
    def __init__(self, message: str, code: str = "bluez_unavailable"):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class DeviceInfo:
    address: str
    name: str | None
    connected: bool | None


def _property(properties: dict, name: str, default=None):
    value = properties.get(name, default)
    return value.get("data", default) if isinstance(value, dict) else value


def _bluez_devices() -> list[DeviceInfo]:
    """Return BlueZ Device1 records without changing adapter or pairing state."""
    command = [
        "busctl", "--system", "--no-pager", "--json=short", "call", "org.bluez", "/",
        "org.freedesktop.DBus.ObjectManager", "GetManagedObjects",
    ]
    try:
        result = subprocess.run(command, check=True, text=True, capture_output=True)
        objects = json.loads(result.stdout)["data"][0]
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError, KeyError, IndexError) as exc:
        raise BluetoothError(f"could not query BlueZ over D-Bus: {exc}", code="bluez_unavailable") from exc

    devices: list[DeviceInfo] = []
    for interfaces in objects.values():
        properties = interfaces.get("org.bluez.Device1")
        if not properties:
            continue
        address = _property(properties, "Address", "")
        name = _property(properties, "Name", "")
        alias = _property(properties, "Alias", "")
        devices.append(
            DeviceInfo(
                address if isinstance(address, str) else "",
                (name or alias) if isinstance(name or alias, str) else None,
                bool(_property(properties, "Connected", False)),
            )
        )
    return devices


def discover_device() -> DeviceInfo:
    """Find the paired EP10 through BlueZ's system D-Bus, without changing state."""
    matches = [item for item in _bluez_devices() if item.name and TARGET_NAME in item.name.lower()]
    if not matches:
        raise BluetoothError(
            "Baseus Bass EP10 Pro not found in BlueZ. Use --device MAC to override discovery.",
            code="device_not_found",
        )
    return next((item for item in matches if item.connected), matches[0])


def device_info(address: str) -> DeviceInfo | None:
    """Return BlueZ metadata for an explicit address, if it is known to BlueZ."""
    normalized = address.upper()
    return next((item for item in _bluez_devices() if item.address.upper() == normalized), None)


def open_rfcomm(address: str, timeout: float = 5.0) -> socket.socket:
    """Open an unbound, direct RFCOMM connection; no /dev/rfcommN is involved."""
    try:
        sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
        sock.settimeout(timeout)
        sock.connect((address, RFCOMM_CHANNEL))
        return sock
    except OSError as exc:
        raise BluetoothError(
            f"RFCOMM connection to {address} channel {RFCOMM_CHANNEL} failed: {exc}",
            code="connection_failed",
        ) from exc
