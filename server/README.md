# The website

Runs on your PC (or a Raspberry Pi). Finds the boards on your network, shows
what they are reading, and sends AC commands to them.

Built with Python and FastAPI, with a SQLite file for storage. The pages are
plain HTML and JavaScript, so there is nothing to compile — no Node, no build
step.

---

## 1. Running it

```bash
cd server
uv sync
uv run uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Then open `http://localhost:8000`.

The first time, sign in with **admin** / **admin123**. It immediately makes you
choose your own username and password before anything else opens.

Windows will ask whether to let Python through the firewall. **Say yes for
private networks**, otherwise the boards' replies never reach the server and
nothing will ever be found.

---

## 2. Using it

**Scan now** shouts on the network asking for boards. It also happens on its own
every 30 minutes. Anything that answers shows up as a card.

Each card shows:

- a **green or red dot** — green while the board has been heard from recently,
  red after 20 minutes of silence
- the **device type**, which the board announces itself
- its **address** and **total running time**
- the **temperature and humidity**, with how long ago it was measured

**Rename** gives a card a proper name like "Living Room" or "Kitchen" instead of
`ESP-0001`. The name is yours and is kept in the database.

Clicking a card opens it. There you upload a signal file for that AC, and once
it is loaded you get a button per command.

A green result means the signal left the board. It cannot mean more than that —
there is no way to know whether the AC obeyed, or whether someone has since
picked up the real remote.

### Signal files

A signal file lists every button of one remote and the exact flash pattern for
it. They live in `ac_signals/` at the top of the project. `general_ac_d125.json`
is the General AC remote; `york_ac.json` is the York one.

To rebuild the General AC file from the original recordings:

```bash
uv run python tools/generate_definition.py --compensate 125
```

The `--compensate` part matters. The recording equipment stretches each flash by
a fraction of a millisecond, and the AC's own receiver stretches it again when
you play it back. Without correcting for that, the shortest gaps in this remote's
signal disappear and the AC ignores everything. 125 microseconds is the value
that works.

---

## 3. The files

| File | What it does |
|---|---|
| `app/main.py` | Puts the application together and starts it. |
| `app/config.py` | Settings, and the packet numbers shared with the firmware. |
| `app/db.py` | Database tables and connections. Adds missing columns on startup, so an existing database keeps working after an update. |
| `app/models.py` | Every database read and write. |
| `app/auth.py` | Sign-in, sessions and permissions. |
| `app/security.py` | Password hashing and token generation. |
| `app/shell_routes.py` | Sign in and out, the first-run password change, user management. |
| `app/plugin.py` | Finds sub-apps and loads them. |
| `app/templating.py` | Renders pages and builds the top bar. |
| `app/templates/` | The HTML. |
| `app/static/` | The stylesheet and JavaScript. |

The device pages are a sub-app in `app/apps/ir_sender/`:

| File | What it does |
|---|---|
| `__init__.py` | Registers the sub-app with the main application. |
| `router.py` | The page and its API. |
| `protocol.py` | Builds and reads the packets. The only file that knows the byte layout. |
| `discovery.py` | The network socket: sends the search, receives replies and readings. |
| `service.py` | The background timers and the live-update hub. |
| `state.py` | Turns a database row into what the page displays. |
| `sender.py` | Sends one command to a board and reports back. |
| `structure_codec.py` | Edits a single setting inside a signal, for files that describe their own layout. |

The folder is called `ir_sender` for historical reasons. It is displayed as
"Home Sensors". The name is left alone because per-user permissions are recorded
against it, and renaming the folder would take away everyone's access.

### Adding another app

Drop a folder into `app/apps/` with an `APP_META` and a `router` in it, and
restart. It gets its own tab. Nothing else needs to change.

---

## 4. Tests

```bash
uv run pytest tests/ -q
```

This includes a full run-through against a fake board over real network sockets:
signing in, finding the device, keep-alives and restarts, sensor readings and
sensor failures, uploading a signal file, and sending a command with the exact
bytes checked.

`tests/esp_simulator.py` is that fake board, and it can be run on its own when
you want to try the website without any hardware:

```bash
# terminal 1
$env:AC_REMOTE_DISCOVERY_BIND="127.0.0.1"
$env:AC_REMOTE_BROADCAST_TARGETS="127.0.0.2"
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000

# terminal 2
uv run python tests/esp_simulator.py --host 127.0.0.2 --id 1 --climate-period 10
```

Those two settings point the server at the fake board. Clear them again before
testing with a real one. They are needed because Windows does not deliver a
network-wide broadcast back to programs on the same machine.

---

## 5. Settings

| Variable | Default | What it is |
|---|---|---|
| `AC_REMOTE_DB` | `server/ac_remote.db` | Where the database file goes |
| `AC_REMOTE_DISCOVERY_BIND` | all interfaces | Which address to listen on |
| `AC_REMOTE_BROADCAST_TARGETS` | `255.255.255.255` | Where to send the search |
| `AC_REMOTE_COOKIE_SECURE` | `0` | Set to `1` when running behind HTTPS |

---

## 6. How it talks to the boards

Two ports, both fixed and shared with the firmware. Every number is
little-endian. `app/config.py` and `sketch_jun18a/config.h` must agree.

**UDP 9800** — finding boards and hearing from them

| Packet | Direction | Contents |
|---|---|---|
| Search | server → everyone | `0xB325` |
| Reply | board → server | `0xC253`, ID, device type |
| Keep-alive | board → server | `0x03A5`, ID, seconds since it started |
| Reading | board → server | `0xD35A`, ID, device type, status, temperature ×10, humidity ×10 |

**TCP 9500** — sending commands

A command is `0x01`, the carrier frequency, how many durations follow, then the
durations themselves in microseconds. The reply is two bytes: `0x81` and a
status code.

Some details worth knowing:

- Only a discovery reply ever adds a board. Keep-alives and readings from an ID
  the server does not recognise are ignored.
- Readings are sent even when the sensor read **failed**. That is deliberate: a
  broken sensor on a working board is a different problem from a board that has
  gone offline, and they should not look the same.
- Readings are multiplied by 10 on the wire. The DHT11 only gives whole numbers,
  but a better sensor could be fitted later without changing the packet.
- The board reports how long it has been running since it last started. The
  server adds that up over time, so a restart does not reset the total.
