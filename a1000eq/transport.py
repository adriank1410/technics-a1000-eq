"""RFCOMM link through the Swift bridge, with an allowlist on every outgoing frame."""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import protocol as p

SPP_UUID = "00000000-0000-0000-0099-AABBCCDDEEFF"
DEFAULT_BRIDGE = Path(__file__).resolve().parent.parent / "bridge" / "rfcomm_bridge"


SLOT_SIZES = {p.coef_size(n) for n in range(9, p.MAX_SLOT_BANDS + 1)}
LIVE_SIZES = {p.coef_size(n) for n in range(9, p.MAX_LIVE_BANDS + 1)}


def printable(text: str) -> str:
    """Text from the headset with control characters replaced, so it cannot drive the terminal."""
    return "".join(c if c.isprintable() else "?" for c in text)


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
                ok = (key == coef_key and n in SLOT_SIZES) or (key == ui_key and n == p.UI_9)
        elif rid == p.PEQ_REALTIME:
            ok = self.realtime and len(body) - 1 in LIVE_SIZES and body[0] == 0
        elif rid == p.PEQ_SELECT:
            ok = self.select_index is not None and body == bytes([0, 0, self.select_index])
        else:
            ok = False
        if not ok:
            raise Blocked(f"RACE {rid} with {len(body)} payload bytes is not allowed here")


class BridgeError(RuntimeError):
    pass


class Link:
    """A running bridge process: frames go to its stdin, replies come from its stdout,
    its log lines from stderr. A pump thread turns stdout bytes into frames on a queue."""

    _EOF = None                                    # queue marker: the bridge has gone

    def __init__(self, mac: str, policy: Policy | None = None, bridge: str | None = None,
                 verbose: bool = True):
        self.mac = mac
        self.policy = policy or Policy()
        self.bridge = bridge or os.environ.get("A1000EQ_BRIDGE") or str(DEFAULT_BRIDGE)
        self.verbose = verbose
        self._bridge_proc: subprocess.Popen | None = None
        self._frames: queue.Queue = queue.Queue()
        self._ready = threading.Event()

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *exc):
        self.close()

    # -- process --
    def open(self, timeout: float = 25.0) -> None:
        if self.bridge.endswith(".py"):
            argv = [sys.executable, self.bridge]
        elif os.path.exists(self.bridge):
            argv = [self.bridge]
        else:
            raise BridgeError(f"{self.bridge} not found: build it first (see README)")
        self._bridge_proc = proc = subprocess.Popen(
            argv + ["bridge", self.mac, SPP_UUID],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        for target in (self._pump_frames, self._pump_log):
            threading.Thread(target=target, daemon=True).start()
        try:
            give_up = time.monotonic() + timeout
            while not self._ready.wait(0.1):
                code = proc.poll()
                if code is not None or time.monotonic() > give_up:
                    hint = " (exit 134: allow Bluetooth for your terminal app)" if code in (134, -6) else ""
                    raise BridgeError(f"bridge did not connect{hint}; see [bridge] lines above")
            self.drain(0.5)
        except BaseException:                          # __exit__ does not run if __enter__ fails
            self.close()
            raise

    def close(self) -> None:
        proc = self._bridge_proc
        if proc is None:
            return
        if proc.poll() is None:
            try:
                proc.stdin.close()                 # the bridge exits when its input ends
                proc.wait(timeout=2)
            except Exception:
                proc.kill()
                proc.wait(timeout=2)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                stream.close()
            except Exception:
                pass
        self._frames.put(self._EOF)

    def _pump_frames(self) -> None:
        pending = bytearray()
        out = self._bridge_proc.stdout
        try:
            for chunk in iter(lambda: out.read(65536), b""):     # unbuffered: returns what is there
                pending += chunk
                frame = p.take(pending)
                while frame is not None:
                    self._frames.put(frame)
                    frame = p.take(pending)
        except (OSError, ValueError):
            pass
        self._frames.put(self._EOF)

    def _pump_log(self) -> None:
        try:
            for raw_line in self._bridge_proc.stderr:
                line = raw_line.decode("utf-8", "replace").rstrip()
                if line.startswith("connected:"):
                    self._ready.set()
                if line and self.verbose:
                    print(f"[bridge] {printable(line)}", file=sys.stderr, flush=True)
        except (OSError, ValueError):                  # close() may close the pipe during a read
            pass

    # -- frames --
    def send(self, frame: bytes) -> None:
        self.policy.check(frame)                      # raises before anything is written
        try:
            self._bridge_proc.stdin.write(frame)
            self._bridge_proc.stdin.flush()
        except (BrokenPipeError, OSError) as e:
            raise BridgeError(f"bridge closed: {e}") from e

    def read(self, timeout: float) -> p.Frame:
        try:
            frame = self._frames.get(timeout=max(0.0, timeout))
        except queue.Empty:
            raise TimeoutError from None
        if frame is self._EOF:
            self._frames.put(self._EOF)               # keep the marker for later readers
            raise BridgeError("bridge closed")
        return frame

    def _discard_queued(self) -> None:
        while True:
            try:
                frame = self._frames.get_nowait()
            except queue.Empty:
                return
            if frame is self._EOF:
                self._frames.put(self._EOF)
                return

    def drain(self, seconds: float) -> None:
        """Read and drop whatever arrives during `seconds`."""
        stop = time.monotonic() + seconds
        while (left := stop - time.monotonic()) > 0:
            try:
                self.read(left)
            except TimeoutError:
                return

    def request(self, race_id: int, payload: bytes = b"", timeout: float = 6.0,
                want_indication: bool = False, ack_only: bool = False) -> list[p.Frame]:
        """Send one command; collect replies with the same id until an indication
        (or, when no indication is expected, until a reply carrying data, or with
        ack_only until the first plain response)."""
        self._discard_queued()                        # late replies to earlier requests
        self.send(p.build(race_id, payload))
        stop = time.monotonic() + timeout
        replies: list[p.Frame] = []
        while (left := stop - time.monotonic()) > 0:
            try:
                frame = self.read(left)
            except TimeoutError:
                break
            if frame.race_id == race_id:
                replies.append(frame)
                if (frame.kind == p.INDICATION or (ack_only and frame.kind == p.RESPONSE)
                        or (not want_indication and len(frame.body) > 1)):
                    break
        return replies
