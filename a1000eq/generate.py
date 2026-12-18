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
MAX_EXTRA = p.MAX_LIVE_BANDS - 9    # 9 app bands + extras (above p.MAX_SLOT_BANDS in total: live only)
MAX_BANDS = p.MAX_LIVE_BANDS        # parametric mode: own bands (above p.MAX_SLOT_BANDS: live only)
PAD_TO = 10                         # fewer own bands are padded with neutral ones to this verified size
BAND_TYPES = {"peaking": p.PEAKING, "low_shelf": p.LOW_SHELF, "high_shelf": p.HIGH_SHELF}
BAND_GAIN = (-12.0, 10.0)           # checked against the app's library; on hardware only up to +6 so far
NEUTRAL = (p.PEAKING, 1000.0, 0.0, 1.0)   # 0 dB: passes the signal unchanged


class GenError(RuntimeError):
    pass


def generate(bands: list[tuple[int, float, float, float]]) -> bytes:
    """Coefficient record (rate blocks 1, 2, 5, 6) for bands in app order."""
    if peq.overflows(bands):
        raise GenError("the boosts stack too high for the headset's number format; "
                       "lower the boosts that overlap at the peak")
    if peq.ambiguous(bands):
        raise GenError("one cut sits right at the level where the app's library changes how it stores "
                       "the filters, and which way it goes there is not known; change a slider by 1 dB, "
                       "or the extra band or one of your own bands by 0.1 dB")
    return peq.coefficients(bands)


def self_test(mac: str) -> list[int]:
    """Regenerate every original slot of this headset; refuse unless all match byte for byte."""
    checked = []
    for slot in p.SLOT_KEYS:
        orig = store.original_slot(mac, slot)
        if not orig:
            continue
        coef, ui, _ = orig
        bands = p.slider_bands(p.sliders_from_ui(ui))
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


def parse_band(text: str) -> tuple[int, float, float, float]:
    parts = text.split(":")
    try:
        typ = BAND_TYPES[parts[0]]
        f, g, q = (float(x) for x in parts[1:])
    except (KeyError, ValueError):
        raise GenError(f"--band expects TYPE:FREQ:GAIN:Q with TYPE one of {', '.join(BAND_TYPES)}, "
                       f"e.g. peaking:6250:-3:3 (got {text!r})")
    for v, (lo, hi), name in ((f, EXTRA_FREQ, "frequency"), (g, BAND_GAIN, "gain"), (q, EXTRA_Q, "Q")):
        if not lo <= v <= hi:
            raise GenError(f"band {name} {v:g} is outside {lo:g}..{hi:g}")
    return (typ, f, g, q)


def make_parametric(mac: str, name: str, bands: list[tuple[int, float, float, float]], desc: str) -> dict:
    """Up to 15 own bands instead of the app's; the app then shows all sliders at 0."""
    if not 1 <= len(bands) <= MAX_BANDS:
        raise GenError(f"give 1 to {MAX_BANDS} bands")
    slots = self_test(mac)
    coef = generate(bands + [NEUTRAL] * max(0, PAD_TO - len(bands)))
    entry = {
        "desc": desc,
        "sliders": [0.0] * 8,
        "extra": [],
        "bands": [[p.TYPE_NAMES[t], f, g, q] for t, f, g, q in bands],
        "coef": store.b64(coef),
        "self_test_slots": slots,
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    store.save_preset(mac, name, entry)
    return entry


def make_preset(mac: str, name: str, sliders: list[float],
                extras: list[tuple[int, float, float, float]], desc: str) -> dict:
    check_sliders(sliders)
    if len(extras) > MAX_EXTRA:
        raise GenError(f"at most {MAX_EXTRA} extra bands ({p.MAX_LIVE_BANDS} bands in total) are supported")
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
