"""RACE framing and the EQ data formats used by the Technics EAH-A1000.

Independent implementation written from observed traffic and the format notes
published in feiudfyg/technics-rev (see README, Credits).
"""
from __future__ import annotations

import struct
from typing import NamedTuple

# Frame header bytes
HEAD = 0x05
HEADS = (0x05, 0x15, 0x07)          # bytes a reply may start with
CMD = 0x5A                          # command that expects a reply
RESPONSE = 0x5B
INDICATION = 0x5D

# RACE ids
VERSION = 7175
BATTERY = 3286
PEQ_SELECT = 2304
PEQ_ACTIVE = 2305
NV_READ = 2560
NV_WRITE = 2561
PEQ_REALTIME = 3587

# NVDM keys of the three custom EQ slots: (coefficients, UI record)
SLOT_KEYS = {1: (0xE42C, 0xEF00), 2: (0xE42D, 0xEF01), 3: (0xE42E, 0xEF02)}
# PEQ group index of each custom slot (read back on an EAH-A1000, JPC1ZB 1.020)
GROUP_INDEX = {1: 3, 2: 10, 3: 11}

COEF_9, COEF_10 = 764, 844          # coefficient record sizes for 9 / 10 bands
NV_READ_MAX = 1000                  # an NV read returns at most this many value bytes
MAX_SLOT_BANDS = 11                 # largest slot record that can still be read back whole
MAX_LIVE_BANDS = 15                 # largest record the realtime EQ accepts (16 times out)
UI_9 = 167                          # 9-band UI record size (what the app shows)

# The app's 8 sliders drive 9 fixed bands: (type, freq, Q); band 0 follows slider 0 at -0.5x.
PEAKING, LOW_SHELF, HIGH_SHELF = 2, 3, 4
TYPE_NAMES = {0: "lpf", 1: "hpf", PEAKING: "peaking", LOW_SHELF: "low_shelf", HIGH_SHELF: "high_shelf"}
SLIDER_BANDS = [(PEAKING, 20, 1.0), (LOW_SHELF, 110, 1.0), (PEAKING, 250, 3.0), (PEAKING, 500, 3.0),
                (PEAKING, 1000, 3.0), (PEAKING, 2500, 3.5), (PEAKING, 4000, 3.5), (PEAKING, 8000, 3.5),
                (PEAKING, 12000, 3.5)]
SLIDER_LABELS = ["110", "250", "500", "1k", "2.5k", "4k", "8k", "12k"]


_HEADER = struct.Struct("<BBHH")       # start byte, kind, length (id + body), RACE id


def build(race_id: int, payload: bytes = b"") -> bytes:
    """A command frame that asks for a reply."""
    return _HEADER.pack(HEAD, CMD, 2 + len(payload), race_id) + bytes(payload)


class Frame(NamedTuple):
    kind: int           # RESPONSE, INDICATION, ...
    race_id: int
    body: bytes         # everything after the RACE id

    @property
    def status(self) -> int | None:
        """First body byte of a response or indication (0 = OK)."""
        if self.kind in (RESPONSE, INDICATION) and self.body:
            return self.body[0]
        return None


def take(buf: bytearray) -> Frame | None:
    """Remove and return the first complete frame in buf (junk before it is dropped)."""
    while True:
        starts = [k for k in (buf.find(h) for h in HEADS) if k >= 0]
        if not starts:
            buf.clear()
            return None
        del buf[:min(starts)]
        if len(buf) < _HEADER.size:
            return None
        _, kind, length, race_id = _HEADER.unpack_from(buf)
        if length < 2 or length > 8192:            # not a real header: skip this byte
            del buf[:1]
            continue
        end = 4 + length
        if len(buf) < end:
            return None
        body = bytes(buf[_HEADER.size:end])
        del buf[:end]
        return Frame(kind, race_id, body)


# --- EQ records -------------------------------------------------------------

def slider_bands(sliders: list[float]) -> list[tuple[int, float, float, float]]:
    """Map the app's 8 slider gains to its 9 bands: (type, freq, gain, q)."""
    if len(sliders) != 8:
        raise ValueError("expected 8 slider values")
    gains = [-0.5 * sliders[0]] + list(sliders)
    return [(t, f, g, q) for (t, f, q), g in zip(SLIDER_BANDS, gains)]


def build_ui(bands: list[tuple[int, float, float, float]]) -> bytes:
    """UI record: 5 zero header bytes, then 18 bytes per band: enabled, type, and
    frequency, gain, bandwidth (frequency / Q) and Q, each as int32 x100 (truncated)."""
    def x100(v: float) -> int:
        return int(v * 100)
    record = bytes(5)
    for typ, freq, gain, q in bands:
        width = freq / q if q else freq
        record += struct.pack("<BB4i", 1, typ, x100(freq), x100(gain), x100(width), x100(q))
    return record


def parse_ui(blob: bytes) -> list[dict] | None:
    if len(blob) < 5 or (len(blob) - 5) % 18:
        return None
    bands = []
    for i in range(5, len(blob), 18):
        freq, gain, bw, q = struct.unpack_from("<iiii", blob, i + 2)
        bands.append({"enabled": blob[i], "type": blob[i + 1], "freq": freq / 100,
                      "gain": gain / 100, "bw": bw / 100, "q": q / 100})
    return bands


def sliders_from_ui(blob: bytes) -> list[float] | None:
    """Recover the 8 slider values from a 9-band UI record made by the app."""
    bands = parse_ui(blob)
    if not bands or len(bands) != 9:
        return None
    for b, (t, f, q) in zip(bands, SLIDER_BANDS):
        if b["type"] != t or b["freq"] != f or b["q"] != q or not b["enabled"]:
            return None
    sliders = [b["gain"] for b in bands[1:]]
    if bands[0]["gain"] != -0.5 * sliders[0]:
        return None
    return sliders


def coef_rates(coef: bytes) -> list[tuple[int, int]]:
    """List (rate id, coefficient count) of a coefficient record; ValueError on bad structure."""
    if len(coef) < 4:
        raise ValueError("coefficient record is too short")
    count = coef[0] | (coef[1] << 8)
    off, rates = 4, []
    for _ in range(count):
        if off + 4 > len(coef):
            raise ValueError("coefficient record ends early")
        rid, n = struct.unpack_from("<HH", coef, off)
        rates.append((rid, n))
        off += 4 + 2 * n
    if off != len(coef):
        raise ValueError("coefficient record has trailing or missing bytes")
    return rates


def reorder_rates(coef: bytes, order: list[int]) -> bytes:
    """Re-pack a coefficient record so its rate blocks follow `order`."""
    off, blocks = 4, {}
    for rid, n in coef_rates(coef):
        blocks[rid] = coef[off:off + 4 + 2 * n]
        off += 4 + 2 * n
    if sorted(blocks) != sorted(order):
        raise ValueError("rate ids differ")
    return coef[:4] + b"".join(blocks[r] for r in order)


def coef_size(bands: int) -> int:
    """Coefficient record size: 4 header bytes, then 4 rate blocks of 4 + 2 * (10 * bands + 3)."""
    return 44 + 80 * bands


def band_count(coef: bytes) -> int:
    """Bands per rate block: count = 10 * bands + 3."""
    rates = coef_rates(coef)
    if not rates:
        raise ValueError("coefficient record is empty")
    n = rates[0][1]
    if (n - 3) % 10 or any(c != n for _, c in rates):
        raise ValueError("unexpected coefficient count")
    return (n - 3) // 10


def check_rates(coef: bytes) -> None:
    """ValueError unless the record is well-formed and holds the four rate blocks, in any order."""
    band_count(coef)
    if sorted(r for r, _ in coef_rates(coef)) != [1, 2, 5, 6]:
        raise ValueError("rate ids differ")
