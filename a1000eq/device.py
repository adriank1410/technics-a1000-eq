"""Headset operations on top of a Link."""
from __future__ import annotations

import struct

from . import protocol as p
from .transport import Link

# Firmware this tool was verified against (version string from RACE 7175).
VERIFIED_FIRMWARE = {"JPC1ZB 1.020"}


class DeviceError(RuntimeError):
    pass


def _describe(f: p.Frame) -> str:
    return f"status {f.status}, body {f.body.hex()}"


def firmware(link: Link) -> str | None:
    for f in link.request(p.VERSION, b"\x00", want_indication=True):
        if f.kind == p.INDICATION and len(f.body) >= 3:
            size = f.body[2]                       # body: status, 0, length, ASCII version
            return f.body[3:3 + size].decode("ascii", "replace")
    return None


def battery(link: Link) -> int | None:
    for f in link.request(p.BATTERY, b"\x00", want_indication=True):
        if f.kind == p.INDICATION and len(f.body) >= 3:
            return f.body[2]                       # body: status, 0, percent
    return None


def active_group(link: Link) -> int:
    frames = link.request(p.PEQ_ACTIVE, b"\x00\x00")
    if not frames or frames[-1].status != 0 or len(frames[-1].body) < 4:
        raise DeviceError("no valid reply to the active-preset query")
    return frames[-1].body[3]


def select_group(link: Link, index: int) -> None:
    frames = link.request(p.PEQ_SELECT, bytes([0, 0, index]), timeout=4.0, ack_only=True)
    if not frames or frames[-1].status != 0:
        raise DeviceError(f"preset select rejected: {_describe(frames[-1]) if frames else 'no reply'}")


def nv_read(link: Link, key: int) -> bytes:
    for f in link.request(p.NV_READ, key.to_bytes(2, "little") + p.NV_READ_MAX.to_bytes(2, "little")):
        if len(f.body) >= 2:
            (size,) = struct.unpack_from("<H", f.body)    # body: value length, value
            value = f.body[2:2 + size]
            if len(value) == size:
                return value
    # The reply does not echo the key, so never guess: a missing reply stops everything.
    raise DeviceError(f"no reply to NV read {key:#06x}")


def nv_write(link: Link, key: int, value: bytes) -> None:
    frames = link.request(p.NV_WRITE, key.to_bytes(2, "little") + value, timeout=8.0, ack_only=True)
    if not frames or frames[-1].status != 0:
        raise DeviceError(f"NV write {key:#06x} rejected: {_describe(frames[-1]) if frames else 'no reply'}")


def read_slot(link: Link, slot: int) -> tuple[bytes, bytes]:
    coef_key, ui_key = p.SLOT_KEYS[slot]
    return nv_read(link, coef_key), nv_read(link, ui_key)


def read_slot_twice(link: Link, slot: int) -> tuple[bytes, bytes, bool]:
    a = read_slot(link, slot)
    b = read_slot(link, slot)
    return a[0], a[1], a == b


def write_slot(link: Link, slot: int, coef: bytes, ui: bytes) -> None:
    coef_key, ui_key = p.SLOT_KEYS[slot]
    nv_write(link, coef_key, coef)
    nv_write(link, ui_key, ui)
    if read_slot(link, slot) != (coef, ui):
        raise DeviceError("read-back after write does not match")


def realtime(link: Link, coef: bytes) -> None:
    frames = link.request(p.PEQ_REALTIME, b"\x00" + coef, timeout=8.0, ack_only=True)
    if not frames or frames[-1].status != 0:
        raise DeviceError(f"realtime EQ rejected: {_describe(frames[-1]) if frames else 'no reply'}")
