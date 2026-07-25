"""
structure_codec.py — edits a single setting inside a decoded IR signal.

Only used when a definition file describes the layout of its signal. Files that
just list whole commands never come through here. Anything that does not make
sense raises StructureError so the caller can answer with an error instead of
crashing.

It expects a signal shaped like this: the first frame starts with a long header
pair, each frame is a run of bit pairs followed by a stop mark, and frames are
separated by one long gap.
"""
from __future__ import annotations

from typing import Optional


class StructureError(ValueError):
    """Raised for any problem decoding/encoding against a `structure` block."""


# ── bit-level helpers ──────────────────────────────────────────────────────────

def _mask_of(field: dict) -> int:
    m = field.get("mask", 0xFF)
    return int(m, 16) if isinstance(m, str) else int(m)


def _mask_shift(mask: int) -> int:
    if mask == 0:
        return 0
    shift = 0
    while not (mask & 1):
        mask >>= 1
        shift += 1
    return shift


def _bitreverse4(v: int) -> int:
    v &= 0xF
    r = 0
    for i in range(4):
        r |= ((v >> i) & 1) << (3 - i)
    return r


def _encode_field_raw(field: dict, value: int) -> int:
    rng = field.get("range")
    if rng and not (rng[0] <= value <= rng[1]):
        raise StructureError(f"value {value} out of range {rng} for field '{field['name']}'")
    raw = value - field.get("value_offset", 0)
    encoding = field.get("encoding")
    if encoding == "bitreverse4":
        raw = _bitreverse4(raw)
    elif encoding in (None, "none", "raw"):
        pass
    else:
        raise StructureError(f"unsupported field encoding '{encoding}'")
    return raw


def _decode_field_raw(field: dict, raw: int) -> int:
    encoding = field.get("encoding")
    if encoding == "bitreverse4":
        raw = _bitreverse4(raw)
    elif encoding in (None, "none", "raw"):
        pass
    else:
        raise StructureError(f"unsupported field encoding '{encoding}'")
    return raw + field.get("value_offset", 0)


def _bit_threshold(timing: dict) -> float:
    try:
        return (timing["space_0"] + timing["space_1"]) / 2.0
    except KeyError as e:
        raise StructureError(f"structure.timing missing {e}") from e


def _bits_to_bytes(bits: list[int], bit_order: str) -> bytearray:
    nbytes = len(bits) // 8
    out = bytearray(nbytes)
    for bi in range(nbytes):
        chunk = bits[bi * 8:(bi + 1) * 8]
        val = 0
        for j, b in enumerate(chunk):
            shift = j if bit_order == "lsb_first" else (7 - j)
            val |= (b & 1) << shift
        out[bi] = val
    return out


def _bytes_to_bits(data: bytearray, nbits: int, bit_order: str) -> list[int]:
    bits = []
    for byte in data:
        for j in range(8):
            shift = j if bit_order == "lsb_first" else (7 - j)
            bits.append((byte >> shift) & 1)
    return bits[:nbits]


# ── frame-level decode / encode ────────────────────────────────────────────────

def decode_frames(raw: list[int], structure: dict) -> dict[str, bytearray]:
    """Split a raw[] duration array into per-frame byte arrays keyed by frame name."""
    timing = structure.get("timing") or {}
    frames_spec = structure.get("frames") or []
    if not frames_spec:
        raise StructureError("structure.frames is empty")
    bit_order = structure.get("bit_order", "lsb_first")
    thr = _bit_threshold(timing)

    idx = 0
    n = len(raw)
    out: dict[str, bytearray] = {}
    for fi, fspec in enumerate(frames_spec):
        name = fspec.get("name", f"F{fi + 1}")
        nbits = fspec["bits"]
        if nbits % 8 != 0:
            raise StructureError(f"frame '{name}' bit count {nbits} is not byte-aligned")
        if fi == 0:
            if idx + 2 > n:
                raise StructureError("raw[] too short for header")
            idx += 2  # header mark + header space
        bits = []
        for _ in range(nbits):
            if idx + 1 >= n:
                raise StructureError(f"raw[] truncated while decoding frame '{name}'")
            space = raw[idx + 1]
            bits.append(1 if space > thr else 0)
            idx += 2
        if idx >= n:
            raise StructureError(f"raw[] truncated before stop mark of frame '{name}'")
        idx += 1  # stop mark
        if fi < len(frames_spec) - 1:
            if idx >= n:
                raise StructureError(f"raw[] truncated before frame gap after '{name}'")
            idx += 1  # frame-gap space
        out[name] = _bits_to_bytes(bits, bit_order)
    return out


def encode_frames(frame_bytes: dict[str, bytearray], structure: dict) -> list[int]:
    """Inverse of decode_frames: turn per-frame byte arrays back into a raw[]
    duration array using structure.timing."""
    timing = structure.get("timing") or {}
    frames_spec = structure.get("frames") or []
    for key in ("header_mark", "header_space", "bit_mark", "space_0", "space_1"):
        if key not in timing:
            raise StructureError(f"structure.timing missing '{key}'")
    bit_order = structure.get("bit_order", "lsb_first")
    frame_gap = timing.get("frame_gap", 3000)

    out: list[int] = []
    for fi, fspec in enumerate(frames_spec):
        name = fspec.get("name", f"F{fi + 1}")
        nbits = fspec["bits"]
        data = frame_bytes.get(name)
        if data is None:
            raise StructureError(f"missing decoded bytes for frame '{name}'")
        bits = _bytes_to_bits(data, nbits, bit_order)
        if fi == 0:
            out.append(timing["header_mark"])
            out.append(timing["header_space"])
        for b in bits:
            out.append(timing["bit_mark"])
            out.append(timing["space_1"] if b else timing["space_0"])
        out.append(timing["bit_mark"])  # stop mark
        if fi < len(frames_spec) - 1:
            out.append(frame_gap)
    return out


# ── field-level get/set ─────────────────────────────────────────────────────────

def find_field(structure: dict, name: str) -> dict:
    for f in structure.get("fields") or []:
        if f["name"] == name:
            return f
    raise StructureError(f"unknown field '{name}'")


def get_field_value(frame_bytes: dict[str, bytearray], field: dict) -> int:
    frame = frame_bytes.get(field["frame"])
    if frame is None:
        raise StructureError(f"field '{field['name']}' references unknown frame '{field['frame']}'")
    byte_idx = field["byte"]
    if byte_idx >= len(frame):
        raise StructureError(f"field '{field['name']}' byte index {byte_idx} out of range")
    mask = _mask_of(field)
    shift = _mask_shift(mask)
    raw = (frame[byte_idx] & mask) >> shift
    return _decode_field_raw(field, raw)


def set_field_value(frame_bytes: dict[str, bytearray], field: dict, value: int) -> None:
    frame = frame_bytes.get(field["frame"])
    if frame is None:
        raise StructureError(f"field '{field['name']}' references unknown frame '{field['frame']}'")
    byte_idx = field["byte"]
    if byte_idx >= len(frame):
        raise StructureError(f"field '{field['name']}' byte index {byte_idx} out of range")
    mask = _mask_of(field)
    shift = _mask_shift(mask)
    raw = _encode_field_raw(field, value)
    frame[byte_idx] = (frame[byte_idx] & (~mask & 0xFF)) | ((raw << shift) & mask)


def apply_checksums(frame_bytes: dict[str, bytearray], structure: dict) -> None:
    for cs in structure.get("checksums") or []:
        frame = frame_bytes.get(cs["frame"])
        if frame is None:
            raise StructureError(f"checksum references unknown frame '{cs['frame']}'")
        byte_idx = cs["byte"]
        rule = cs.get("rule", "or")
        values = []
        for src in cs["sources"]:
            src_frame = frame_bytes.get(src["frame"])
            if src_frame is None:
                raise StructureError(f"checksum source references unknown frame '{src['frame']}'")
            values.append(src_frame[src["byte"]])
        if rule == "or":
            result = 0
            for v in values:
                result |= v
        elif rule == "xor":
            result = 0
            for v in values:
                result ^= v
        elif rule == "sum":
            result = sum(values) & 0xFF
        elif rule == "and":
            result = 0xFF
            for v in values:
                result &= v
        else:
            raise StructureError(f"unsupported checksum rule '{rule}'")
        frame[byte_idx] = result & 0xFF


# ── public entry points used by router.py ───────────────────────────────────────

def apply_field_edit(structure: dict, base_raw: list[int], field_name: str, value: int) -> list[int]:
    """Decode base_raw per `structure`, set `field_name` to `value`, recompute any
    checksums, and re-encode. Raises StructureError on any problem."""
    field = find_field(structure, field_name)
    frames = decode_frames(base_raw, structure)
    set_field_value(frames, field, value)
    apply_checksums(frames, structure)
    return encode_frames(frames, structure)


def current_field_values(structure: dict, raw: Optional[list[int]]) -> dict[str, Optional[int]]:
    """Best-effort decode of every field's current value from `raw` (typically the
    device's last-sent state). Returns None per field on any decode failure since
    this is advisory UI data only — it must never raise."""
    fields = structure.get("fields") or []
    if raw is None:
        return {f["name"]: None for f in fields}
    try:
        frames = decode_frames(raw, structure)
    except StructureError:
        return {f["name"]: None for f in fields}
    out: dict[str, Optional[int]] = {}
    for f in fields:
        try:
            out[f["name"]] = get_field_value(frames, f)
        except StructureError:
            out[f["name"]] = None
    return out
