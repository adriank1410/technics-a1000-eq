"""RACE framing and the EQ data formats used by the Technics EAH-A1000.

Independent implementation written from observed traffic and the format notes
published in feiudfyg/technics-rev (see README, Credits).
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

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
UI_9 = 167                          # 9-band UI record size (what the app shows)

# The app's 8 sliders drive 9 fixed bands: (type, freq, Q); band 0 follows slider 0 at -0.5x.
PEAKING, LOW_SHELF, HIGH_SHELF = 2, 3, 4
TYPE_NAMES = {0: "lpf", 1: "hpf", PEAKING: "peaking", LOW_SHELF: "low_shelf", HIGH_SHELF: "high_shelf"}
SLIDER_BANDS = [(PEAKING, 20, 1.0), (LOW_SHELF, 110, 1.0), (PEAKING, 250, 3.0), (PEAKING, 500, 3.0),
                (PEAKING, 1000, 3.0), (PEAKING, 2500, 3.5), (PEAKING, 4000, 3.5), (PEAKING, 8000, 3.5),
                (PEAKING, 12000, 3.5)]
SLIDER_LABELS = ["110", "250", "500", "1k", "2.5k", "4k", "8k", "12k"]


def build(race_id: int, payload: bytes = b"") -> bytes:
    payload = bytes(payload)
    return struct.pack("<BBHH", HEAD, CMD, len(payload) + 2, race_id) + payload


@dataclass
class Frame:
    raw: bytes

    @property
    def kind(self) -> int:
        return self.raw[1]

    @property
    def race_id(self) -> int:
        return self.raw[4] | (self.raw[5] << 8)

    @property
    def status(self) -> int | None:
        return self.raw[6] if self.kind in (RESPONSE, INDICATION) and len(self.raw) > 6 else None


def take(buf: bytearray) -> Frame | None:
    """Remove and return the first complete frame in buf (junk before it is dropped)."""
    while buf:
        while buf and buf[0] not in HEADS:
            del buf[0]
        if len(buf) < 4:
            return None
        length = buf[2] | (buf[3] << 8)
        if not 2 <= length <= 8192:
            del buf[0]
            continue
        if len(buf) < 4 + length:
            return None
        raw = bytes(buf[:4 + length])
        del buf[:4 + length]
        return Frame(raw)
    return None


# --- EQ records -------------------------------------------------------------

def slider_bands(sliders: list[float]) -> list[tuple[int, float, float, float]]:
    """Map the app's 8 slider gains to its 9 bands: (type, freq, gain, q)."""
    if len(sliders) != 8:
        raise ValueError("expected 8 slider values")
    gains = [-0.5 * sliders[0]] + list(sliders)
    return [(t, f, g, q) for (t, f, q), g in zip(SLIDER_BANDS, gains)]


def build_ui(bands: list[tuple[int, float, float, float]]) -> bytes:
    """UI record: 5 header bytes, then per band enable, type and four int32 values x100."""
    out = bytearray(5)
    for typ, freq, gain, q in bands:
        bw = freq / q if q else freq
        out += bytes([1, typ]) + struct.pack("<iiii", int(freq * 100), int(gain * 100),
                                             int(bw * 100), int(q * 100))
    return bytes(out)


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
    """List (rate id, coefficient count) of a coefficient record; raises on bad structure."""
    count = coef[0] | (coef[1] << 8)
    off, rates = 4, []
    for _ in range(count):
        rid, n = struct.unpack_from("<HH", coef, off)
        rates.append((rid, n))
        off += 4 + 2 * n
    if off != len(coef):
        raise ValueError("coefficient record has trailing or missing bytes")
    return rates


def reorder_rates(coef: bytes, order: list[int]) -> bytes:
    """Re-pack a coefficient record so its rate blocks follow `order`."""
    count = coef[0] | (coef[1] << 8)
    off, blocks = 4, {}
    for _ in range(count):
        rid, n = struct.unpack_from("<HH", coef, off)
        blocks[rid] = coef[off:off + 4 + 2 * n]
        off += 4 + 2 * n
    if sorted(blocks) != sorted(order):
        raise ValueError("rate ids differ")
    return coef[:4] + b"".join(blocks[r] for r in order)


def band_count(coef: bytes) -> int:
    """Bands per rate block: count = 10 * bands + 3."""
    rates = coef_rates(coef)
    n = rates[0][1]
    if (n - 3) % 10 or any(c != n for _, c in rates):
        raise ValueError("unexpected coefficient count")
    return (n - 3) // 10
