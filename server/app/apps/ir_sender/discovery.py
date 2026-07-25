"""
discovery.py — listens for devices on the network.

Handles the socket itself: sends the search packet, and hands anything that
arrives to models.py. Deciding when to search is service.py's job.
"""
from __future__ import annotations

import asyncio
import logging
import socket

from app import config, models

from .protocol import ClimateReport, ClimateStatus, DiscoveryReply, KeepAlive, encode_probe, parse_udp

log = logging.getLogger("ir_sender.discovery")


class DiscoveryProtocol(asyncio.DatagramProtocol):
    """Handles everything devices send us: discovery replies, keep-alives and
    sensor readings.

    `notify_cb` is called whenever a device changed, so open pages can be
    updated. It has to work from ordinary (non-async) code.
    """

    def __init__(self, notify_cb) -> None:
        self._notify_cb = notify_cb
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr) -> None:
        try:
            msg = parse_udp(data)
        except Exception:
            log.exception("malformed UDP datagram from %s", addr)
            return
        if msg is None:
            return

        ip = addr[0]
        if isinstance(msg, DiscoveryReply):
            models.register_device(msg.esp_id, ip, device_type=msg.device_type)
            self._notify_cb()
        elif isinstance(msg, KeepAlive):
            # Unknown devices are ignored: only a discovery reply adds one.
            row = models.record_keepalive(msg.esp_id, msg.uptime_s, ip=ip)
            if row is not None:
                self._notify_cb()
        elif isinstance(msg, ClimateReport):
            # Same rule as keep-alives: unknown devices are ignored.
            row = models.record_climate(
                msg.esp_id,
                status=msg.status,
                temperature_c=msg.temperature_c,
                humidity_pct=msg.humidity_pct,
                device_type=msg.device_type,
                ip=ip,
            )
            if row is None:
                return
            if not msg.ok:
                log.warning(
                    "climate report from 0x%04X reports sensor status %s",
                    msg.esp_id, ClimateStatus.name_for(msg.status),
                )
            self._notify_cb()

    def error_received(self, exc: Exception) -> None:
        log.warning("UDP error on discovery socket: %s", exc)


async def open_discovery_endpoint(
    loop: asyncio.AbstractEventLoop, notify_cb
) -> tuple[asyncio.DatagramTransport, DiscoveryProtocol]:
    """Open the UDP socket used to find devices and hear back from them."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    # Normally binds every network interface. Tests point it at one address so
    # a fake device can use another on the same machine.
    sock.bind((config.DISCOVERY_BIND, config.DISCOVERY_PORT))
    sock.setblocking(False)

    transport, protocol = await loop.create_datagram_endpoint(
        lambda: DiscoveryProtocol(notify_cb), sock=sock
    )
    return transport, protocol  # type: ignore[return-value]


async def broadcast_probe(transport: asyncio.DatagramTransport) -> None:
    """Send the search packet to every broadcast address we know about."""
    packet = encode_probe()
    for target in config.BROADCAST_TARGETS:
        try:
            transport.sendto(packet, (target, config.DISCOVERY_PORT))
        except OSError:
            log.exception("failed to send discovery probe to %s", target)
