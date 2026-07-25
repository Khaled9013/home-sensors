"""
esp_simulator.py — a fake IR Climate Node for end-to-end testing.

Speaks the frozen ESP<->server wire protocol (little-endian) from the ESP side:
  * binds UDP <host>:9800 — answers a 0xB325 probe with 0xC253+ID+device_type
    (unicast to the probe's source addr), then sends keep-alives (0x3A5 + ID +
    uptime_s) every KEEPALIVE_PERIOD and climate reports (0xD35A + ID +
    device_type + status + temp + humidity) every CLIMATE_PERIOD to the learned
    server address.
  * binds TCP <host>:9500 — accepts IR_SEND (0x01), records the exact bytes, and
    replies [0x81][status]. Status defaults to IR_OK and is overridable.

Same-host note: the server's discovery listener also uses UDP 9800. To avoid a
port collision the simulator binds a *distinct loopback IP* (default 127.0.0.2)
while the server binds 127.0.0.1 — two specific addresses on the same port do not
conflict, and delivery is deterministic. The server is pointed at the simulator
via AC_REMOTE_BROADCAST_TARGETS=<host>.

Usable two ways:
  * `python tests/esp_simulator.py --host 127.0.0.1 --id 1`   (standalone)
  * `from tests.esp_simulator import FakeESP`  and drive it in-process (see test_e2e).
"""
from __future__ import annotations

import argparse
import asyncio
import struct
import sys
import time
from pathlib import Path

# Allow running as a plain script from anywhere (needs `app` on the path for config).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import config  # noqa: E402

KEEPALIVE_PERIOD = 180.0  # spec: ESP sends every 3 minutes (overridden in tests)
CLIMATE_PERIOD = 60.0     # spec: ESP reports climate every 60 s (overridden in tests)


class _DiscoveryProtocol(asyncio.DatagramProtocol):
    def __init__(self, esp: "FakeESP"):
        self.esp = esp

    def connection_made(self, transport):
        self.esp.udp_transport = transport

    def datagram_received(self, data: bytes, addr):
        if len(data) < 2:
            return
        (magic,) = struct.unpack_from("<H", data, 0)
        if magic == config.MAGIC_PROBE:
            self.esp.on_probe(addr)


class FakeESP:
    """A single simulated ESP device."""

    def __init__(self, esp_id: int = 1, host: str = "127.0.0.2",
                 keepalive_period: float = KEEPALIVE_PERIOD,
                 boot_time: float | None = None,
                 device_type: int = config.DEVICE_TYPE_IR_CLIMATE_NODE,
                 climate_period: float = CLIMATE_PERIOD):
        self.esp_id = esp_id
        self.host = host
        self.keepalive_period = keepalive_period
        self.climate_period = climate_period
        self.device_type = device_type
        self._boot = boot_time if boot_time is not None else time.monotonic()
        self._uptime_override: int | None = None

        self.udp_transport: asyncio.DatagramTransport | None = None
        self.tcp_server: asyncio.AbstractServer | None = None
        self.server_addr: tuple[str, int] | None = None

        # test-observable state
        self.received_ir: list[dict] = []     # each: {freq, durations, raw}
        self.keepalive_count = 0
        self.climate_count = 0
        self.reply_status = int(config.OPCODE_IR_SEND)  # placeholder, replaced below

        # readings the climate report carries (status 0x00 == CLIMATE_OK)
        self.temperature_c = 23.0
        self.humidity_pct = 46.0
        self.climate_status = 0x00

        # status the TCP side returns for IR_SEND (default IR_OK = 0x00)
        self.ir_status = 0x00
        self._ka_task: asyncio.Task | None = None
        self._climate_task: asyncio.Task | None = None
        self._started = False

    # ── uptime control (for runtime-accumulation tests) ───────────────────────
    def uptime_s(self) -> int:
        if self._uptime_override is not None:
            return self._uptime_override
        return int(time.monotonic() - self._boot)

    def set_uptime(self, seconds: int) -> None:
        """Pin the reported uptime (simulate a specific boot age)."""
        self._uptime_override = int(seconds)

    def reboot(self, uptime_s: int = 0) -> None:
        """Simulate a reboot: uptime counter resets to `uptime_s`."""
        self._uptime_override = int(uptime_s)

    # ── lifecycle ─────────────────────────────────────────────────────────────
    async def start(self):
        loop = asyncio.get_running_loop()
        # UDP discovery/keep-alive socket
        await loop.create_datagram_endpoint(
            lambda: _DiscoveryProtocol(self),
            local_addr=(self.host, config.DISCOVERY_PORT),
            allow_broadcast=True,
        )
        # TCP command server
        self.tcp_server = await asyncio.start_server(
            self._handle_tcp, self.host, config.COMMAND_PORT
        )
        self._started = True

    async def stop(self):
        if self._ka_task:
            self._ka_task.cancel()
        if self._climate_task:
            self._climate_task.cancel()
        if self.udp_transport:
            self.udp_transport.close()
        if self.tcp_server:
            self.tcp_server.close()
            await self.tcp_server.wait_closed()

    # ── discovery / keep-alive ────────────────────────────────────────────────
    def on_probe(self, server_addr):
        """Save the server address, reply with 0xC253+ID+device_type, send an
        immediate keep-alive and climate report, and (re)start the periodic
        tasks."""
        self.server_addr = server_addr
        reply = struct.pack("<HHB", config.MAGIC_REPLY, self.esp_id, self.device_type)
        self.udp_transport.sendto(reply, server_addr)
        self.send_keepalive()
        self.send_climate()
        if self._ka_task is None or self._ka_task.done():
            self._ka_task = asyncio.ensure_future(self._keepalive_loop())
        if self._climate_task is None or self._climate_task.done():
            self._climate_task = asyncio.ensure_future(self._climate_loop())

    def send_keepalive(self):
        if not self.server_addr or not self.udp_transport:
            return
        pkt = struct.pack("<HHI", config.MAGIC_KEEPALIVE, self.esp_id, self.uptime_s())
        self.udp_transport.sendto(pkt, self.server_addr)
        self.keepalive_count += 1

    def send_climate(self):
        """Emit one climate report with the currently configured readings.
        Readings are scaled x10 on the wire; temperature is signed."""
        if not self.server_addr or not self.udp_transport:
            return
        pkt = struct.pack(
            "<HHBBhH",
            config.MAGIC_CLIMATE,
            self.esp_id,
            self.device_type,
            self.climate_status,
            round(self.temperature_c * 10),
            round(self.humidity_pct * 10),
        )
        self.udp_transport.sendto(pkt, self.server_addr)
        self.climate_count += 1

    async def _keepalive_loop(self):
        try:
            while True:
                await asyncio.sleep(self.keepalive_period)
                self.send_keepalive()
        except asyncio.CancelledError:
            pass

    async def _climate_loop(self):
        try:
            while True:
                await asyncio.sleep(self.climate_period)
                self.send_climate()
        except asyncio.CancelledError:
            pass

    # ── IR_SEND (TCP) ─────────────────────────────────────────────────────────
    async def _handle_tcp(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            opcode = await reader.readexactly(1)
        except asyncio.IncompleteReadError:
            writer.close()
            return
        op = opcode[0]

        if op != config.OPCODE_IR_SEND:
            # Unknown opcode -> [opcode | 0x80][0xFF]
            writer.write(bytes([op | config.REPLY_FLAG, 0xFF]))
            await writer.drain()
            writer.close()
            return

        status = self.ir_status
        try:
            header = await reader.readexactly(6)            # freq(4) + count(2)
            frequency, count = struct.unpack("<IH", header)
            if count > config.IR_MAX_DURATIONS:
                status = 0x02                               # IR_ERR_TOO_LONG
                payload = b""
            elif count == 0:
                status = 0x03                               # IR_ERR_EMPTY
                payload = b""
            else:
                payload = await reader.readexactly(2 * count)
                durations = list(struct.unpack(f"<{count}H", payload))
                if not (20000 <= frequency <= 60000):
                    status = 0x04                           # IR_ERR_BAD_FREQ
                self.received_ir.append({
                    "frequency": frequency,
                    "count": count,
                    "durations": durations,
                    "raw": opcode + header + payload,
                })
        except asyncio.IncompleteReadError:
            status = 0x01                                   # IR_ERR_MALFORMED

        reply = bytes([config.OPCODE_IR_SEND | config.REPLY_FLAG, status])
        writer.write(reply)
        await writer.drain()
        writer.close()


# ── standalone runner ──────────────────────────────────────────────────────────
async def _main_async(args):
    esp = FakeESP(esp_id=args.id, host=args.host, keepalive_period=args.period,
                  climate_period=args.climate_period)
    await esp.start()
    print(f"[FakeESP {args.id:#06x}] type 0x{esp.device_type:02X} "
          f"({config.device_type_name(esp.device_type)})  "
          f"UDP {args.host}:{config.DISCOVERY_PORT}  "
          f"TCP {args.host}:{config.COMMAND_PORT}  (Ctrl+C to stop)")
    try:
        while True:
            await asyncio.sleep(3600)
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        await esp.stop()


def main():
    p = argparse.ArgumentParser(description="Fake IR Climate Node simulator")
    p.add_argument("--host", default="127.0.0.1", help="bind address (default 127.0.0.1)")
    p.add_argument("--id", type=lambda x: int(x, 0), default=1, help="ESP_ID (e.g. 1 or 0x0001)")
    p.add_argument("--period", type=float, default=30.0, help="keep-alive period seconds")
    p.add_argument("--climate-period", type=float, default=15.0,
                   help="climate report period seconds")
    args = p.parse_args()
    try:
        asyncio.run(_main_async(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
