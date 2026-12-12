"""RFCOMM link through the Swift bridge, with an allowlist on every outgoing frame."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import protocol as p

SPP_UUID = "00000000-0000-0000-0099-AABBCCDDEEFF"
DEFAULT_BRIDGE = Path(__file__).resolve().parent.parent / "bridge" / "rfcomm_bridge"


class Blocked(PermissionError):
    """A frame was refused by the allowlist before anything was sent."""


@dataclass
class Policy:
    """What may be sent. Reads of the three slots are always allowed; writes only when granted."""
    write_slot: int | None = None          # NV write to this slot (1 or 2) allowed
    realtime: bool = False                 # volatile realtime EQ allowed
    select_index: int | None = None        # PEQ group index that may be selected

    def check(self, frame: bytes) -> None:
        if len(frame) < 6 or frame[0] != p.HEAD or frame[1] != p.CMD:
            raise Blocked("unexpected frame header")
        if len(frame) != 4 + (frame[2] | (frame[3] << 8)):
            raise Blocked("length field mismatch")
        rid, body = frame[4] | (frame[5] << 8), frame[6:]
        read_keys = {k for pair in p.SLOT_KEYS.values() for k in pair}
        if rid in (p.VERSION, p.BATTERY):
            ok = body == b"\x00"
        elif rid == p.PEQ_ACTIVE:
            ok = body == b"\x00\x00"
        elif rid == p.NV_READ:
            ok = len(body) == 4 and (body[0] | (body[1] << 8)) in read_keys
        elif rid == p.NV_WRITE:
            ok = False
            if self.write_slot in (1, 2) and len(body) > 2:
                key, n = body[0] | (body[1] << 8), len(body) - 2
                coef_key, ui_key = p.SLOT_KEYS[self.write_slot]
                ok = (key == coef_key and n in (p.COEF_9, p.COEF_10)) or (key == ui_key and n == p.UI_9)
        elif rid == p.PEQ_REALTIME:
            ok = self.realtime and len(body) in (p.COEF_9 + 1, p.COEF_10 + 1) and body[0] == 0
        elif rid == p.PEQ_SELECT:
            ok = self.select_index is not None and body == bytes([0, 0, self.select_index])
        else:
            ok = False
        if not ok:
            raise Blocked(f"RACE {rid} with {len(body)} payload bytes is not allowed here")


class BridgeError(RuntimeError):
    pass


class Link:
    def __init__(self, mac: str, policy: Policy | None = None, bridge: str | None = None,
                 verbose: bool = True):
        self.mac = mac
        self.policy = policy or Policy()
        self.bridge = bridge or os.environ.get("A1000EQ_BRIDGE") or str(DEFAULT_BRIDGE)
        self.verbose = verbose
        self.proc: subprocess.Popen | None = None
        self.buf = bytearray()
        self.cv = threading.Condition()
        self.closed = False
        self._connected = threading.Event()

    # -- lifecycle --
    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *exc):
        self.close()

    def open(self, timeout: float = 25.0) -> None:
        cmd = [self.bridge, "bridge", self.mac, SPP_UUID]
        if self.bridge.endswith(".py"):
            cmd = [sys.executable] + cmd
        elif not os.path.exists(self.bridge):
            raise BridgeError(f"{self.bridge} not found: build it first (see README)")
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, bufsize=0)
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()
        deadline = time.monotonic() + timeout
        while not self._connected.wait(0.1):
            if self.proc.poll() is not None or time.monotonic() > deadline:
                code = self.proc.poll()
                self.close()
                hint = " (exit 134: allow Bluetooth for your terminal app)" if code in (134, -6) else ""
                raise BridgeError(f"bridge did not connect{hint}; see [bridge] lines above")
        self.drain(0.5)

    def close(self) -> None:
        self.closed = True
        if self.proc:
            if self.proc.poll() is None:
                try:
                    self.proc.stdin.close()
                    self.proc.wait(timeout=2)
                except Exception:
                    self.proc.kill()
                    self.proc.wait(timeout=2)
            for pipe in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
                try:
                    pipe.close()
                except Exception:
                    pass
        with self.cv:
            self.cv.notify_all()

    def _read_stdout(self):
        fd = self.proc.stdout.fileno()
        while True:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            with self.cv:
                self.buf.extend(chunk)
                self.cv.notify_all()
        with self.cv:
            self.closed = True
            self.cv.notify_all()

    def _read_stderr(self):
        for line in iter(self.proc.stderr.readline, b""):
            text = line.decode("utf-8", "replace").rstrip()
            if text.startswith("connected:"):
                self._connected.set()
            if text and self.verbose:
                print(f"[bridge] {text}", file=sys.stderr, flush=True)

    # -- frames --
    def send(self, frame: bytes) -> None:
        self.policy.check(frame)                      # raises before anything is written
        try:
            self.proc.stdin.write(frame)
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError) as e:
            raise BridgeError(f"bridge closed: {e}") from e

    def read(self, timeout: float) -> p.Frame:
        deadline = time.monotonic() + timeout
        with self.cv:
            while True:
                f = p.take(self.buf)
                if f:
                    return f
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError
                if self.closed:
                    raise BridgeError("bridge closed")
                self.cv.wait(min(left, 0.2))

    def drain(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while True:
            try:
                self.read(max(0.02, end - time.monotonic()))
            except TimeoutError:
                return

    def request(self, race_id: int, payload: bytes = b"", timeout: float = 6.0,
                want_indication: bool = False, ack_only: bool = False) -> list[p.Frame]:
        """Send one command; collect replies with the same id until an indication
        (or, when no indication is expected, until a reply carrying data, or with
        ack_only until the first plain response)."""
        with self.cv:                                 # drop late replies to earlier requests
            while p.take(self.buf):
                pass
        self.send(p.build(race_id, payload))
        deadline = time.monotonic() + timeout
        got: list[p.Frame] = []
        while time.monotonic() < deadline:
            try:
                f = self.read(max(0.05, deadline - time.monotonic()))
            except TimeoutError:
                break
            if f.race_id != race_id:
                continue
            got.append(f)
            if (f.kind == p.INDICATION or (ack_only and f.kind == p.RESPONSE)
                    or (not want_indication and len(f.raw) > 7)):
                break
        return got
