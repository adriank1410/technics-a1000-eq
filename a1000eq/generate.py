"""Make presets with the PEQ generator from a separate clone of feiudfyg/technics-rev.

Nothing from that repository is bundled here: its tools/peq_gen.py runs as a
subprocess, with the PEQ library from its own tree. Before any new preset is
trusted, the generator must reproduce the coefficients the headset stored for
its original (app-made) slots byte for byte.
"""
from __future__ import annotations

import hashlib
import json
import struct
import subprocess
import tempfile
import time
from pathlib import Path

from . import protocol as p
from . import store

# libnative-peq.so in technics-rev android/app/src/main/jniLibs/arm64-v8a (the build peq_gen.py targets)
KNOWN_LIB_SHA256 = "ffa603fecd3e496a12c5b1f541b56b2c83566801f19200db9ed92cc27bb0ee68"
LIB_RELPATH = "android/app/src/main/jniLibs/arm64-v8a/libnative-peq.so"
TYPE_ARG = {p.PEAKING: "peaking", p.LOW_SHELF: "low_shelf"}

# Accepted ranges (outside what was tried on hardware the tool refuses).
SLIDER_RANGE = (-10, 10)
EXTRA_FREQ = (20.0, 20000.0)
EXTRA_GAIN = (-12.0, 6.0)
EXTRA_Q = (0.3, 10.0)
MAX_EXTRA = 1                       # 9 app bands + 1 extra = 10, the largest count verified


class GenError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Generator:
    def __init__(self, technics_rev: str, python: str, lib: str | None = None,
                 allow_other_lib: bool = False):
        root = Path(technics_rev).expanduser()
        self.script = root / "tools" / "peq_gen.py"
        self.lib = Path(lib).expanduser() if lib else root / LIB_RELPATH
        self.python = python
        if not self.script.exists():
            raise GenError(f"{self.script} not found: point --technics-rev at a clone of feiudfyg/technics-rev")
        if not self.lib.exists():
            raise GenError(f"{self.lib} not found")
        self.lib_sha = sha256(self.lib)
        if self.lib_sha != KNOWN_LIB_SHA256 and not allow_other_lib:
            raise GenError(f"unexpected libnative-peq.so (sha256 {self.lib_sha}); "
                           "use --allow-other-lib to try it (the byte-exact self-test still applies)")
        self.script_sha = sha256(self.script)

    def run(self, bands: list[tuple[int, float, float, float]]) -> bytes:
        """Coefficient record (rate blocks in generator order) for bands in app order."""
        # The app hands bands to the library sorted by gain, highest first (stable);
        # this ordering reproduces stored slots exactly.
        ordered = sorted(bands, key=lambda b: -b[2])
        arg = json.dumps([[TYPE_ARG[t], f, g, q] for t, f, g, q in ordered])
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "payload.bin"
            try:
                r = subprocess.run([self.python, str(self.script), "--lib", str(self.lib),
                                    "--out", str(out), "--bands", arg],
                                   capture_output=True, text=True, timeout=300)
            except (OSError, subprocess.TimeoutExpired) as e:
                raise GenError(f"could not run the generator with {self.python}: {e}")
            if r.returncode != 0 or not out.exists():
                raise GenError(f"peq_gen.py failed: {(r.stderr or r.stdout).strip()[-500:]}")
            raw = out.read_bytes()
        if not raw or raw[0] != 0:
            raise GenError("generator output has an unexpected format")
        coef = raw[1:]
        try:
            count = p.band_count(coef)
        except (ValueError, IndexError, struct.error):
            raise GenError("generator output is truncated or malformed")
        if count != len(bands):
            raise GenError("generator output has the wrong band count")
        return coef

    def self_test(self, mac: str) -> list[int]:
        """Regenerate every original slot of this headset; refuse unless all match byte for byte."""
        checked = []
        for slot in p.SLOT_KEYS:
            orig = store.original_slot(mac, slot)
            if not orig:
                continue
            coef, ui, _ = orig
            sliders = p.sliders_from_ui(ui)
            order = [r for r, _ in p.coef_rates(coef)]
            regen = p.reorder_rates(self.run(p.slider_bands(sliders)), order)
            if regen != coef:
                raise GenError(f"self-test failed: regenerated Custom {slot} differs from the headset's copy; "
                               "the generator or library does not match this headset, refusing")
            checked.append(slot)
        if not checked:
            raise GenError("no clean backup of an app-made slot: run `probe` first")
        return checked


def check_sliders(sliders: list[float]) -> None:
    if len(sliders) != 8:
        raise GenError("give exactly 8 slider values (110 250 500 1k 2.5k 4k 8k 12k)")
    lo, hi = SLIDER_RANGE
    for s in sliders:
        if not lo <= s <= hi or s != int(s):
            raise GenError(f"slider values must be whole dB between {lo} and {hi}")


def parse_extra(text: str) -> tuple[int, float, float, float]:
    try:
        f, g, q = (float(x) for x in text.split(":"))
    except ValueError:
        raise GenError(f"--extra expects FREQ:GAIN:Q, e.g. 6250:-3:3 (got {text!r})")
    for v, (lo, hi), name in ((f, EXTRA_FREQ, "frequency"), (g, EXTRA_GAIN, "gain"), (q, EXTRA_Q, "Q")):
        if not lo <= v <= hi:
            raise GenError(f"extra band {name} {v:g} is outside {lo:g}..{hi:g}")
    return (p.PEAKING, f, g, q)


def make_preset(gen: Generator, mac: str, name: str, sliders: list[float],
                extras: list[tuple[int, float, float, float]], desc: str) -> dict:
    check_sliders(sliders)
    if len(extras) > MAX_EXTRA:
        raise GenError(f"at most {MAX_EXTRA} extra band (10 bands in total) is supported")
    slots = gen.self_test(mac)
    coef = gen.run(p.slider_bands(sliders) + extras)
    entry = {
        "desc": desc,
        "sliders": sliders,
        "extra": [[f, g, q] for _, f, g, q in extras],
        "coef": store.b64(coef),
        "lib_sha256": gen.lib_sha,
        "peq_gen_sha256": gen.script_sha,
        "self_test_slots": slots,
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    store.save_preset(mac, name, entry)
    return entry
