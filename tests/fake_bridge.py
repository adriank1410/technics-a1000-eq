"""Stand-in for bridge/rfcomm_bridge: a simulated headset driven by a JSON state file.

State file (path in FAKE_STATE): firmware, battery, group, slots {"1": {"coef", "ui"}},
optional "fail_connect", "reject_writes", "ignore_select", "no_version"; every received frame is
appended to "log" as hex.
"""
import base64
import json
import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from a1000eq import protocol as p  # noqa: E402

STATE = os.environ["FAKE_STATE"]
KEYS = {k: (slot, i) for slot, pair in p.SLOT_KEYS.items() for i, k in enumerate(pair)}


def load():
    with open(STATE) as f:
        return json.load(f)


def save(s):
    with open(STATE, "w") as f:
        json.dump(s, f)


def reply(kind, race_id, body):
    sys.stdout.buffer.write(struct.pack("<BBHH", 0x05, kind, len(body) + 2, race_id) + body)
    sys.stdout.buffer.flush()


def handle(frame):
    s = load()
    s.setdefault("log", []).append(frame.hex())
    rid, body = frame[4] | (frame[5] << 8), frame[6:]
    if rid == p.VERSION:
        if not s.get("no_version"):
            reply(p.RESPONSE, rid, b"\x00")
            fw = s["firmware"].encode()
            reply(p.INDICATION, rid, b"\x00\x00" + bytes([len(fw)]) + fw)
    elif rid == p.BATTERY:
        reply(p.RESPONSE, rid, b"\x00")
        reply(p.INDICATION, rid, b"\x00\x00" + bytes([s["battery"]]))
    elif rid == p.PEQ_ACTIVE:
        reply(p.RESPONSE, rid, b"\x00\x00\x00" + bytes([s["group"]]))
    elif rid == p.PEQ_SELECT:
        if not s.get("ignore_select"):
            s["group"] = body[2]
        reply(p.RESPONSE, rid, b"\x00")
    elif rid == p.NV_READ:
        slot, i = KEYS[body[0] | (body[1] << 8)]
        val = base64.b64decode(s["slots"][str(slot)]["coef" if i == 0 else "ui"])
        reply(p.RESPONSE, rid, struct.pack("<H", len(val)) + val)
    elif rid == p.NV_WRITE:
        if s.get("reject_writes"):
            reply(p.RESPONSE, rid, b"\x01")
        else:
            slot, i = KEYS[body[0] | (body[1] << 8)]
            s["slots"][str(slot)]["coef" if i == 0 else "ui"] = base64.b64encode(body[2:]).decode()
            reply(p.RESPONSE, rid, b"\x00")
    elif rid == p.PEQ_REALTIME:
        s["realtime"] = body.hex()
        reply(p.RESPONSE, rid, b"\x00")
    save(s)


def main():
    s = load()
    if s.get("fail_connect"):
        print("connect failed: 0xe00002bc channel=21", file=sys.stderr, flush=True)
        sys.exit(5)
    print("connected: Fake rfcomm=21 mtu=667", file=sys.stderr, flush=True)
    buf = bytearray()
    while True:
        chunk = os.read(0, 4096)
        if not chunk:
            return
        buf += chunk
        while len(buf) >= 4 and len(buf) >= 4 + (buf[2] | (buf[3] << 8)):
            n = 4 + (buf[2] | (buf[3] << 8))
            handle(bytes(buf[:n]))
            del buf[:n]


main()
