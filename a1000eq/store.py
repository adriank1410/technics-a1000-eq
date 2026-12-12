"""Per-user data: probe backups, presets and what this tool last wrote, keyed by headset address."""
from __future__ import annotations

import base64
import json
import os
import re
import time
from pathlib import Path

from . import protocol as p

MAC_RE = re.compile(r"^[0-9A-Fa-f]{2}([:-][0-9A-Fa-f]{2}){5}$")


def normalize_mac(mac: str) -> str:
    if not MAC_RE.match(mac):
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
    """Oldest clean app-made (9-band, 764/167 bytes, double-read identical) copy of a slot."""
    want = normalize_mac(mac)
    for path in backups(mac):
        try:
            d = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        s = d.get("slots", {}).get(str(slot))
        if d.get("mac") != want or not s or not s.get("double_read_identical"):
            continue
        coef, ui = unb64(s["coef"]), unb64(s["ui"])
        sliders = p.sliders_from_ui(ui)
        if (len(coef) == p.COEF_9 and len(ui) == p.UI_9 and sliders is not None
                and p.build_ui(p.slider_bands(sliders)) == ui):    # this tool rebuilds it byte for byte
            return coef, ui, path
    return None


# --- written records ----------------------------------------------------------

def written(mac: str, slot: int) -> dict | None:
    path = device_dir(mac) / "written" / f"slot{slot}.json"
    return json.loads(path.read_text()) if path.exists() else None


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
    return json.loads(path.read_text()) if path.exists() else {}


def save_preset(mac: str, name: str, entry: dict) -> None:
    data = presets(mac)
    data[name] = entry
    _write_json(presets_path(mac), data)
