"""Per-user data: probe backups, presets and what this tool last wrote, keyed by headset address."""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import time
from pathlib import Path

from . import protocol as p

MAC_RE = re.compile(r"[0-9A-Fa-f]{2}([:-][0-9A-Fa-f]{2}){5}")


class StoreError(RuntimeError):
    """A file of ours is damaged."""


def normalize_mac(mac: str) -> str:
    if not MAC_RE.fullmatch(mac):
        raise ValueError(f"not a Bluetooth address: {mac!r} (expected AA:BB:CC:DD:EE:FF)")
    return mac.upper().replace("-", ":")


def home() -> Path:
    env = os.environ.get("A1000EQ_HOME")
    return Path(env) if env else Path.home() / "Library" / "Application Support" / "a1000-eq"


def device_dir(mac: str) -> Path:
    return home() / normalize_mac(mac).replace(":", "")


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    tmp.replace(path)


def b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def unb64(s: str) -> bytes:
    return base64.b64decode(s)


# --- backups ----------------------------------------------------------------

def save_backup(mac: str, report: dict) -> Path:
    stamp = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
    path = device_dir(mac) / "backups" / f"probe_{stamp}.json"
    n = 1
    while path.exists():
        path = path.with_name(f"probe_{stamp}_{n}.json")
        n += 1
    _write_json(path, report)
    return path


def backups(mac: str) -> list[Path]:
    return sorted((device_dir(mac) / "backups").glob("probe_*.json"))


def original_slot(mac: str, slot: int) -> tuple[bytes, bytes, Path] | None:
    """Oldest clean app-made (9-band, 764/167 bytes, double-read identical) copy of a slot.

    A damaged file stops the search: a later backup may hold a preset this tool wrote, which must not
    pass for the original."""
    want = normalize_mac(mac)
    for path in backups(mac):
        try:
            d = json.loads(path.read_text())
            if d["mac"] != want:
                continue
            s = d["slots"][str(slot)]
            if not s["double_read_identical"] or s.get("written_by_tool") or s.get("malformed"):
                continue
            coef, ui = unb64(s["coef"]), unb64(s["ui"])
            sliders = p.sliders_from_ui(ui)
            if (len(coef) == p.COEF_9 and len(ui) == p.UI_9 and sliders is not None
                    and p.build_ui(p.slider_bands(sliders)) == ui):    # this tool rebuilds it byte for byte
                p.check_rates(coef)
                return coef, ui, path
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            raise StoreError(f"backup {path} is damaged or unreadable, and it may hold the original Custom {slot}. "
                             "Repair it if you can. To go on without it, move it away but keep it: it may hold "
                             "the other originals too, and a later backup may not hold the original") from e
    return None


# --- written records ----------------------------------------------------------

def written(mac: str, slot: int) -> dict | None:
    path = device_dir(mac) / "written" / f"slot{slot}.json"
    if not path.exists():
        return None
    try:
        d = json.loads(path.read_text())
        return {"what": d["what"], "coef": unb64(d["coef"]), "ui": unb64(d["ui"])}
    except (OSError, ValueError, KeyError, TypeError):
        # Only a label for what the slot holds: without it `write` asks for `restore`, which clears it.
        print(f"warning: ignoring the damaged file {path}", file=sys.stderr)
        return None


def set_written(mac: str, slot: int, what: str, coef: bytes, ui: bytes) -> None:
    _write_json(device_dir(mac) / "written" / f"slot{slot}.json",
                {"what": what, "coef": b64(coef), "ui": b64(ui), "time": time.strftime("%Y-%m-%d %H:%M:%S")})


def clear_written(mac: str, slot: int) -> None:
    (device_dir(mac) / "written" / f"slot{slot}.json").unlink(missing_ok=True)


# --- presets ------------------------------------------------------------------

def presets_path(mac: str) -> Path:
    """Presets are per headset: the generator self-test that vouches for them ran on that headset."""
    return device_dir(mac) / "presets.json"


def presets(mac: str) -> dict:
    path = presets_path(mac)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict) or not all(isinstance(e, dict) for e in data.values()):
        raise StoreError(f"{path} is damaged or unreadable; repair it, or move it away and make the presets again")
    return data


def save_preset(mac: str, name: str, entry: dict) -> None:
    data = presets(mac)
    data[name] = entry
    _write_json(presets_path(mac), data)
