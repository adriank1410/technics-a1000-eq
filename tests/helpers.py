"""Shared fixtures: synthetic slot data (no real headset data in the repository)."""
import base64
import hashlib
import json
import os
import struct
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from a1000eq import protocol as p  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
MAC = "AA:BB:CC:DD:EE:FF"
GEN_ORDER = [1, 2, 5, 6]          # order the generator writes rate blocks in
APP_ORDER = [1, 6, 2, 5]          # order the headset stores them in


def fake_coef(bands_arg: list, order=GEN_ORDER) -> bytes:
    """Deterministic stand-in for generator output; bands_arg as passed to peq_gen.py."""
    norm = [[b[0]] + [float(x) for x in b[1:]] for b in bands_arg]
    seed = hashlib.sha256(json.dumps(norm).encode()).digest()
    n = 10 * len(bands_arg) + 3
    out = struct.pack("<HH", 4, 0)
    for rid in order:
        vals = [(seed[(i + rid) % 32] - 128) * 100 for i in range(n)]
        out += struct.pack("<HH", rid, n) + struct.pack(f"<{n}h", *vals)
    return out


def generator_arg(bands) -> list:
    """What generate.Generator.run passes for bands in app order."""
    names = {p.PEAKING: "peaking", p.LOW_SHELF: "low_shelf"}
    ordered = sorted(bands, key=lambda b: -b[2])
    return [[names[t], f, g, q] for t, f, g, q in ordered]


def app_slot(sliders):
    """A 9-band slot as the app would store it (764/167 bytes)."""
    bands = p.slider_bands(sliders)
    coef = p.reorder_rates(fake_coef(generator_arg(bands)), APP_ORDER)
    return coef, p.build_ui(bands)


SLIDERS = {1: [2, 0, 1, 2, -5, -1, -6, -8], 2: [2, 0, 1, 2, -4, 2, -2, -7], 3: [2, 0, 1, 2, -3, 2, -2, -7]}


class Env:
    """Temporary A1000EQ_HOME + fake headset state; set env vars for the fake bridge."""

    def __init__(self, **state):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, "home")
        self.state_path = os.path.join(self.tmp.name, "state.json")
        slots = {}
        for slot, sl in SLIDERS.items():
            coef, ui = app_slot(sl)
            slots[str(slot)] = {"coef": base64.b64encode(coef).decode(), "ui": base64.b64encode(ui).decode()}
        st = {"firmware": "JPC1ZB 1.020", "battery": 63, "group": 11, "slots": slots, "log": []}
        st.update(state)
        self.write(st)
        os.environ["A1000EQ_HOME"] = self.home
        os.environ["A1000EQ_BRIDGE"] = os.path.join(HERE, "fake_bridge.py")
        os.environ["FAKE_STATE"] = self.state_path

    def read(self):
        with open(self.state_path) as f:
            return json.load(f)

    def write(self, st):
        with open(self.state_path, "w") as f:
            json.dump(st, f)

    def update(self, **kw):
        st = self.read()
        st.update(kw)
        self.write(st)

    def slot(self, n):
        s = self.read()["slots"][str(n)]
        return base64.b64decode(s["coef"]), base64.b64decode(s["ui"])

    def sent_ids(self):
        return [int(h[8:10], 16) | (int(h[10:12], 16) << 8) for h in self.read()["log"]]

    def close(self):
        self.tmp.cleanup()
