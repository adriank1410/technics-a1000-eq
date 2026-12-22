"""Command line: python3 -m a1000eq <command> ..."""
from __future__ import annotations

import argparse
import sys
import time

from . import device as dev
from . import protocol as p
from . import store
from .generate import GenError, check_sliders, make_parametric, make_preset, parse_band, parse_extra
from .transport import BridgeError, Blocked, Link, Policy, printable


def fail(msg: str) -> None:
    sys.exit(f"error: {msg}")


def describe(coef: bytes, ui: bytes) -> str:
    try:
        bands = p.band_count(coef)
    except ValueError:
        bands = "?"
    sliders = p.sliders_from_ui(ui)
    s = " ".join(f"{l}:{v:+g}" for l, v in zip(p.SLIDER_LABELS, sliders)) if sliders else "custom UI record"
    return f"{bands} bands ({len(coef)} B), app sliders {s}"


def slot_state(mac: str, slot: int, coef: bytes, ui: bytes) -> str:
    orig = store.original_slot(mac, slot)
    w = store.written(mac, slot)
    if orig and (coef, ui) == orig[:2]:
        return "original (as in the backup)"
    if w and (coef, ui) == (w["coef"], w["ui"]):
        return f"written by this tool: {w['what']}"
    if len(coef) == p.COEF_9:
        return "changed in the app (9 bands; any extra or own bands are gone)"
    return "unknown content"


def gate(link: Link, override: bool) -> str:
    fw = dev.firmware(link)
    if fw is None:
        fail("no firmware version reply; refusing to change anything")
    if fw not in dev.VERIFIED_FIRMWARE and not override:
        fail(f"firmware {fw!r} is not verified ({', '.join(sorted(dev.VERIFIED_FIRMWARE))}); "
             "re-run with --unverified-firmware only if you accept the risk")
    return fw


def need_original(mac: str, slot: int):
    orig = store.original_slot(mac, slot)
    if not orig:
        fail(f"no clean backup of the original Custom {slot}: run `probe` first")
    return orig


def need_preset(mac: str, name: str) -> tuple[dict, bytes]:
    """A saved preset and its coefficient record, checked before anything is sent."""
    entry = store.presets(mac).get(name)
    if not entry:
        fail(f"unknown preset {name!r}; see `presets`")
    try:
        coef = store.unb64(entry["coef"])
        p.check_rates(coef)
        check_sliders(entry["sliders"])
        entry["desc"]
    except (KeyError, ValueError, TypeError, GenError):
        fail(f"preset {name!r} is damaged; make it again with `make-preset`")
    return entry, coef


# --- commands -----------------------------------------------------------------

def cmd_probe(a) -> None:
    report = {"mac": a.mac, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "slots": {}}
    with Link(a.mac) as link:
        report["firmware"] = dev.firmware(link)
        report["battery"] = dev.battery(link)
        if report["firmware"] is None or report["battery"] is None:
            fail("no reply to the firmware or battery query; nothing saved, try again")
        report["active_group"] = dev.active_group(link)
        print(f"firmware: {printable(report['firmware'])}  battery: {report['battery']}%  "
              f"active preset index: {report['active_group']}")
        for slot in p.SLOT_KEYS:
            coef, ui, same = dev.read_slot_twice(link, slot)
            report["slots"][str(slot)] = {"coef": store.b64(coef), "ui": store.b64(ui),
                                          "double_read_identical": same}
            active = " (active)" if p.GROUP_INDEX[slot] == report["active_group"] else ""
            print(f"Custom {slot}{active}: {describe(coef, ui)}; double read identical: {same}")
            try:
                p.check_rates(coef)
            except ValueError:
                report["slots"][str(slot)]["malformed"] = True           # so on the headset: the file is fine
            w = store.written(a.mac, slot)
            if w and (coef, ui) == (w["coef"], w["ui"]):
                report["slots"][str(slot)]["written_by_tool"] = True      # never to pass for an original
            try:
                if store.original_slot(a.mac, slot) or w:
                    print(f"   state: {slot_state(a.mac, slot, coef, ui)}")
            except store.StoreError as e:
                print(f"   state unknown: {e}")
    path = store.save_backup(a.mac, report)
    print(f"saved: {path}\nNothing was written to the headphones.")


def cmd_check(a) -> None:
    with Link(a.mac) as link:
        coef, ui = dev.read_slot(link, a.slot)
    print(f"Custom {a.slot}: {describe(coef, ui)}")
    print(f"state: {slot_state(a.mac, a.slot, coef, ui)}")


def cmd_write(a) -> None:
    entry, coef = need_preset(a.mac, a.preset)
    orig_coef, orig_ui, _ = need_original(a.mac, a.slot)
    order = [r for r, _ in p.coef_rates(orig_coef)]
    new_coef = p.reorder_rates(coef, order)
    if p.band_count(new_coef) > p.MAX_SLOT_BANDS:
        fail(f"{a.preset} has {p.band_count(new_coef)} bands; the firmware may take up to 15, but "
             f"only records of up to {p.MAX_SLOT_BANDS} bands can be read back to verify them, so this "
             f"tool does not store larger ones. Try it with `live` instead")
    new_ui = p.build_ui(p.slider_bands(entry["sliders"]))
    policy = Policy(write_slot=a.slot, select_index=p.GROUP_INDEX[a.slot] if a.select else None)
    with Link(a.mac, policy) as link:
        gate(link, a.unverified_firmware)
        coef, ui = dev.read_slot(link, a.slot)
        state = slot_state(a.mac, a.slot, coef, ui)
        if not (state.startswith("original") or state.startswith("written by this tool")):
            fail(f"Custom {a.slot} is {state}; run `restore --slot {a.slot}` first")
        try:
            dev.write_slot(link, a.slot, new_coef, new_ui)
        except BaseException as e:
            print(f"write failed ({e}); putting the previous Custom {a.slot} back")
            try:
                dev.write_slot(link, a.slot, coef, ui)
                print("previous content restored")
            except BaseException as e2:
                print(f"RESTORE FAILED ({e2}): run `restore --slot {a.slot}`")
            raise
        store.set_written(a.mac, a.slot, f"{a.preset}: {entry['desc']}", new_coef, new_ui)
        print(f"Custom {a.slot} written and verified: {a.preset} ({entry['desc']})")
        if a.select:
            dev.select_group(link, p.GROUP_INDEX[a.slot])
            index = dev.active_group(link)
            if index != p.GROUP_INDEX[a.slot]:
                fail(f"the headset still reports preset index {index}; try `select --slot {a.slot}`")
            print(f"Custom {a.slot} is now active (index {index})")
    print("In the app only switch presets: moving a slider rewrites the slot with the app's own bands.")


def cmd_restore(a) -> None:
    orig_coef, orig_ui, path = need_original(a.mac, a.slot)
    with Link(a.mac, Policy(write_slot=a.slot)) as link:
        gate(link, a.unverified_firmware)
        dev.write_slot(link, a.slot, orig_coef, orig_ui)
    store.clear_written(a.mac, a.slot)
    print(f"Custom {a.slot} restored from {path.name} and verified")


def cmd_live(a) -> None:
    _, coef = need_preset(a.mac, a.preset)
    orig = next(filter(None, (store.original_slot(a.mac, slot) for slot in p.SLOT_KEYS)), None)
    if not orig:
        fail("no clean backup of an app-made slot: run `probe` first")
    coef = p.reorder_rates(coef, [r for r, _ in p.coef_rates(orig[0])])
    with Link(a.mac, Policy(realtime=True)) as link:
        gate(link, a.unverified_firmware)
        dev.realtime(link, coef)
    print(f"playing {a.preset} as a temporary EQ; switching presets or power-cycling undoes it")


def cmd_select(a) -> None:
    index = p.GROUP_INDEX[a.slot]
    with Link(a.mac, Policy(select_index=index)) as link:
        gate(link, a.unverified_firmware)
        old = dev.active_group(link)
        if old == index:
            print(f"Custom {a.slot} is already active")
            return
        dev.select_group(link, index)
        new = dev.active_group(link)
    print(f"active preset index {old} -> {new} (Custom {a.slot})")
    if new != index:
        fail("read-back does not show the selected preset")


def preset_text(e: dict) -> str:
    if e.get("bands"):
        bands = "\n   ".join(f"{t} {f:g} Hz {g:+g} dB Q{q:g}" for t, f, g, q in e["bands"])
        return f"{e['desc']}\n   own bands (app sliders at 0):\n   {bands}"
    extra = ", ".join(f"{f:g} Hz {g:+g} dB Q{q:g}" for f, g, q in e["extra"]) or "none"
    sl = " ".join(f"{l}:{v:+g}" for l, v in zip(p.SLIDER_LABELS, e["sliders"]))
    return f"{e['desc']}\n   sliders {sl}\n   extra bands: {extra}"


def cmd_presets(a) -> None:
    data = store.presets(a.mac)
    if not data:
        print("no presets yet: see `make-preset`")
    for name, e in data.items():
        try:
            print(f"{name}: {preset_text(e)}")
        except (KeyError, TypeError, ValueError):
            print(f"{name}: damaged; make it again with `make-preset`")


def cmd_make_preset(a) -> None:
    if a.band:
        if a.set or a.extra:
            fail("--band replaces the app's sliders; it cannot be combined with --set or --extra")
        bands = [parse_band(x) for x in a.band]
        entry = make_parametric(a.mac, a.name, bands, a.desc or a.name)
        print(f"preset {a.name} saved: {len(bands)} own band{'s' if len(bands) != 1 else ''}, app sliders at 0 "
              f"(self-test matched Custom {entry['self_test_slots']} byte for byte)")
        return
    try:
        if a.sliders is not None:
            sliders = [float(x) for x in a.sliders.replace(",", " ").split()]
        else:
            orig = need_original(a.mac, a.base_slot)
            sliders = p.sliders_from_ui(orig[1])
        check_sliders(sliders)
        for item in a.set or []:
            label, _, value = item.partition("=")
            if label not in p.SLIDER_LABELS:
                fail(f"--set expects one of {', '.join(p.SLIDER_LABELS)}=GAIN")
            sliders[p.SLIDER_LABELS.index(label)] = float(value)
    except ValueError:
        fail("slider values must be numbers, e.g. --set 12k=-6")
    extras = [parse_extra(x) for x in a.extra or []]
    check_sliders(sliders)
    entry = make_preset(a.mac, a.name, sliders, extras, a.desc or a.name)
    print(f"preset {a.name} saved (self-test matched Custom {entry['self_test_slots']} byte for byte)")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="a1000eq", description="EQ slots of the Technics EAH-A1000 on macOS")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def with_mac(name, help_):
        sp = sub.add_parser(name, help=help_)
        sp.add_argument("mac", help="headset address, AA:BB:CC:DD:EE:FF")
        return sp

    def writes(sp):
        sp.add_argument("--unverified-firmware", action="store_true",
                        help="allow firmware other than the verified version")

    with_mac("probe", "read firmware, battery and all slots; save a backup (read-only)")
    sp = with_mac("check", "show what a slot holds (read-only)")
    sp.add_argument("--slot", type=int, choices=[1, 2, 3], required=True)
    sp = with_mac("write", "store a preset in Custom 1 or 2")
    sp.add_argument("--slot", type=int, choices=[1, 2], required=True)
    sp.add_argument("--preset", required=True)
    sp.add_argument("--select", action="store_true", help="also make the slot active")
    writes(sp)
    sp = with_mac("restore", "put the original app-made slot back")
    sp.add_argument("--slot", type=int, choices=[1, 2], required=True)
    writes(sp)
    sp = with_mac("live", "play a preset as a temporary EQ (lost on power-off)")
    sp.add_argument("--preset", required=True)
    writes(sp)
    sp = with_mac("select", "make Custom 1, 2 or 3 the active preset")
    sp.add_argument("--slot", type=int, choices=[1, 2, 3], required=True)
    writes(sp)
    with_mac("presets", "list the presets made for this headset")
    sp = with_mac("make-preset", "generate a preset")
    sp.add_argument("name")
    src = sp.add_mutually_exclusive_group(required=True)
    src.add_argument("--base-slot", type=int, choices=[1, 2, 3], help="start from this slot's original sliders")
    src.add_argument("--sliders", help="8 values: 110 250 500 1k 2.5k 4k 8k 12k")
    src.add_argument("--band", action="append", metavar="TYPE:FREQ:GAIN:Q",
                     help="own band instead of the app's sliders (up to 11 to store, 15 with live), "
                          "TYPE peaking, low_shelf or high_shelf, e.g. peaking:6250:-3:3")
    sp.add_argument("--set", action="append", metavar="LABEL=GAIN", help="change one slider, e.g. 12k=-6")
    sp.add_argument("--extra", action="append", metavar="FREQ:GAIN:Q", help="extra peaking band (up to 2 to store, 6 with live), e.g. 6250:-3:3")
    sp.add_argument("--desc")

    a = ap.parse_args(argv)
    if hasattr(a, "mac"):
        try:
            a.mac = store.normalize_mac(a.mac)
        except ValueError as e:
            fail(str(e))
    handler = {"probe": cmd_probe, "check": cmd_check, "write": cmd_write, "restore": cmd_restore,
               "live": cmd_live, "select": cmd_select, "presets": cmd_presets,
               "make-preset": cmd_make_preset}[a.cmd]
    try:
        handler(a)
    except (BridgeError, Blocked, dev.DeviceError, store.StoreError, GenError) as e:
        fail(str(e))


if __name__ == "__main__":
    main()
