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
so that a0 = 1:  b1/b0/2 * k,  b2/b0 * k,  a1/2,  a2,  gain.
k is the headroom 1/1.19 for the first band and 1 for the others. The gain is 1
except in the last band, where it carries 1.19/32 * 10^(master/20) times the
product of every band's b0.

When the combined response peaks above 4 (+12 dB), the library lowers the
headroom further to match the peak. That case is not reproduced here: presets
whose peak comes near it are refused (see `peak` and `MAX_PEAK_DB`).
"""
from __future__ import annotations

import cmath
import math
import struct

from . import protocol as p

RATES = [(1, 44100), (2, 48000), (5, 88200), (6, 96000)]   # rate id, sample rate in Hz
HEADROOM = 1.19
MASTER_DB = -7.5                                            # what the app uses
LIMIT = 4.0                         # response peak above which the library lowers the headroom
MAX_PEAK_DB = 20 * math.log10(LIMIT) - 0.1                  # refuse from here (0.1 dB margin)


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


def _magnitude(coefs, fs: float, freq: float) -> float:
    z = cmath.exp(-2j * math.pi * freq / fs)
    h = 1.0
    for b, a in coefs:
        h *= (b[0] + b[1] * z + b[2] * z * z) / (a[0] + a[1] * z + a[2] * z * z)
    return abs(h)


def peak(bands: list[tuple[int, float, float, float]]) -> float:
    """Highest magnitude of the combined response, over every supported sample rate (dB)."""
    best = 0.0
    for _, fs in RATES:
        coefs = [biquad(*(b[0], fs) + tuple(b[1:])) for b in bands]
        grid = [10 * (fs / 2 / 10) ** (i / 1999) for i in range(2000)]       # log grid, 10 Hz .. fs/2
        mags = [_magnitude(coefs, fs, f) for f in grid]
        i = max(range(len(grid)), key=mags.__getitem__)
        lo, hi = grid[max(i - 1, 0)], grid[min(i + 1, len(grid) - 1)]
        for _ in range(60):                                                   # golden-section refine
            m1, m2 = lo + (hi - lo) * 0.382, lo + (hi - lo) * 0.618
            if _magnitude(coefs, fs, m1) < _magnitude(coefs, fs, m2):
                lo = m1
            else:
                hi = m2
        best = max(best, mags[i], _magnitude(coefs, fs, (lo + hi) / 2),
                   _magnitude(coefs, fs, 0.0))                       # stacked low shelves peak at 0 Hz
    return 20 * math.log10(best)


def _fixed(x: float) -> list[int]:
    """24-bit fixed point (rounded, saturated) as two int16, high half first."""
    v = max(-2 ** 23, min(2 ** 23 - 1, round(x * 2 ** 23)))
    u = (v << 8) & 0xFFFFFFFF
    return [h - 0x10000 if h >= 0x8000 else h for h in (u >> 16, u & 0xFFFF)]


def block(bands: list[tuple[int, float, float, float]], fs: float, master: float = MASTER_DB) -> list[int]:
    """int16 values of one rate block; bands in the order the library receives them."""
    out = [len(bands)] + _fixed(1 / HEADROOM)
    gain = HEADROOM / 32 * 10 ** (master / 20)
    for i, (typ, freq, g, q) in enumerate(bands):
        b, a = biquad(typ, fs, freq, g, q)
        gain *= b[0]
        k = 1 / HEADROOM if i == 0 else 1.0
        for v in (b[1] / b[0] / 2 * k, b[2] / b[0] * k, a[1] / 2, a[2],
                  gain if i == len(bands) - 1 else 1.0):
            out += _fixed(v)
    return out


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
