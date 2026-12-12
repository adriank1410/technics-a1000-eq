"""Stand-in for technics-rev tools/peq_gen.py (same arguments, deterministic output)."""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from helpers import fake_coef  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--lib")
ap.add_argument("--out")
ap.add_argument("--bands")
a = ap.parse_args()
bands = json.loads(a.bands)
if os.environ.get("FAKE_GEN_SKEW"):
    bands = bands[::-1]          # simulate a generator that does not match the headset
with open(a.out, "wb") as f:
    f.write(b"\x00" + fake_coef(bands))
