"""
test_structure_codec.py — verifies the stateful field-edit engine against the
York-style `structure` example from instructions.md (temperature field,
bitreverse4 + value_offset 16, OR-rule checksum). general_ac.json is
commands-only for v1, so this engine is exercised here with a synthetic
definition to prove the stepper path works the day a structure is derived.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.apps.ir_sender import structure_codec as sc  # noqa: E402

STRUCTURE = {
    "timing": {"header_mark": 9000, "header_space": 4500, "bit_mark": 600,
               "space_0": 550, "space_1": 1650, "frame_gap": 7500},
    "frames": [{"name": "F1", "bits": 48}],
    "bit_order": "lsb_first",
    "fields": [
        {"name": "temperature", "frame": "F1", "byte": 3, "mask": "0x0F",
         "encoding": "bitreverse4", "value_offset": 16, "range": [16, 30]},
    ],
    "checksums": [
        {"frame": "F1", "byte": 5, "rule": "or",
         "sources": [{"frame": "F1", "byte": 1}, {"frame": "F1", "byte": 4}]},
    ],
}


def _encode_base(temp: int) -> list[int]:
    """Build a valid raw[] with the given temperature via the codec itself."""
    frames = {"F1": bytearray([0xC1, 0x60, 0x00, 0x00, 0x10, 0x00])}
    field = sc.find_field(STRUCTURE, "temperature")
    sc.set_field_value(frames, field, temp)
    sc.apply_checksums(frames, STRUCTURE)
    return sc.encode_frames(frames, STRUCTURE)


def test_roundtrip_decode_encode():
    raw = _encode_base(24)
    frames = sc.decode_frames(raw, STRUCTURE)
    assert bytes(frames["F1"]) == bytes(sc.decode_frames(_encode_base(24), STRUCTURE)["F1"])
    field = sc.find_field(STRUCTURE, "temperature")
    assert sc.get_field_value(frames, field) == 24


def test_field_edit_changes_only_target_and_checksum():
    raw = _encode_base(24)
    new_raw = sc.apply_field_edit(STRUCTURE, raw, "temperature", 25)
    old = sc.decode_frames(raw, STRUCTURE)["F1"]
    new = sc.decode_frames(new_raw, STRUCTURE)["F1"]
    # temperature nibble (byte 3) changed, checksum byte recomputed, rest intact
    assert new[3] != old[3]
    assert new[0] == old[0] and new[1] == old[1] and new[2] == old[2] and new[4] == old[4]
    assert new[5] == (new[1] | new[4])
    got = sc.get_field_value(sc.decode_frames(new_raw, STRUCTURE),
                             sc.find_field(STRUCTURE, "temperature"))
    assert got == 25


def test_bitreverse4_encoding_matches_project_convention():
    # CLAUDE.md: temp = 16 + bitreverse4(byte3 & 0x0F); 24 -> nibble bitrev4(8) = 1
    raw = _encode_base(24)
    f1 = sc.decode_frames(raw, STRUCTURE)["F1"]
    assert f1[3] & 0x0F == 0x01


def test_range_enforced():
    raw = _encode_base(24)
    with pytest.raises(sc.StructureError):
        sc.apply_field_edit(STRUCTURE, raw, "temperature", 31)
    with pytest.raises(sc.StructureError):
        sc.apply_field_edit(STRUCTURE, raw, "temperature", 15)


def test_unknown_field_rejected():
    raw = _encode_base(24)
    with pytest.raises(sc.StructureError):
        sc.apply_field_edit(STRUCTURE, raw, "fan_speed", 1)


def test_current_field_values_never_raises():
    assert sc.current_field_values(STRUCTURE, None) == {"temperature": None}
    assert sc.current_field_values(STRUCTURE, [1, 2, 3]) == {"temperature": None}
    vals = sc.current_field_values(STRUCTURE, _encode_base(19))
    assert vals == {"temperature": 19}
