"""
test_protocol.py — byte-level unit tests for the frozen ESP<->server wire codec.
Every expected byte string here is written out literally so any accidental
change to the contract fails loudly.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import config  # noqa: E402
from app.apps.ir_sender import protocol as P  # noqa: E402


def test_probe_bytes():
    assert P.encode_probe() == bytes.fromhex("25b3")           # 0xB325 LE


def test_discovery_reply_parse():
    msg = P.parse_udp(bytes.fromhex("53c2") + (0x0102).to_bytes(2, "little") + b"\x53")
    assert isinstance(msg, P.DiscoveryReply)
    assert msg.esp_id == 0x0102
    assert msg.device_type == config.DEVICE_TYPE_IR_CLIMATE_NODE


def test_discovery_reply_without_type_byte_is_unknown():
    """Firmware < 0x0003 sends a 4-byte reply; it must still register."""
    msg = P.parse_udp(bytes.fromhex("53c2") + (0x0102).to_bytes(2, "little"))
    assert isinstance(msg, P.DiscoveryReply)
    assert msg.esp_id == 0x0102
    assert msg.device_type == config.DEVICE_TYPE_UNKNOWN


def test_keepalive_parse():
    pkt = bytes.fromhex("a503") + (7).to_bytes(2, "little") + (86461).to_bytes(4, "little")
    msg = P.parse_udp(pkt)
    assert isinstance(msg, P.KeepAlive) and msg.esp_id == 7 and msg.uptime_s == 86461


def test_climate_report_exact_layout():
    pkt = bytes.fromhex(
        "5ad3"      # 0xD35A LE — climate magic
        "0700"      # ESP_ID 7
        "53"        # device type 0x53 (IR Climate Node)
        "00"        # status CLIMATE_OK
        "eb00"      # temperature 235 -> 23.5 C
        "cd01"      # humidity 461 -> 46.1 %RH
    )
    msg = P.parse_udp(pkt)
    assert isinstance(msg, P.ClimateReport)
    assert msg.esp_id == 7
    assert msg.device_type == config.DEVICE_TYPE_IR_CLIMATE_NODE
    assert msg.status == P.ClimateStatus.CLIMATE_OK
    assert msg.temperature_c == 23.5
    assert msg.humidity_pct == 46.1
    assert msg.ok is True


def test_climate_report_negative_temperature():
    pkt = bytes.fromhex("5ad3") + (1).to_bytes(2, "little") + b"\x53\x00"
    pkt += (-55).to_bytes(2, "little", signed=True) + (900).to_bytes(2, "little")
    msg = P.parse_udp(pkt)
    assert isinstance(msg, P.ClimateReport)
    assert msg.temperature_c == -5.5 and msg.humidity_pct == 90.0


def test_climate_report_failed_read_still_parses():
    """A failed sensor read is reported deliberately — it must not be dropped,
    because it distinguishes a broken sensor from an offline node."""
    pkt = bytes.fromhex("5ad3") + (1).to_bytes(2, "little") + b"\x53\x03\x00\x00\x00\x00"
    msg = P.parse_udp(pkt)
    assert isinstance(msg, P.ClimateReport)
    assert msg.status == P.ClimateStatus.CLIMATE_ERR_CHECKSUM
    assert msg.ok is False
    assert P.ClimateStatus.name_for(0x02) == "CLIMATE_ERR_TIMEOUT"
    assert P.ClimateStatus.name_for(0x99) == "UNKNOWN_STATUS_0x99"


def test_udp_garbage_ignored():
    assert P.parse_udp(b"") is None
    assert P.parse_udp(b"\x25") is None                        # short
    assert P.parse_udp(bytes.fromhex("25b3")) is None          # our own probe echo
    assert P.parse_udp(bytes.fromhex("ffff0000")) is None      # unknown magic
    assert P.parse_udp(bytes.fromhex("53c201")) is None        # truncated reply
    assert P.parse_udp(bytes.fromhex("a50301000000")) is None  # truncated keepalive
    assert P.parse_udp(bytes.fromhex("5ad3010053000000")) is None   # truncated climate (8B)


def test_ir_send_exact_layout():
    pkt = P.encode_ir_send(38000, [9000, 4500, 600, 1650])
    assert pkt == bytes.fromhex(
        "01"          # opcode
        "70940000"    # 38000 LE uint32
        "0400"        # N=4 LE uint16
        "2823"        # 9000
        "9411"        # 4500
        "5802"        # 600
        "7206"        # 1650
    )


def test_ir_send_limits():
    with pytest.raises(P.ProtocolError):
        P.encode_ir_send(38000, [])                            # empty
    with pytest.raises(P.ProtocolError):
        P.encode_ir_send(38000, [100] * 513)                   # > 512
    with pytest.raises(P.ProtocolError):
        P.encode_ir_send(38000, [70000])                       # uint16 overflow
    assert len(P.encode_ir_send(38000, [100] * 512)) == 7 + 1024   # max OK


def test_ir_reply_parse():
    assert P.parse_ir_reply(bytes([0x81, 0x00])) == 0
    assert P.IrSendResult.name_for(0x00) == "IR_OK"
    assert P.IrSendResult.name_for(0x05) == "IR_ERR_BUSY"
    assert P.IrSendResult.name_for(0xFF) == "UNKNOWN_OPCODE"
    assert P.IrSendResult.name_for(0x77) == "UNKNOWN_STATUS_0x77"
    with pytest.raises(P.ProtocolError):
        P.parse_ir_reply(bytes([0x81]))                        # short
    with pytest.raises(P.ProtocolError):
        P.parse_ir_reply(bytes([0x82, 0x00]))                  # wrong reply opcode
