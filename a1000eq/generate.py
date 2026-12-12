"""Make presets with the built-in PEQ generator (a1000eq.peq).

Before any new preset is trusted, the generator must reproduce the coefficients
the headset stored for its original (app-made) slots byte for byte.
"""
from __future__ import annotations

import time

from . import peq
from . import protocol as p
from . import store

# Accepted ranges (outside what was tried on hardware the tool refuses).
SLIDER_RANGE = (-10, 10)
EXTRA_FREQ = (20.0, 20000.0)
EXTRA_GAIN = (-12.0, 6.0)
EXTRA_Q = (0.3, 10.0)
MAX_EXTRA = 1                       # 9 app bands + 1 extra = 10, the largest count verified


class GenError(RuntimeError):
    pass


def generate(bands: list[tuple[int, float, float, float]]) -> bytes:
    """Coefficient record (rate blocks 1, 2, 5, 6) for bands in app order."""
    if peq.peak(bands) > peq.MAX_PEAK_DB:
        raise GenError(f"the combined boost peaks above {peq.MAX_PEAK_DB:.1f} dB; the app's library "
                       "then lowers the level in a way this tool does not reproduce. Lower some boosts")
    return peq.coefficients(bands)


def self_test(mac: str) -> list[int]:
    """Regenerate every original slot of this headset; refuse unless all match byte for byte."""
    checked = []
    for slot in p.SLOT_KEYS:
        orig = store.original_slot(mac, slot)
        if not orig:
            continue
        coef, ui, _ = orig
        bands = p.slider_bands(p.sliders_from_ui(ui))       # app sliders alone stay below the peak limit
        order = [r for r, _ in p.coef_rates(coef)]
        if p.reorder_rates(peq.coefficients(bands), order) != coef:
            raise GenError(f"self-test failed: regenerated Custom {slot} differs from the headset's copy; "
                           "this headset's EQ does not match the generator, refusing")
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


def make_preset(mac: str, name: str, sliders: list[float],
                extras: list[tuple[int, float, float, float]], desc: str) -> dict:
    check_sliders(sliders)
    if len(extras) > MAX_EXTRA:
        raise GenError(f"at most {MAX_EXTRA} extra band (10 bands in total) is supported")
    slots = self_test(mac)
    coef = generate(p.slider_bands(sliders) + extras)
    entry = {
        "desc": desc,
        "sliders": sliders,
        "extra": [[f, g, q] for _, f, g, q in extras],
        "coef": store.b64(coef),
        "self_test_slots": slots,
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    store.save_preset(mac, name, entry)
    return entry
