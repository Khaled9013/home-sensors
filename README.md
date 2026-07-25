# Home Sensors

A small home automation setup. A custom board sits in a room, measures the
temperature and humidity, and can control the air conditioner by copying the
signals of its infrared remote. A web page on your PC shows every board you have
and lets you press the AC buttons from a browser.

The idea started as a question — can a microcontroller replace the AC remote? —
which meant recording what the real remote sends and working out how to repeat
it. That part is done, and the board now does both jobs: it reads the room and
it talks to the AC.

## How it works

```
   [ board in the room ]                      [ PC running the server ]

   DHT11 sensor  ──┐                             web page in a browser
                   ├── XIAO ESP32-C6  ── WiFi ──  server
   IR LED       ───┘                             database
        │
        └── invisible light ──> air conditioner
```

1. The server shouts on the local network asking if any boards are out there.
2. Every board answers with its ID and what kind of device it is.
3. From then on the board sends a temperature and humidity reading every minute,
   and a short "still here" message every three minutes.
4. When you press a button on the web page, the server sends the signal for that
   button to the board, and the board flashes it out of its infrared LED at the
   air conditioner.

## The parts

### Hardware

| Part | What it does |
|---|---|
| **Seeed XIAO ESP32-C6** | The brain. A small board with WiFi built in. Runs the firmware, reads the sensor, drives the LED, and talks to the PC. |
| **DHT11 sensor** | Measures temperature and humidity. Cheap and slow, accurate to about a whole degree, which is fine for a room. |
| **Infrared LED (940 nm)** | The "light bulb" that talks to the AC. It works exactly like the LED in the end of a normal remote — the light is there, your eyes just cannot see it. |
| **2N2222 transistor** | A switch. The ESP32 pin on its own is too weak to light the LED brightly enough to reach across a room, so the pin flicks this transistor instead, which lets a much larger current through the LED. |
| **Resistors** | The 33 Ω sets how much current the LED gets. The 470 Ω limits what flows into the transistor. The two 10 kΩ hold the transistor off at startup and keep the sensor line at a sensible level. |

Full wiring, pin numbers and build notes: [`sketch_jun18a/README.md`](sketch_jun18a/README.md).

### Software

| Part | What it does |
|---|---|
| **Firmware** (`sketch_jun18a/`) | The program on the board. Connects to WiFi, answers the server, reads the sensor, and transmits infrared signals on demand. |
| **Server** (`server/`) | The website and everything behind it. Finds boards, stores them, shows the readings, and sends commands. |
| **Signal files** (`ac_signals/`) | One file per remote, listing every button and the exact flash pattern for it. The board is never told what "power" means; it just repeats the pattern it is given. |

Details for the website: [`server/README.md`](server/README.md).

## Why infrared is the fiddly part

An AC remote does not send a "turn on" message in any normal sense. It blinks
its LED on and off tens of thousands of times a second, and the *lengths* of
those blinks spell out the command. Every manufacturer uses its own lengths and
its own layout.

So the only way to control an unknown AC is to watch its real remote with a
logic analyser, write down every blink length for every button, and play them
back exactly. That recording is what a signal file holds. `ac_signals/` has two:
one for a General AC remote and one for a York.

## Getting started

1. Build the board and flash the firmware — see
   [`sketch_jun18a/README.md`](sketch_jun18a/README.md).
2. Power it up. The first time, it makes its own WiFi network called `AC-IR-01`.
   Join it, open `http://192.168.4.1/`, and pick your home network.
3. Start the server — see [`server/README.md`](server/README.md).
4. Open `http://localhost:8000`, sign in, and press **Scan now**.
5. The board appears. Rename it to something useful like "Living Room", upload
   the signal file for your AC, and the buttons show up.

## Current limits

- The board takes a fixed address, `192.168.1.200`, so your home network has to
  be `192.168.1.x`. Changing it means editing one line in the firmware.
- The infrared LED runs off the USB power. On battery the board still measures
  the room, but it cannot transmit.
- The server can only tell you the last command it *sent*. It has no way of
  knowing whether the AC actually did it, or whether someone has since used the
  physical remote.
