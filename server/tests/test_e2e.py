"""
test_e2e.py — full end-to-end demonstration with real sockets everywhere:

  real uvicorn server (HTTP + lifespan -> UDP discovery service on 127.0.0.1:9800)
  + FakeESP simulator (UDP 127.0.0.2:9800, TCP 127.0.0.2:9500)

Flow proven here:
  1. sign in (admin/admin123) -> forced credential change -> app page reachable
  2. "Scan now" -> probe 0xB325 -> simulator replies 0xC253+ID+type -> device
     registered with the OBSERVED source IP (127.0.0.2), typed as an IR Climate
     Node, status dot green
  3. keep-alive accumulation incl. reboot (100s then reboot->5s == 105s total)
  3b. climate reports (0xD35A) -> temperature/humidity rendered; a failed sensor
     read keeps the last good value and surfaces the status; unknown IDs ignored
  4. upload the general AC definition -> 30 command buttons
  5. send "power_on" -> exact IR_SEND byte layout asserted on the simulator side,
     IR_OK surfaced; then simulator forced to IR_ERR_BUSY -> surfaced too
  6. WebSocket pushes the device list to an authenticated client
  7. commands-only definition -> field edit endpoint returns the expected 400

Windows loopback note: 255.255.255.255 broadcast doesn't reliably loop back, so
the server is pointed at the simulator with AC_REMOTE_BROADCAST_TARGETS=127.0.0.2
and binds its own discovery socket to 127.0.0.1 (two specific addresses on the
same UDP port coexist without a collision).

Run:  uv run pytest tests/test_e2e.py -s
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = SERVER_DIR.parent
sys.path.insert(0, str(SERVER_DIR))

# ── environment must be pinned BEFORE app.config is imported ──────────────────
_TMP = Path(tempfile.mkdtemp(prefix="ac_e2e_"))
os.environ["AC_REMOTE_DB"] = str(_TMP / "e2e.db")
os.environ["AC_REMOTE_DISCOVERY_BIND"] = "127.0.0.1"
os.environ["AC_REMOTE_BROADCAST_TARGETS"] = "127.0.0.2"

import httpx  # noqa: E402
import uvicorn  # noqa: E402
import websockets  # noqa: E402

from app import config  # noqa: E402
from app.apps.ir_sender import protocol  # noqa: E402
from tests.esp_simulator import FakeESP  # noqa: E402

HTTP_PORT = 8321
BASE = f"http://127.0.0.1:{HTTP_PORT}"
ESP_HOST = "127.0.0.2"
ESP_ID = 0x0001
GENERAL_AC = ROOT_DIR / "ac_signals" / "general_ac_d125.json"


async def _wait_for(predicate, timeout=8.0, interval=0.15, what="condition"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = await predicate()
        if result:
            return result
        await asyncio.sleep(interval)
    raise AssertionError(f"timed out waiting for {what}")


async def _e2e() -> list[str]:
    transcript: list[str] = []

    def log(line: str):
        transcript.append(line)
        print(line)

    # ── start the real server ──────────────────────────────────────────────────
    from app.main import app as fastapi_app

    server = uvicorn.Server(uvicorn.Config(
        fastapi_app, host="127.0.0.1", port=HTTP_PORT, log_level="warning",
    ))
    server_task = asyncio.create_task(server.serve())

    esp = FakeESP(esp_id=ESP_ID, host=ESP_HOST, keepalive_period=1.0, climate_period=1.0)

    try:
        async with httpx.AsyncClient(base_url=BASE, timeout=10.0) as client:
            await _wait_for(
                lambda: _http_up(client), timeout=15, what="server startup"
            )
            log(f"[server] up at {BASE} (discovery bound {config.DISCOVERY_BIND}:{config.DISCOVERY_PORT})")

            # 1 ── sign-in + forced credential change ─────────────────────────
            r = await client.post("/signin", data={
                "username": "admin", "password": "admin123", "remember": "true",
            })
            assert r.status_code == 303, r.status_code
            assert "ac_session" in client.cookies and "ac_remember" in client.cookies
            r = await client.get("/", follow_redirects=False)
            assert r.headers["location"] == "/force-credentials"
            log("[auth] admin/admin123 accepted; forced to /force-credentials")

            r = await client.post("/force-credentials", data={
                "username": "boss", "password": "s3cretpw", "confirm": "s3cretpw",
            })
            assert r.status_code == 303
            r = await client.get("/", follow_redirects=False)
            assert r.headers["location"] == "/apps/ir_sender", r.headers["location"]
            r = await client.get("/apps/ir_sender/")
            assert r.status_code == 200 and "Home Sensors" in r.text
            log("[auth] credentials changed to boss/s3cretpw; Home Sensors page renders")

            # 2 ── discovery ──────────────────────────────────────────────────
            await esp.start()
            log(f"[esp] simulator up: UDP {ESP_HOST}:{config.DISCOVERY_PORT}, TCP {ESP_HOST}:{config.COMMAND_PORT}")

            r = await client.post("/apps/ir_sender/api/scan")
            assert r.status_code == 200 and r.json()["ok"]

            async def _device_present():
                rr = await client.get("/apps/ir_sender/api/devices")
                devs = rr.json()
                return devs if devs else None

            devices = await _wait_for(_device_present, what="device discovery")
            dev = devices[0]
            assert dev["esp_id"] == ESP_ID
            assert dev["ip"] == ESP_HOST, f"expected observed source IP {ESP_HOST}, got {dev['ip']}"
            assert dev["online"] is True
            assert dev["device_type"] == config.DEVICE_TYPE_IR_CLIMATE_NODE
            assert dev["device_type_name"] == "IR Climate Node"
            log(f"[discovery] probe->reply: device {dev['esp_id_hex']} registered "
                f"from observed IP {dev['ip']} as '{dev['device_type_name']}' "
                f"({dev['device_type_hex']}), dot=GREEN")

            # 3 ── keep-alive runtime accumulation (incl. reboot) ─────────────
            esp.set_uptime(100)
            esp.send_keepalive()

            async def _runtime_at_least_100():
                rr = await client.get("/apps/ir_sender/api/devices")
                d = rr.json()[0]
                return d if d["cumulative_runtime_s"] >= 100 else None

            await _wait_for(_runtime_at_least_100, what="runtime >= 100")
            esp.reboot(5)                      # uptime drops -> reboot detected
            esp.send_keepalive()

            async def _runtime_105():
                rr = await client.get("/apps/ir_sender/api/devices")
                d = rr.json()[0]
                return d if d["cumulative_runtime_s"] == 105 else None

            d = await _wait_for(_runtime_105, what="cumulative runtime == 105 after reboot")
            assert d["runtime_display"] == "0d 0h 1m 45s", d["runtime_display"]
            log(f"[keepalive] 100s then reboot->5s accumulated to "
                f"{d['cumulative_runtime_s']}s ({d['runtime_display']})")

            # unknown-ID keep-alives are ignored (no device appears)
            rogue = protocol.encode_probe()  # placeholder to keep flake off
            import struct as _s
            rogue_pkt = _s.pack("<HHI", config.MAGIC_KEEPALIVE, 0xBEEF, 42)
            esp.udp_transport.sendto(rogue_pkt, ("127.0.0.1", config.DISCOVERY_PORT))
            await asyncio.sleep(0.5)
            r = await client.get("/apps/ir_sender/api/devices")
            assert len(r.json()) == 1, "keep-alive from unknown ID must NOT create a device"
            log("[keepalive] rogue keep-alive from unknown ID 0xBEEF ignored (still 1 device)")

            # 3b ── climate reports (DHT11 telemetry) ─────────────────────────
            esp.temperature_c, esp.humidity_pct = 24.6, 51.0
            esp.send_climate()

            async def _climate_present():
                rr = await client.get("/apps/ir_sender/api/devices")
                c = rr.json()[0]["climate"]
                return c if c and c["has_reading"] else None

            climate = await _wait_for(_climate_present, what="climate reading")
            assert climate["temperature_c"] == 24.6, climate
            assert climate["humidity_pct"] == 51.0, climate
            assert climate["ok"] is True and climate["stale"] is False
            assert "24.6 °C" in climate["display"] and "51 %RH" in climate["display"]
            log(f"[climate] DHT11 report stored and rendered as '{climate['display']}' "
                f"({climate['age_display']})")

            # A failed sensor read is still reported: the node stays online, the
            # last good reading stays on screen, and the failure is surfaced.
            esp.climate_status = 0x03            # CLIMATE_ERR_CHECKSUM
            esp.send_climate()

            async def _climate_failed():
                rr = await client.get("/apps/ir_sender/api/devices")
                c = rr.json()[0]["climate"]
                return c if c and not c["ok"] else None

            climate = await _wait_for(_climate_failed, what="failed climate status")
            assert climate["status_name"] == "CLIMATE_ERR_CHECKSUM", climate
            assert climate["temperature_c"] == 24.6, "last good reading must be retained"
            assert (await client.get("/apps/ir_sender/api/devices")).json()[0]["online"] is True
            esp.climate_status = 0x00
            log("[climate] sensor failure surfaced as CLIMATE_ERR_CHECKSUM; "
                "last good reading retained, node still online")

            # unknown-ID climate reports are ignored, exactly like keep-alives
            rogue_climate = _s.pack("<HHBBhH", config.MAGIC_CLIMATE, 0xBEEF, 0x53, 0, 200, 500)
            esp.udp_transport.sendto(rogue_climate, ("127.0.0.1", config.DISCOVERY_PORT))
            await asyncio.sleep(0.5)
            r = await client.get("/apps/ir_sender/api/devices")
            assert len(r.json()) == 1, "climate report from unknown ID must NOT create a device"
            log("[climate] rogue climate report from unknown ID 0xBEEF ignored")

            # the server-rendered first paint must show the same thing the
            # WebSocket-driven re-render does (the two build the card twice)
            r = await client.get("/apps/ir_sender/")
            assert "IR Climate Node" in r.text, "device type missing from rendered page"
            assert "24.6" in r.text, "climate reading missing from rendered page"
            log("[climate] server-rendered device card shows type + reading")

            # 4 ── definition upload ──────────────────────────────────────────
            def_text = GENERAL_AC.read_text()
            r = await client.post(
                f"/apps/ir_sender/api/devices/{ESP_ID}/definition",
                content=def_text, headers={"Content-Type": "application/json"},
            )
            assert r.status_code == 200
            cmds = r.json()["commands"]
            assert len(cmds) == 30 and "power_on" in cmds and "temp_24" in cmds
            log(f"[definition] {GENERAL_AC.name} uploaded: {len(cmds)} command buttons")

            # 5 ── send a command; assert exact wire bytes ────────────────────
            definition = json.loads(def_text)
            power_on = next(c for c in definition["commands"] if c["name"] == "power_on")
            expected_pkt = protocol.encode_ir_send(definition["frequency"], power_on["raw"])

            r = await client.post(
                f"/apps/ir_sender/api/devices/{ESP_ID}/send",
                json={"command": "power_on"},
            )
            body = r.json()
            assert body["ok"] is True and body["status_name"] == "IR_OK", body
            assert len(esp.received_ir) == 1
            got = esp.received_ir[0]
            assert got["raw"] == expected_pkt, "byte-level mismatch on the wire!"
            assert got["frequency"] == 38000
            assert got["count"] == len(power_on["raw"]) == 259
            assert got["durations"] == power_on["raw"]
            log(f"[ir_send] power_on delivered: opcode 0x01, freq 38000, N={got['count']}, "
                f"{len(expected_pkt)} bytes wire-exact "
                f"(head: {expected_pkt[:11].hex(' ')} ...), ACK IR_OK surfaced")

            # last-sent state recorded
            r = await client.get(f"/apps/ir_sender/api/devices/{ESP_ID}/definition")
            last = r.json()["last_sent"]
            assert last["frequency"] == 38000 and last["raw"] == power_on["raw"]
            log("[state] last-sent state stored (38000 Hz, 259 durations)")

            # busy error surfaces by name
            esp.ir_status = 0x05  # IR_ERR_BUSY
            r = await client.post(
                f"/apps/ir_sender/api/devices/{ESP_ID}/send",
                json={"command": "temp_24"},
            )
            body = r.json()
            assert body["ok"] is False and body["status_name"] == "IR_ERR_BUSY", body
            esp.ir_status = 0x00
            log("[ir_send] simulator forced busy -> IR_ERR_BUSY surfaced to the user")

            # 6 ── field edit on a commands-only file -> expected 400 ─────────
            r = await client.post(
                f"/apps/ir_sender/api/devices/{ESP_ID}/field",
                json={"field": "temperature", "value": 24},
            )
            assert r.status_code == 400
            assert "no editable fields" in r.json()["detail"]
            log("[field] commands-only definition -> 400 'no editable fields' (per spec)")

            # 7 ── WebSocket live update ──────────────────────────────────────
            cookie = f"{config.SESSION_COOKIE}={client.cookies[config.SESSION_COOKIE]}"
            ws_url = f"ws://127.0.0.1:{HTTP_PORT}/apps/ir_sender/ws"
            async with websockets.connect(
                ws_url, additional_headers={"Cookie": cookie}
            ) as ws:
                msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
                assert msg["type"] == "devices" and msg["devices"][0]["esp_id"] == ESP_ID
                log("[ws] authenticated WebSocket received live device list push")

            # unauthenticated WS is rejected
            try:
                async with websockets.connect(ws_url) as ws:
                    await asyncio.wait_for(ws.recv(), timeout=5)
                raise AssertionError("unauthenticated WS should have been closed")
            except (websockets.exceptions.ConnectionClosedError,
                    websockets.exceptions.InvalidStatus):
                log("[ws] unauthenticated WebSocket rejected")

            # 8 ── offline dot flips red after silence window ─────────────────
            # Silence the node FIRST: both keep-alives and climate reports
            # refresh last_seen, so either one still running would re-green the
            # dot between the UPDATE below and the assertion.
            for task in (esp._ka_task, esp._climate_task):
                if task:
                    task.cancel()
            with sqlite3.connect(os.environ["AC_REMOTE_DB"]) as conn:
                conn.execute(
                    "UPDATE devices SET last_seen = last_seen - ? WHERE esp_id = ?",
                    (config.DEVICE_OFFLINE_SECONDS + 60, ESP_ID),
                )
                conn.commit()
            r = await client.get("/apps/ir_sender/api/devices")
            assert r.json()[0]["online"] is False
            log(f"[liveness] last_seen aged past {config.DEVICE_OFFLINE_SECONDS}s -> dot RED")

    finally:
        await esp.stop()
        server.should_exit = True
        try:
            await asyncio.wait_for(server_task, timeout=10)
        except asyncio.TimeoutError:
            server_task.cancel()

    return transcript


async def _http_up(client) -> bool:
    try:
        r = await client.get("/signin")
        return r.status_code == 200
    except httpx.TransportError:
        return False


def test_end_to_end():
    transcript = asyncio.run(_e2e())
    assert any("IR_OK" in line for line in transcript)


if __name__ == "__main__":
    asyncio.run(_e2e())
