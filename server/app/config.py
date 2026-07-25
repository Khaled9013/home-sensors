"""
config.py — settings, and the constants shared with the firmware.

The network values below must match sketch_jun18a/config.h exactly. Changing a
port, magic number or device type here means changing it on the board too.
"""
from __future__ import annotations

import os
from pathlib import Path

# ── paths ─────────────────────────────────────────────────────────────────────
BASE_DIR      = Path(__file__).resolve().parent          # .../server/app
SERVER_DIR    = BASE_DIR.parent                           # .../server
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR    = BASE_DIR / "static"
APPS_DIR      = BASE_DIR / "apps"

# DB path is overridable so tests can point at a scratch file.
DB_PATH = Path(os.environ.get("AC_REMOTE_DB", SERVER_DIR / "ac_remote.db"))

# ── auth / session policy ─────────────────────────────────────────────────────
SESSION_COOKIE   = "ac_session"
REMEMBER_COOKIE  = "ac_remember"
TOKEN_BYTES      = 32                       # 32 bytes = 256-bit opaque tokens
SESSION_IDLE_SECONDS   = 15 * 60            # sliding 15-minute inactivity expiry
REMEMBER_TTL_SECONDS   = 30 * 24 * 60 * 60  # 30-day remember-me token
# Cookies are httpOnly + SameSite=Lax; Secure is opt-in (set when behind TLS).
COOKIE_SECURE = os.environ.get("AC_REMOTE_COOKIE_SECURE", "0") == "1"

FIRST_RUN_USERNAME = "admin"
FIRST_RUN_PASSWORD = "admin123"

# ── ESP <-> server network contract (FROZEN — little-endian everywhere) ────────
DISCOVERY_PORT = 9800          # UDP: server probe + ESP replies + keep-alives
COMMAND_PORT   = 9500          # TCP: ESP listens for IR_SEND

# Address the server's UDP discovery socket binds to. "" = all interfaces (prod
# default). Tests override to a specific loopback (e.g. 127.0.0.1) so a same-host
# ESP simulator can bind 127.0.0.2:9800 without a port collision.
DISCOVERY_BIND = os.environ.get("AC_REMOTE_DISCOVERY_BIND", "")

MAGIC_PROBE     = 0xB325       # server discovery probe   (wire: 25 B3)
MAGIC_REPLY     = 0xC253       # ESP discovery reply      (wire: 53 C2)
MAGIC_KEEPALIVE = 0x03A5       # keep-alive, 12-bit in 2B (wire: A5 03)
MAGIC_CLIMATE   = 0xD35A       # climate report           (wire: 5A D3)

OPCODE_IR_SEND   = 0x01
REPLY_FLAG       = 0x80        # reply opcode = request opcode | 0x80
IR_MAX_DURATIONS = 512         # IR_SEND max duration count N

# ── device types (FROZEN — must match the firmware's DeviceType enum) ──────────
# Every ESP announces what it IS in its discovery reply and in each climate
# report, so the UI can label a node and decide which panels to show without a
# per-device configuration step. Adding a type = add it here AND in the
# firmware's config.h.
DEVICE_TYPE_UNKNOWN         = 0x00
DEVICE_TYPE_IR_CLIMATE_NODE = 0x53

DEVICE_TYPES: dict[int, dict[str, str]] = {
    DEVICE_TYPE_UNKNOWN: {
        "name": "Unknown device",
        "description": "Did not announce a device type (pre-0x0003 firmware).",
        "icon": "❓",           # ❓
    },
    DEVICE_TYPE_IR_CLIMATE_NODE: {
        "name": "IR Climate Node",
        "description": "AC remote (IR transmitter) plus temperature and humidity sensor.",
        "icon": "\U0001F321",       # 🌡
    },
}

# Device types that report temperature/humidity — used to decide whether a
# missing climate reading is worth flagging in the UI.
CLIMATE_CAPABLE_TYPES = frozenset({DEVICE_TYPE_IR_CLIMATE_NODE})


def device_type_info(value: int | None) -> dict[str, str]:
    """Registry entry for a device-type byte; a synthetic entry for unknown codes
    so the UI always has a name to show."""
    if value is None:
        value = DEVICE_TYPE_UNKNOWN
    known = DEVICE_TYPES.get(value)
    if known is not None:
        return known
    return {
        "name": f"Unrecognised type 0x{value:02X}",
        "description": "This server does not know this device type.",
        "icon": "❓",
    }


def device_type_name(value: int | None) -> str:
    return device_type_info(value)["name"]

# ── Home Sensors app behaviour ────────────────────────────────────────────────
DISCOVERY_INTERVAL_SECONDS = 30 * 60        # auto broadcast every 30 minutes
DEVICE_OFFLINE_SECONDS     = 20 * 60        # red dot after 20 min of silence
DEFAULT_IR_FREQUENCY       = 38000
TCP_SEND_TIMEOUT_SECONDS   = 5.0
# A climate reading older than this is shown as stale rather than current. The
# ESP reports every 60 s, so this tolerates several lost datagrams.
CLIMATE_STALE_SECONDS      = 10 * 60

# Broadcast target(s) for the discovery probe. 255.255.255.255 is the classic
# limited broadcast, but on a multi-homed host (virtual adapters, VPNs) the OS
# sends it out ONE adapter of its choosing — often not the real LAN. So by
# default we also add the /24 directed broadcast of the primary-route interface
# (e.g. 192.168.1.255), which is routed out the correct adapter.
# Override with a comma-separated list in AC_REMOTE_BROADCAST_TARGETS (extra
# targets like 127.0.0.1 let a local simulator be found on Windows, where
# limited broadcast does not loop back to localhost listeners).
_default_targets = "255.255.255.255"
BROADCAST_TARGETS = [
    t.strip()
    for t in os.environ.get("AC_REMOTE_BROADCAST_TARGETS", _default_targets).split(",")
    if t.strip()
]


def _directed_broadcast_guess() -> str | None:
    """Best-effort /24 directed broadcast address of the primary LAN interface."""
    import socket

    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))  # no packet sent; just selects a route
            local_ip = s.getsockname()[0]
        finally:
            s.close()
        return ".".join(local_ip.split(".")[:3] + ["255"])
    except OSError:
        return None


# Only auto-augment the built-in default; an explicit env override is exact.
if "AC_REMOTE_BROADCAST_TARGETS" not in os.environ:
    _directed = _directed_broadcast_guess()
    if _directed and _directed not in BROADCAST_TARGETS:
        BROADCAST_TARGETS.append(_directed)
