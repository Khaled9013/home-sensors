"""
service.py — starts and stops the background work.

Holds the network socket, the repeating timers, and the hub that pushes live
updates out to open browser tabs.
"""
from __future__ import annotations

import asyncio
import logging

from app import config

from .discovery import broadcast_probe, open_discovery_endpoint
from .state import ConnectionManager

log = logging.getLogger("ir_sender.service")

# Shared WebSocket hub — imported by router.py.
hub = ConnectionManager()

_transport: asyncio.DatagramTransport | None = None
_protocol = None
_broadcast_task: asyncio.Task | None = None
_notify_task: asyncio.Task | None = None
_started = False

# How often the device list is sent again even when nothing new arrived, so a
# device going quiet turns its dot red without needing a page refresh.
_NOTIFY_INTERVAL_SECONDS = 30
# Short wait before the first search, so startup can finish first.
_STARTUP_BROADCAST_DELAY_SECONDS = 2


def _schedule_notify() -> None:
    """Kick off a live update from the packet handler, which is not async."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    loop.create_task(hub.notify_devices())


async def _broadcast_loop() -> None:
    await asyncio.sleep(_STARTUP_BROADCAST_DELAY_SECONDS)
    while True:
        try:
            if _transport is not None:
                await broadcast_probe(_transport)
        except Exception:
            log.exception("periodic discovery broadcast failed")
        await asyncio.sleep(config.DISCOVERY_INTERVAL_SECONDS)


async def _notify_loop() -> None:
    while True:
        await asyncio.sleep(_NOTIFY_INTERVAL_SECONDS)
        try:
            await hub.notify_devices()
        except Exception:
            log.exception("periodic device-list notify failed")


async def scan_now() -> None:
    """Search right away, for the Scan now button."""
    if _transport is not None:
        await broadcast_probe(_transport)


async def start(app) -> None:
    global _transport, _protocol, _broadcast_task, _notify_task, _started
    if _started:
        return
    loop = asyncio.get_running_loop()
    _transport, _protocol = await open_discovery_endpoint(loop, _schedule_notify)
    _broadcast_task = asyncio.create_task(_broadcast_loop())
    _notify_task = asyncio.create_task(_notify_loop())
    _started = True
    log.info("ir_sender discovery service started on UDP %d", config.DISCOVERY_PORT)


async def stop(app) -> None:
    global _transport, _protocol, _broadcast_task, _notify_task, _started
    if not _started:
        return
    for task in (_broadcast_task, _notify_task):
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
    if _transport is not None:
        _transport.close()
    _transport = None
    _protocol = None
    _broadcast_task = None
    _notify_task = None
    _started = False
    log.info("ir_sender discovery service stopped")
