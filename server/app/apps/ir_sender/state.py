"""
state.py — shapes device data for the browser and pushes live updates.

device_view() is the one place a database row becomes the JSON the page reads.
Both ordinary requests and live updates use it, so the two cannot disagree.
"""
from __future__ import annotations

import logging
import time
from typing import Any

from fastapi import WebSocket

from app import config, models

from .protocol import ClimateStatus

log = logging.getLogger("ir_sender.state")


def _format_age(seconds: float) -> str:
    """Turn an age in seconds into something like "5m ago"."""
    seconds = int(seconds)
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    return f"{seconds // 86400}d ago"


def climate_view(row, now: float | None = None) -> dict[str, Any] | None:
    """The sensor part of a device card, or None if it has no sensor.

    `display` is the ready-made text for the card. `stale` and `status_name`
    let the page explain an old reading without knowing anything about the
    protocol."""
    if not models.device_has_climate(row):
        return None

    now = now if now is not None else time.time()
    updated = row["climate_updated_at"]
    status = row["climate_status"]
    temp = row["temperature_c"]
    hum = row["humidity_pct"]
    has_reading = updated is not None and temp is not None and hum is not None

    return {
        "temperature_c": temp,
        "humidity_pct": hum,
        "has_reading": has_reading,
        "display": (f"{temp:.1f} °C · {hum:.0f} %RH" if has_reading else "no reading yet"),
        "updated_at": updated,
        "age_display": _format_age(now - updated) if has_reading else None,
        "stale": models.climate_is_stale(row, now),
        "status": status,
        "status_name": ClimateStatus.name_for(status) if status is not None else None,
        "ok": status == ClimateStatus.CLIMATE_OK,
    }


def device_view(row) -> dict[str, Any]:
    now = time.time()
    device_type = row["device_type"]
    type_info = config.device_type_info(device_type)
    return {
        "esp_id": row["esp_id"],
        "esp_id_hex": f"0x{row['esp_id']:04X}",
        "name": row["name"],
        "ip": row["ip"],
        "online": models.device_is_online(row, now),
        "last_seen": row["last_seen"],
        "runtime_display": models.format_runtime(row["cumulative_runtime_s"]),
        "cumulative_runtime_s": row["cumulative_runtime_s"],
        "device_type": device_type,
        "device_type_hex": f"0x{device_type:02X}",
        "device_type_name": type_info["name"],
        "device_type_icon": type_info["icon"],
        "climate": climate_view(row, now),
    }


def all_devices_view() -> list[dict[str, Any]]:
    return [device_view(d) for d in models.list_devices()]


class ConnectionManager:
    """Tracks connected /ws sockets for the Home Sensors app and fans out JSON."""

    def __init__(self) -> None:
        self._sockets: set[WebSocket] = set()

    async def connect(self, websocket: WebSocket) -> None:
        self._sockets.add(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        self._sockets.discard(websocket)

    async def broadcast_json(self, payload: dict) -> None:
        dead: list[WebSocket] = []
        for ws in list(self._sockets):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._sockets.discard(ws)

    async def notify_devices(self) -> None:
        """Send the current device list to every open page."""
        await self.broadcast_json({"type": "devices", "devices": all_devices_view()})
