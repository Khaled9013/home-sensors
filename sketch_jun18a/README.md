# Hardware and firmware

The board that lives in the room. It measures temperature and humidity, and
transmits infrared signals at an air conditioner.

- Microcontroller: **Seeed XIAO ESP32-C6**
- Board: 70 mm round, 2 layers, all through-hole parts
- Build target: `esp32:esp32:XIAO_ESP32C6`

---

## 1. Wiring

Only five pins on the XIAO are used. Everything else is free.

| XIAO pin | Silk | GPIO | Goes to |
|---:|---|---|---|
| 4 | `D3` | **21** | 470 Ω into the base of the 2N2222, which drives the IR LED |
| 10 | `D9` | **20** | DHT11 data pin (10 kΩ pull-up already on the board) |
| 12 | `3V3_OUT` | — | Power for the DHT11 and its pull-up |
| 13 | `GND` | — | Ground for everything |
| 14 | `VBUS` | — | 5 V for the IR LED, through 33 Ω |

In code you can write either `D3` / `D9` or `21` / `20`. Prefer `D3` and `D9`
— they stay correct even if Seeed changes the pin mapping later.

Neither pin is special on the ESP32-C6. They are not strapping pins and they are
not used by the USB connection, so they are safe to drive as soon as the board
starts.

### Parts list

| Ref | Part |
|---|---|
| U1 | XIAO ESP32-C6 |
| U2 | DHT11 temperature/humidity sensor |
| D1 | 940 nm infrared LED, 10 mm |
| Q1 | 2N2222 transistor, TO-92 |
| R1 | 470 Ω |
| R2 | 33 Ω |
| R3 | 10 kΩ |
| R4 | 10 kΩ |

---

## 2. The infrared side

```
5V (VBUS) ── 33Ω ── [IR LED] ── collector
                                  2N2222 (Q1)
GPIO21 ── 470Ω ──┬── base         emitter ── GND
                 │
                10kΩ
                 │
                GND
```

**Driving the pin high turns the LED on.**

Why the transistor is there: the ESP32 pin alone can only supply a few
milliamps, which lights the LED but nowhere near brightly enough to reach across
a room. The pin instead switches the transistor, and the transistor lets about
**100 mA** through the LED from the 5 V rail. That is what gives it range.

The 10 kΩ from base to ground (R4) holds the transistor off while the pin is
still floating during startup. The firmware also sets the pin low as the very
first thing it does, so the LED can never be left on by accident.

### Generating the signal

Infrared remotes do not simply switch the LED on and off. They flicker it at
around **38 kHz** and switch that flicker on and off in a pattern. The AC's
receiver only listens for light flickering at that rate, which is how it ignores
sunlight and room lighting.

The firmware uses the **RMT** hardware built into the ESP32 for this, so the
timing is exact and the CPU is not tied up counting microseconds. The carrier
frequency comes with each command rather than being fixed, since it is not 38 kHz
on every brand.

Duty cycle is set to **50 %** in `config.h`. That is the setting the receiver
responds to most strongly; moving away from 50 in either direction makes the
signal weaker, and 100 % removes the flicker entirely so nothing is received at
all.

**Do not leave the LED on continuously.** Real signals are short bursts with long
gaps, which is why 100 mA is safe. Holding the pin high would run 100 mA through
the LED non-stop.

---

## 3. The sensor side

- Powered from **3.3 V**, data on **GPIO20**.
- The 10 kΩ pull-up (R3) is already on the board. Do not add another, and do not
  turn on the ESP32's internal one.

The DHT11 uses one wire for everything. To read it, the board pulls the line low
for 18 ms, lets go, and then the sensor answers with 40 bits, timing each one by
how long it holds the line high.

Things worth knowing:

- **Never read it faster than once per second.** Two seconds is the safe number.
  Reading faster gives you stale or corrupt values.
- It reports **whole degrees and whole percent**. Do not display decimals you do
  not actually have.
- Reads fail now and then; that is normal. The firmware retries, and treats a
  failure as "no new data" rather than an error.

---

## 4. Power

The two supplies behave differently and it matters:

- **3.3 V** comes from the XIAO's own regulator and is there whenever the board
  has power, USB or battery. The sensor always works.
- **5 V is USB power.** It is only present with a USB cable plugged in.
  **On battery the infrared LED will not transmit.** There is no boost converter
  on the board, and no way for the firmware to detect the situation, so this is a
  hardware limitation rather than something software can fix.

---

## 5. The files

| File | What it does |
|---|---|
| `sketch_jun18a.ino` | Main file. Starts everything and creates the tasks. Contains no real logic itself. |
| `config.h` | Every constant in one place: pins, ports, packet numbers, timings, stored settings. The network parts must match the server. |
| `wifi_driver.*` | Connects to WiFi. If it cannot, it starts its own network and serves a page to enter the details. |
| `discovery_driver.*` | Answers the server's search, then sends readings and keep-alive messages to it. |
| `command_server.*` | Listens for commands from the server and hands them to the IR driver. |
| `ir_driver.*` | Transmits an infrared signal using the RMT hardware. |
| `dht_driver.*` | Reads the DHT11. |
| `storage_driver.*` | Saves WiFi details and settings in flash so they survive a restart. |

Each driver is a `.h` / `.cpp` pair that does not include any other driver.
Anything one needs from another is passed in as a function from the main file,
so a driver can be lifted into another project on its own.

They each run as their own task: WiFi has the highest priority so connecting
stays responsive, and the sensor has the lowest since a reading is never urgent.

---

## 6. Building and flashing

```bash
arduino-cli compile --fqbn esp32:esp32:XIAO_ESP32C6 sketch_jun18a
arduino-cli compile --fqbn esp32:esp32:XIAO_ESP32C6 -u -p COM7 sketch_jun18a
```

Replace `COM7` with your port; `arduino-cli board list` shows it. The Arduino IDE
works too — open `sketch_jun18a.ino` and pick the XIAO ESP32C6 board.

To watch what it is doing:

```bash
arduino-cli monitor -p COM7 -c baudrate=115200
```

Only one program can hold the serial port at a time. If you get an "access
denied" error, close the serial monitor first.

### First run

With no saved WiFi details the board starts its own open network called
**`AC-IR-01`** (the number is its ID). Join it, open `http://192.168.4.1/`,
choose your network and enter the password. It saves them and connects. From
then on it goes straight to your network at startup.

### Two things about the ESP32-C6

Both of these caused real problems during the port and are easy to trip over
again:

- **It has one CPU core.** Tasks must be created with `xTaskCreate`. Pinning one
  to core 1, which the older dual-core ESP32 allowed, crashes on startup here.
- **It has only two RMT transmit channels.** The larger memory-block settings do
  not exist for this chip, so `ir_driver.cpp` picks the size behind a compile-time
  check. Hard-coding the bigger value stops it from compiling.

### Giving each board its own ID

Every board needs a different `ESP_ID`. Edit it at the top of `config.h` before
flashing the second one:

```c
#define ESP_ID 0x0002
```

The ID is what the server uses to tell boards apart, and it also becomes the
number in the setup network name.
