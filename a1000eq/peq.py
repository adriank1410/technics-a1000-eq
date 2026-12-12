"""PEQ coefficient records for the EAH-A1000, computed in plain Python.

Written from the inputs and outputs of the Technics app's PEQ library (black-box
comparison, no code taken from it). It reproduces the records the headset stores
byte for byte; generate.py still checks that against the headset's own slots
before any preset is made.

Record layout: u16 rate count, u16 0, then per sample rate u16 rate id, u16 count
and `count` int16 values: band count, headroom, then per band five coefficients.
Each coefficient is a 24-bit fixed-point number (scale 2^23) stored in the top
three bytes of an int32 that is split into two int16 (high half first).

Per band, from the textbook biquad formulas (RBJ Audio EQ Cookbook), normalised
so that a0 = 1, the record holds  b1/2,  b2,  a1/2,  a2  and one more value, where
the numerator is normally divided by b0 and b0 is moved into the last band's
value (the overall gain: 10^(master/20) / (32 * headroom) times those b0).

The library looks for peaks of the magnitude response at every whole Hz from 0 Hz
to fs/2. Headroom: 1/1.19, lowered to 4/(1.19 * peak) when the combined response
peaks above 4 (+12 dB); the first band's numerator is scaled by it, and the
overall gain makes up for it, but by 2 (6 dB) at most: above a peak of 8 (+18 dB)
the preset plays quieter. A cut band
(b0 < 1) that would lift the chain built so far (times the headroom) past 4 keeps
its b0: its numerator is stored undivided and b0 goes into the value before it
(the previous band's fifth value, or the headroom field for the first band).
Within the tool's ranges this matches every reference record byte for byte.
"""
from __future__ import annotations

import cmath
import functools
import math
import struct

from . import protocol as p

RATES = [(1, 44100), (2, 48000), (5, 88200), (6, 96000)]   # rate id, sample rate in Hz
HEADROOM = 1.19
MASTER_DB = -7.5                                            # what the app uses
LIMIT = 4.0                         # response level above which the library rescales
AMBIGUOUS = 0.002                   # levels this close to LIMIT: which side the library takes is unknown


def biquad(typ: int, fs: float, freq: float, gain: float, q: float) -> tuple[list[float], list[float]]:
    """(b, a) normalised so a[0] == 1."""
    A = 10 ** (gain / 40)
    w = 2 * math.pi * freq / fs
    c, s = math.cos(w), math.sin(w)
    alpha = s / (2 * q)
    if typ == p.PEAKING:
        b = [1 + alpha * A, -2 * c, 1 - alpha * A]
        a = [1 + alpha / A, -2 * c, 1 - alpha / A]
    elif typ == p.LOW_SHELF:
        sq = 2 * math.sqrt(A) * alpha
        b = [A * ((A + 1) - (A - 1) * c + sq), 2 * A * ((A - 1) - (A + 1) * c),
             A * ((A + 1) - (A - 1) * c - sq)]
        a = [(A + 1) + (A - 1) * c + sq, -2 * ((A - 1) + (A + 1) * c), (A + 1) + (A - 1) * c - sq]
    elif typ == p.HIGH_SHELF:
        sq = 2 * math.sqrt(A) * alpha
        b = [A * ((A + 1) + (A - 1) * c + sq), -2 * A * ((A - 1) + (A + 1) * c),
             A * ((A + 1) + (A - 1) * c - sq)]
        a = [(A + 1) - (A - 1) * c + sq, 2 * ((A - 1) - (A + 1) * c), (A + 1) - (A - 1) * c - sq]
    else:
        raise ValueError(f"band type {typ} is not supported")
    return [x / a[0] for x in b], [x / a[0] for x in a]


def _fixed(x: float) -> list[int]:
    """24-bit fixed point (rounded, saturated) as two int16, high half first."""
    v = max(-2 ** 23, min(2 ** 23 - 1, round(x * 2 ** 23)))
    u = (v << 8) & 0xFFFFFFFF
    return [h - 0x10000 if h >= 0x8000 else h for h in (u >> 16, u & 0xFFFF)]


_GRID: dict = {}


def _grid(fs: float) -> list:
    """z^-1 at every whole Hz from 0 to fs/2: where the library looks for peaks."""
    if fs not in _GRID:
        _GRID[fs] = [cmath.exp(-2j * math.pi * f / fs) for f in range(int(fs) // 2 + 1)]
    return _GRID[fs]


@functools.lru_cache(maxsize=64)
def _plan(bands: tuple, fs: float, master: float):
    """(headroom field, per-band rows of 5 values, closest level to LIMIT among cut decisions).

    Cached: generate() checks a preset and then builds it from the same plans; callers must not
    modify the returned rows."""
    coefs = [biquad(typ, fs, freq, g, q) for typ, freq, g, q in bands]
    resp = [[abs((1 + z * (b[1] / b[0] + b[2] / b[0] * z)) / (1 + z * (a[1] + a[2] * z))) for z in _grid(fs)]
            for b, a in coefs]                               # numerator divided by b0
    total = [1.0] * len(resp[0])
    b0s = 1.0
    for (b, _), r in zip(coefs, resp):
        total = [t * x for t, x in zip(total, r)]
        b0s *= b[0]
    head = min(1.0, LIMIT / (max(total) * b0s)) / HEADROOM
    gain = 10 ** (master / 20) / (32 * max(head, 1 / (2 * HEADROOM)))   # compensates at most 6 dB
    slot = head
    run = [1.0] * len(total)                                 # chain as stored so far
    rows: list = []
    closest = math.inf
    for i, ((b, a), r) in enumerate(zip(coefs, resp)):
        run = [t * x for t, x in zip(run, r)]
        k = head if i == 0 else 1.0
        level = head * max(run)
        if b[0] < 1:
            closest = min(closest, abs(level - LIMIT))
        if b[0] < 1 and level > LIMIT:                       # keep b0 in place
            if i == 0:
                slot = head * b[0]
            else:
                rows[-1][4] = b[0]
            rows.append([b[1] / 2 * k, b[2] * k, a[1] / 2, a[2], 1.0])
            run = [t * b[0] for t in run]
        else:
            gain *= b[0]
            rows.append([b[1] / b[0] / 2 * k, b[2] / b[0] * k, a[1] / 2, a[2], 1.0])
    rows[-1][4] = gain
    return slot, rows, closest


def block(bands: list[tuple[int, float, float, float]], fs: float, master: float = MASTER_DB) -> list[int]:
    """int16 values of one rate block; bands in the order the library receives them."""
    slot, rows, _ = _plan(tuple(bands), fs, master)
    out = [len(bands)] + _fixed(slot)
    for row in rows:
        for v in row:
            out += _fixed(v)
    return out


def ambiguous(bands: list[tuple[int, float, float, float]], master: float = MASTER_DB) -> bool:
    """True if a cut sits so close to the rescale threshold that the library's choice is unknown."""
    ordered = tuple(sorted(bands, key=lambda b: -b[2]))
    return any(_plan(ordered, fs, master)[2] < AMBIGUOUS for _, fs in RATES)


def overflows(bands: list[tuple[int, float, float, float]], master: float = MASTER_DB) -> bool:
    """True if the overall gain does not fit the 24-bit format (only with very large stacked boosts)."""
    ordered = tuple(sorted(bands, key=lambda b: -b[2]))
    return any(_plan(ordered, fs, master)[1][-1][4] >= 1 for _, fs in RATES)


def coefficients(bands: list[tuple[int, float, float, float]], master: float = MASTER_DB) -> bytes:
    """Coefficient record (rate blocks 1, 2, 5, 6) for bands in app order.

    The app hands bands to the library sorted by gain, highest first (stable sort);
    that order is part of the stored record.
    """
    if not bands:
        raise ValueError("no bands")
    ordered = sorted(bands, key=lambda b: -b[2])
    out = struct.pack("<HH", len(RATES), 0)
    for rid, fs in RATES:
        vals = block(ordered, fs, master)
        out += struct.pack("<HH", rid, len(vals)) + struct.pack(f"<{len(vals)}h", *vals)
    return out
