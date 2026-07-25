"""
protocol.py — turns packets into objects and back.

The only place that knows the byte layout, and it does not touch the database
or the web framework so it can be tested on its own. Every number is
little-endian. The packets are:

  Discovery probe (server->broadcast, UDP 9800):  [MAGIC_PROBE (2B LE)]
  Discovery reply (ESP->server,   UDP 9800):      [MAGIC_REPLY (2B LE)] [ESP_ID (2B LE)] [device_type (1B)]
  Keep-alive      (ESP->server,   UDP 9800):      [MAGIC_KEEPALIVE (2B LE)] [ESP_ID (2B LE)] [uptime_s (4B LE)]
  Climate report  (ESP->server,   UDP 9800):      [MAGIC_CLIMATE (2B LE)] [ESP_ID (2B LE)] [device_type (1B)]
                                                  [status (1B)] [temp_c_x10 (2B LE, signed)] [humidity_pct_x10 (2B LE)]
  IR_SEND         (server->ESP,   TCP 9500):      [0x01] [freq (4B LE)] [count N (2B LE)] [N x duration (2B LE)]
  IR_SEND reply   (ESP->server,   TCP 9500):      [0x81] [status (1B)]
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from enum import IntEnum

from app import config


# Result of a send. Must match IrSendResult in the firmware config.h.
class IrSendResult(IntEnum):
    IR_OK            = 0x00   # transmission completed
    IR_ERR_MALFORMED = 0x01   # truncated packet / length mismatch
    IR_ERR_TOO_LONG  = 0x02   # N > 512
    IR_ERR_EMPTY     = 0x03   # N == 0
    IR_ERR_BAD_FREQ  = 0x04   # frequency outside 20-60 kHz
    IR_ERR_BUSY      = 0x05   # a transmission is already in progress
    IR_ERR_TX_FAILED = 0x06   # RMT/hardware failure
    UNKNOWN_OPCODE   = 0xFF   # server sent an opcode the ESP does not implement

    @classmethod
    def name_for(cls, value: int) -> str:
        try:
            return cls(value).name
        except ValueError:
            return f"UNKNOWN_STATUS_0x{value:02X}"


# Sensor status. Must match ClimateStatus in the firmware config.h.
class ClimateStatus(IntEnum):
    CLIMATE_OK           = 0x00   # readings are valid
    CLIMATE_NO_DATA      = 0x01   # no successful read yet (sensor warming up)
    CLIMATE_ERR_TIMEOUT  = 0x02   # sensor did not respond
    CLIMATE_ERR_CHECKSUM = 0x03   # 40 bits received but the checksum failed
    CLIMATE_ERR_NO_INIT  = 0x04   # driver never initialised

    @classmethod
    def name_for(cls, value: int) -> str:
        try:
            return cls(value).name
        except ValueError:
            return f"UNKNOWN_STATUS_0x{value:02X}"


# ── discovery ─────────────────────────────────────────────────────────────────

def encode_probe() -> bytes:
    """The packet broadcast to find devices."""
    return struct.pack("<H", config.MAGIC_PROBE)


@dataclass(frozen=True)
class DiscoveryReply:
    esp_id: int
    # Older firmware sends no type byte. Those devices are still accepted,
    # just with an unknown type.
    device_type: int = config.DEVICE_TYPE_UNKNOWN


@dataclass(frozen=True)
class KeepAlive:
    esp_id: int
    uptime_s: int


@dataclass(frozen=True)
class ClimateReport:
    """One reading from a device that has a sensor.

    The readings are already converted to real units, and only mean anything
    when the status is CLIMATE_OK. Failed reads are sent on purpose, so a broken
    sensor can be told apart from a device that stopped answering."""
    esp_id: int
    device_type: int
    status: int
    temperature_c: float
    humidity_pct: float

    @property
    def ok(self) -> bool:
        return self.status == ClimateStatus.CLIMATE_OK


def parse_udp(data: bytes):
    """Read one incoming packet. Returns whichever kind it is, or None if it is
    unrecognised or too short."""
    if len(data) < 2:
        return None
    (magic,) = struct.unpack_from("<H", data, 0)

    if magic == config.MAGIC_REPLY:
        if len(data) < 4:
            return None
        (esp_id,) = struct.unpack_from("<H", data, 2)
        device_type = data[4] if len(data) >= 5 else config.DEVICE_TYPE_UNKNOWN
        return DiscoveryReply(esp_id=esp_id, device_type=device_type)

    if magic == config.MAGIC_KEEPALIVE:
        if len(data) < 8:
            return None
        esp_id, uptime_s = struct.unpack_from("<HI", data, 2)
        return KeepAlive(esp_id=esp_id, uptime_s=uptime_s)

    if magic == config.MAGIC_CLIMATE:
        if len(data) < 10:
            return None
        esp_id, device_type, status, temp_x10, hum_x10 = struct.unpack_from("<HBBhH", data, 2)
        return ClimateReport(
            esp_id=esp_id,
            device_type=device_type,
            status=status,
            temperature_c=temp_x10 / 10.0,
            humidity_pct=hum_x10 / 10.0,
        )

    # Our own search packet coming back, or something else entirely.
    return None


# ── IR_SEND (TCP) ─────────────────────────────────────────────────────────────

class ProtocolError(ValueError):
    """A packet could not be built or read."""


def encode_ir_send(frequency_hz: int, durations: list[int]) -> bytes:
    """Build the packet that tells a device to transmit.

    Durations are in microseconds, on and off alternating, starting with on.
    """
    n = len(durations)
    if n == 0:
        raise ProtocolError("no durations to send")
    if n > config.IR_MAX_DURATIONS:
        raise ProtocolError(f"duration count {n} exceeds max {config.IR_MAX_DURATIONS}")
    if not (0 <= frequency_hz <= 0xFFFFFFFF):
        raise ProtocolError("frequency out of uint32 range")
    for d in durations:
        if not (0 <= int(d) <= 0xFFFF):
            raise ProtocolError(f"duration {d} out of uint16 range (0..65535 us)")

    out = bytearray()
    out.append(config.OPCODE_IR_SEND)
    out += struct.pack("<I", int(frequency_hz))
    out += struct.pack("<H", n)
    out += struct.pack(f"<{n}H", *(int(d) for d in durations))
    return bytes(out)


def parse_ir_reply(data: bytes) -> int:
    """Read the two-byte reply and return the status. Use
    IrSendResult.name_for() to turn it into text."""
    if len(data) < 2:
        raise ProtocolError(f"short reply ({len(data)} bytes, expected 2)")
    opcode, status = data[0], data[1]
    expected = config.OPCODE_IR_SEND | config.REPLY_FLAG
    if opcode != expected:
        raise ProtocolError(f"unexpected reply opcode 0x{opcode:02X} (expected 0x{expected:02X})")
    return status
