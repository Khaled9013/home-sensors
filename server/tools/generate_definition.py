"""
generate_definition.py — Build an IR command definition JSON for the *general AC*
remote from the Saleae logic-analyzer CSV captures.

Deliverable 2 of the server webapp. Reuses the proven pipeline from
`rebuild_signals.py` + `analyzer.py` (see CLAUDE.md "Analyzer Internals"):

    Saleae CSV  ->  transitions  ->  denoise sub-100us ringing
                ->  cluster split on >50 ms idle  ->  one raw[] per button press
                ->  largest-gap threshold decode (for labelling / sanity only)
                ->  labelled, de-duplicated commands[]

The Saleae captures are demodulated envelopes (active-low, level 0 = mark), so they
contain NO carrier; we therefore write the known 38 kHz `frequency` into the file.

Output schema (instructions.md "IR signal definition JSON"):

    { "schema_version": 1, "remote": "general_ac", "frequency": 38000,
      "commands": [ { "name": "...", "raw": [mark, space, ...] }, ... ] }

A commands-only file (no "structure") is fully functional for v1 raw replay, and is
what we emit: the general remote's per-field structure (temperature stepper etc.)
requires a verified checksum rule, which is not yet derived from these captures.
See the module notes for the temperature-byte encoding that WAS confirmed.

Usage:  uv run python server/tools/generate_definition.py
        python server/tools/generate_definition.py            # plain python is fine
        python server/tools/generate_definition.py --compensate 125
        python server/tools/generate_definition.py --frequency 36000 --out general_ac_36k.json

--compensate D shifts D us from every mark into the following space (pair sums
preserved). Rationale: the capture receiver stretches marks / shrinks spaces by
~100-150 us; replaying its output verbatim gets distorted a SECOND time by the
AC's own receiver, and this remote's ~200 us spaces do not survive that. The
compensation pre-biases the replay so the AC's receiver sees roughly what the
original remote emitted.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

# ── paths ─────────────────────────────────────────────────────────────────────
ROOT    = Path(__file__).resolve().parents[2]        # D:\proj\ac_remote
CSV_DIR = ROOT / "analyzer captured data" / "general_ac_commands"
OUT     = ROOT / "ac_signals" / "general_ac_d125.json"

# ── pipeline constants (identical policy to rebuild_signals.py / analyzer.py) ──
IDLE_GAP_US = 50_000    # >50 ms idle separates distinct button presses
NOISE_US    = 100       # sub-100 us segments are probe ringing -> merged away
GAP_US      = 3_000     # inter-frame gap (not present in this single-frame remote)
FREQUENCY   = 38_000    # carrier is not in the demodulated capture; known value


# ── Saleae CSV -> clean raw mark/space arrays ─────────────────────────────────

def load_csv(path: Path):
    times, states = [], []
    with open(path) as f:
        r = csv.reader(f)
        next(r)                                      # skip "Time [s],Channel 1"
        for row in r:
            if not row:
                continue
            times.append(float(row[0]))
            states.append(int(row[1]))
    return times, states


def denoise(segs):
    """Merge any <NOISE_US segment sandwiched between two same-level segments
    (collapses probe ringing around real edges). Repeats to a fixed point."""
    changed = True
    while changed:
        changed = False
        out, i, n = [], 0, len(segs)
        while i < n:
            lvl, d = segs[i]
            if d < NOISE_US and 0 < i < n - 1 and out and out[-1][0] == segs[i + 1][0]:
                plvl, pd = out.pop()
                _, nd = segs[i + 1]
                out.append((plvl, pd + d + nd))
                i += 2
                changed = True
                continue
            out.append((lvl, d))
            i += 1
        segs = out
    return segs


def to_presses(path: Path):
    """Return one clean raw[] array (mark/space us, starting at the header mark)
    per button press found in the CSV."""
    times, states = load_csv(path)
    durs = [(times[i + 1] - times[i]) * 1e6 for i in range(len(times) - 1)]
    segs = denoise(list(zip(states[:-1], durs)))

    presses, cur = [], []
    for lvl, d in segs:
        if lvl == 1 and d > IDLE_GAP_US:             # long idle = end of a press
            if cur:
                presses.append(cur)
                cur = []
            continue
        cur.append((lvl, d))
    if cur:
        presses.append(cur)

    raws = []
    for pr in presses:
        while pr and pr[0][0] == 1:                  # drop any leading idle
            pr.pop(0)
        if pr:
            raws.append([round(d) for _, d in pr])
    return raws


# ── largest-gap threshold decode (labelling + sanity only) ────────────────────

def find_threshold(spaces):
    clean = sorted(s for s in spaces if 20 <= s <= GAP_US)
    if len(clean) < 2:
        return None
    threshold, max_gap = (clean[0] + clean[-1]) / 2, 0
    for i in range(1, len(clean)):
        gap = clean[i] - clean[i - 1]
        if gap > max_gap:
            max_gap, threshold = gap, (clean[i] + clean[i - 1]) / 2
    return threshold


def decode_bits(raw, thr):
    """Decode payload spaces to a bit string. Frame gaps (>GAP_US) become '|'.
    raw[1] is the header space and is skipped (data spaces start at index 3)."""
    bits = []
    for i in range(3, len(raw), 2):
        sp = raw[i]
        if sp > GAP_US:
            bits.append("|")
        else:
            bits.append("1" if sp > thr else "0")
    return "".join(bits)


# ── capture-order labelling (from general_ac_commands/commands.md) ────────────
#
# Default state during capture: temp 18, mode cool, fan highest.
#
#  on_off.csv     10 presses, alternating, first = ON  -> [power_on, power_off]*5
#  temp.csv       25 presses: 19..30, 30 again, 29..18 (started at 18)
#  modes.csv       8 presses: cool->dry->fan->auto cycle x2 -> [dry,fan,auto,cool]*2
#  swing_mode.csv  8 presses: vertical,horizontal,both,off cycle x2
#  fan_speed.csv  11 presses: started lowest, up to auto, back to lowest
#  powerfull_mode  7 presses: toggle, all identical -> single "powerful"

def temp_sequence():
    seq = [f"temp_{t}" for t in range(19, 31)]       # 19..30 going up
    seq += ["temp_30"]                               # pressed 30 again at the top
    seq += [f"temp_{t}" for t in range(29, 17, -1)]  # 29..18 coming back down
    return seq


# fan_speed: reconstructed speed rank from the up/down sweep. The turning point of
# the sweep (reached just before pressing back down) is "auto"; the value seen only
# at the very end is the lowest speed. Ordinal labels keep the (verifiable) ordering
# without over-claiming names we cannot confirm. See report for the mapping.
FAN_LABELS = [
    "fan_2", "fan_3", "fan_4", "fan_5", "fan_auto",       # up sweep p0..p4
    "fan_5", "fan_4", "fan_3", "fan_2",                   # back down p5..p8
    "fan_1", "fan_1",                                     # lowest, pressed twice
]

FILES = [
    ("on_off.csv",         ["power_on", "power_off"] * 5),
    ("temp.csv",           temp_sequence()),
    ("modes.csv",          ["mode_dry", "mode_fan", "mode_auto", "mode_cool"] * 2),
    ("swing_mode.csv",     ["swing_vertical", "swing_horizontal", "swing_both", "swing_off"] * 2),
    ("fan_speed.csv",      FAN_LABELS),
    ("powerfull_mode.csv", ["powerful"] * 7),
]

# preferred display order in the output file
ORDER = (
    ["power_on", "power_off"]
    + [f"temp_{t}" for t in range(18, 31)]
    + ["mode_cool", "mode_dry", "mode_fan", "mode_auto"]
    + ["fan_auto", "fan_1", "fan_2", "fan_3", "fan_4", "fan_5"]
    + ["swing_off", "swing_vertical", "swing_horizontal", "swing_both"]
    + ["powerful"]
)


# ── main ──────────────────────────────────────────────────────────────────────

def compensate(raw, delta_us):
    """Shift delta_us from every mark into the following space (marks floored at
    150 us so a heavy compensation cannot destroy a short mark)."""
    out = list(raw)
    for i in range(0, len(out) - 1, 2):
        shift = min(delta_us, out[i] - 150)
        if shift > 0:
            out[i] -= shift
            out[i + 1] += shift
    return out


def raw_delta(a, b):
    """Max absolute per-element us difference between two same-length raw arrays,
    or None if lengths differ."""
    if len(a) != len(b):
        return None
    return max(abs(x - y) for x, y in zip(a, b))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--compensate", type=int, default=0, metavar="D",
                    help="us shifted from each mark to the following space (default 0)")
    ap.add_argument("--frequency", type=int, default=FREQUENCY,
                    help=f"carrier frequency Hz written to the file (default {FREQUENCY})")
    ap.add_argument("--out", default=None,
                    help="output file (default ac_signals/general_ac_d125.json; "
                         "relative paths resolve against the project root)")
    args = ap.parse_args()
    out_path = OUT if args.out is None else (ROOT / args.out)

    commands = {}          # label -> representative raw[]
    repeats  = {}          # label -> list of raw[] seen (for the sanity check)
    bits_of  = {}          # label -> decoded bit string (must be consistent)
    anomalies = []
    per_file_counts = {}

    for fn, labels in FILES:
        path = CSV_DIR / fn
        if not path.exists():
            anomalies.append(f"MISSING FILE: {path}")
            continue
        presses = to_presses(path)
        if len(presses) != len(labels):
            anomalies.append(
                f"{fn}: expected {len(labels)} presses, found {len(presses)} "
                f"(labels and captures out of sync)"
            )
        # per-file threshold from all payload spaces
        all_spaces = [p[i] for p in presses for i in range(3, len(p), 2)]
        thr = find_threshold(all_spaces)
        per_file_counts[fn] = len(presses)

        for raw, label in zip(presses, labels):
            repeats.setdefault(label, []).append(raw)
            bits = decode_bits(raw, thr) if thr else ""
            if label in bits_of and bits_of[label] != bits:
                anomalies.append(
                    f"{fn}: label '{label}' decoded two DIFFERENT bit patterns "
                    f"-> capture-order labelling is likely wrong"
                )
            bits_of.setdefault(label, bits)
            commands.setdefault(label, raw)          # first occurrence is representative

        # cross-check: different labels in this file must have different bits
        seen = {}
        for raw, label in zip(presses, labels):
            b = decode_bits(raw, thr) if thr else ""
            if b in seen and seen[b] != label:
                anomalies.append(
                    f"{fn}: labels '{seen[b]}' and '{label}' share identical bits "
                    f"-> they are the same command (labelling collision)"
                )
            seen[b] = label

    # sanity check: repeated presses of the same command must be near-identical
    print("Sanity check — repeated presses of the same command:")
    for label, raws in sorted(repeats.items()):
        if len(raws) < 2:
            continue
        ref = raws[0]
        deltas = [raw_delta(ref, r) for r in raws[1:]]
        if any(d is None for d in deltas):
            anomalies.append(f"'{label}': repeats have different raw LENGTHS")
            print(f"  {label:16} LENGTH MISMATCH across repeats")
            continue
        worst = max(deltas)
        flag = "  <-- large!" if worst > 200 else ""
        print(f"  {label:16} x{len(raws):2}  max jitter {worst:4} us{flag}")
        if worst > 200:
            anomalies.append(f"'{label}': repeats differ by up to {worst} us")

    # ordered output
    def sort_key(lbl):
        return (ORDER.index(lbl) if lbl in ORDER else len(ORDER), lbl)

    out = {
        "schema_version": 1,
        "remote": "general_ac",
        "frequency": args.frequency,
        "commands": [
            {"name": lbl, "raw": compensate(commands[lbl], args.compensate)}
            for lbl in sorted(commands, key=sort_key)
        ],
    }
    out_path.write_text(json.dumps(out, indent=2))

    # report
    print(f"\nPer-file press counts: {per_file_counts}")
    print(f"\nWrote {out_path}  —  {len(out['commands'])} commands, "
          f"frequency {args.frequency} Hz, compensation {args.compensate} us")
    print("Commands extracted:")
    for c in out["commands"]:
        print(f"  {c['name']:18} raw[{len(c['raw'])}]  header {c['raw'][0]}/{c['raw'][1]} us")

    if anomalies:
        print("\nANOMALIES:")
        for a in anomalies:
            print(f"  ! {a}")
    else:
        print("\nNo anomalies — all repeated presses are consistent.")


if __name__ == "__main__":
    main()
