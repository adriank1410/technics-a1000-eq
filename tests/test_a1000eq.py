"""Offline tests: run with `python3 -m unittest discover -s tests` from the repository root."""
import base64
import contextlib
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
from helpers import APP_ORDER, HERE, MAC, SLIDERS, Env, app_slot  # noqa: E402

from a1000eq import cli, peq, store  # noqa: E402
from a1000eq import protocol as p  # noqa: E402
from a1000eq.generate import NEUTRAL, GenError, generate, parse_band  # noqa: E402
from a1000eq.transport import Blocked, BridgeError, Link, Policy  # noqa: E402

ROOT = Path(HERE).parent


def run(*argv):
    """Run the CLI; return (exit message or None, stdout)."""
    out = io.StringIO()
    code = None
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        try:
            cli.main(list(argv))
        except SystemExit as e:
            code = e.code
    return code, out.getvalue()


def nv(key, value=b""):
    return p.build(p.NV_WRITE, key.to_bytes(2, "little") + value)


ELEVEN = ["low_shelf:60:4:0.7", "peaking:120:-1.5:1.4", "peaking:300:1:1", "peaking:800:-1:2",
          "peaking:1500:0.5:1.5", "peaking:2800:-2:2", "peaking:4200:1.5:3", "peaking:6250:-3:3",
          "peaking:8500:-1:4", "peaking:11000:-2:3", "high_shelf:14000:-1.5:0.8"]
FIFTEEN = ["low_shelf:40:5:0.6", "peaking:70:1:1", "peaking:110:-1:1.4", "peaking:200:-2:1", "peaking:350:1:1.2",
           "peaking:600:-0.5:2", "peaking:1000:1:1.5", "peaking:1700:-1:2", "peaking:2600:-2.5:2.5",
           "peaking:3500:2:3", "peaking:5000:-1:3", "peaking:6300:-3:4", "peaking:8000:1.5:3",
           "peaking:11000:-2:2", "high_shelf:13000:-3:0.7"]

class PolicyTest(unittest.TestCase):
    def blocked(self, policy, frame):
        try:
            policy.check(frame)
            return False
        except Blocked:
            return True

    def test_reads_allowed_writes_blocked_by_default(self):
        pol = Policy()
        for key in (0xE42C, 0xEF00, 0xE42E, 0xEF02):
            self.assertFalse(self.blocked(pol, p.build(p.NV_READ, key.to_bytes(2, "little") + b"\xe8\x03")))
        self.assertTrue(self.blocked(pol, p.build(p.NV_READ, (0xF233).to_bytes(2, "little") + b"\xe8\x03")))
        self.assertTrue(self.blocked(pol, nv(0xE42C, bytes(764))))
        self.assertTrue(self.blocked(pol, p.build(p.PEQ_REALTIME, bytes(765))))
        self.assertTrue(self.blocked(pol, p.build(p.PEQ_SELECT, b"\x00\x00\x03")))
        for rid in (7176, 1028, 1026, 3284, 2303):          # FOTA, storage, anything else
            self.assertTrue(self.blocked(pol, p.build(rid, b"\x00")))

    def test_write_grant_is_narrow(self):
        pol = Policy(write_slot=1)
        self.assertFalse(self.blocked(pol, nv(0xE42C, bytes(764))))
        self.assertFalse(self.blocked(pol, nv(0xE42C, bytes(844))))
        self.assertFalse(self.blocked(pol, nv(0xEF00, bytes(167))))
        self.assertTrue(self.blocked(pol, nv(0xEF00, bytes(185))))    # 10-band UI record: never
        self.assertTrue(self.blocked(pol, nv(0xE42C, bytes(800))))
        self.assertFalse(self.blocked(pol, nv(0xE42C, bytes(924))))    # 11 bands: still readable
        self.assertTrue(self.blocked(pol, nv(0xE42C, bytes(1004))))    # 12 bands: past the read limit
        self.assertTrue(self.blocked(pol, nv(0xE42D, bytes(764))))    # other slot
        self.assertTrue(self.blocked(pol, nv(0xE42E, bytes(764))))    # Custom 3
        self.assertTrue(self.blocked(Policy(write_slot=3), nv(0xE42E, bytes(764))))

    def test_select_and_realtime(self):
        pol = Policy(select_index=10, realtime=True)
        self.assertFalse(self.blocked(pol, p.build(p.PEQ_SELECT, b"\x00\x00\x0a")))
        self.assertTrue(self.blocked(pol, p.build(p.PEQ_SELECT, b"\x00\x00\x03")))
        self.assertTrue(self.blocked(pol, p.build(p.PEQ_SELECT, b"\x00\x00\x0a\x00")))
        self.assertFalse(self.blocked(pol, p.build(p.PEQ_REALTIME, bytes(845))))
        self.assertTrue(self.blocked(pol, p.build(p.PEQ_REALTIME, b"\x01" + bytes(844))))
        self.assertFalse(self.blocked(pol, p.build(p.PEQ_REALTIME, bytes(1245))))   # 15 bands
        self.assertTrue(self.blocked(pol, p.build(p.PEQ_REALTIME, bytes(1325))))    # 16 bands
        bad = bytearray(p.build(p.PEQ_ACTIVE, b"\x00\x00"))
        bad[2] += 1
        self.assertTrue(self.blocked(pol, bytes(bad)))                 # length mismatch


class ProtocolTest(unittest.TestCase):
    def test_ui_roundtrip_and_sizes(self):
        for sl in SLIDERS.values():
            coef, ui = app_slot(sl)
            self.assertEqual((len(coef), len(ui)), (p.COEF_9, p.UI_9))
            self.assertEqual(p.sliders_from_ui(ui), sl)
            self.assertEqual(p.band_count(coef), 9)

    def test_ui_layout(self):
        ui = p.build_ui([(p.PEAKING, 2500, -3, 3.5)])
        self.assertEqual(ui[:7], bytes([0, 0, 0, 0, 0, 1, 2]))
        self.assertEqual(ui[7:11], (250000).to_bytes(4, "little"))
        self.assertEqual(ui[11:15], (-300).to_bytes(4, "little", signed=True))
        self.assertEqual(ui[15:19], (71428).to_bytes(4, "little"))   # 2500/3.5 truncated
        self.assertEqual(ui[19:23], (350).to_bytes(4, "little"))

    def test_take_skips_junk(self):
        buf = bytearray(b"\x99\x00" + bytes.fromhex("055b0300050900") + b"\x05")
        f = p.take(buf)
        self.assertEqual((f.kind, f.race_id, f.status), (p.RESPONSE, 2309, 0))
        self.assertEqual(bytes(buf), b"\x05")

    def test_reorder(self):
        coef, _ = app_slot(SLIDERS[1])
        gen = p.reorder_rates(coef, [1, 2, 5, 6])
        self.assertEqual(p.reorder_rates(gen, APP_ORDER), coef)

    def test_damaged_record_is_a_value_error(self):
        coef, _ = app_slot(SLIDERS[1])
        for bad in (b"", b"\x04", bytes(4), b"\x04\x00\x00\x00\x01", coef[:-1], coef[:300], coef + b"\x00"):
            with self.assertRaises(ValueError):
                p.band_count(bad)
            with self.assertRaises(ValueError):
                p.reorder_rates(bad, APP_ORDER)


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.env = Env()

    def tearDown(self):
        self.env.close()

    def backup(self, name, mac=MAC, slot_coef=None, same=True):
        coef, ui = app_slot(SLIDERS[1])
        d = {"mac": mac, "slots": {"1": {"coef": store.b64(slot_coef or coef), "ui": store.b64(ui),
                                         "double_read_identical": same}}}
        path = store.device_dir(MAC) / "backups" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(d))

    def test_oldest_clean_backup_for_this_mac(self):
        self.backup("probe_20260101_000000.json", mac="11:22:33:44:55:66")
        self.backup("probe_20260102_000000.json", same=False)
        self.backup("probe_20260103_000000.json", slot_coef=bytes(844))
        self.assertIsNone(store.original_slot(MAC, 1))
        self.backup("probe_20260104_000000.json")
        self.backup("probe_20260105_000000.json")
        self.assertEqual(store.original_slot(MAC, 1)[2].name, "probe_20260104_000000.json")

    def test_mac_validation(self):
        self.assertEqual(store.normalize_mac("aa-bb-cc-dd-ee-ff"), MAC)
        with self.assertRaises(ValueError):
            store.normalize_mac("AA:BB:CC")
        with self.assertRaises(ValueError):
            store.normalize_mac(MAC + "\n")

    def test_damaged_backup_stops_the_search(self):
        """A later backup may hold a preset of ours, so it must not silently stand in for the original."""
        self.backup("probe_20260201_000000.json")
        path = store.device_dir(MAC) / "backups" / "probe_20260101_000000.json"
        coef, ui = (store.b64(x) for x in app_slot(SLIDERS[1]))
        good = {"coef": coef, "ui": ui, "double_read_identical": True}
        wrong_rate = bytearray(app_slot(SLIDERS[1])[0])
        wrong_rate[4] = 9
        for data in ("{broken", "[]", {"mac": MAC, "slots": []}, {"mac": MAC, "slots": {"1": "x"}},
                     {"mac": MAC, "slots": {"1": {"double_read_identical": True}}},
                     {"mac": MAC, "slots": {"1": dict(good, coef="A")}},
                     {"mac": MAC, "slots": {"1": dict(good, coef=store.b64(bytes(p.COEF_9)))}},
                     {"mac": MAC, "slots": {"1": dict(good, coef=store.b64(bytes(wrong_rate)))}}):
            path.write_text(data if isinstance(data, str) else json.dumps(data))
            with self.assertRaisesRegex(store.StoreError, path.name):
                store.original_slot(MAC, 1)
        path.rename(path.with_name("probe_20260301_000000.json"))        # newer than the one used: no matter
        self.assertEqual(store.original_slot(MAC, 1)[2].name, "probe_20260201_000000.json")


class CliTest(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        tenband = bytearray(p.COEF_10)
        tenband[:4] = (4).to_bytes(2, "little") + b"\x00\x00"
        off = 4
        for rid in (1, 2, 5, 6):
            tenband[off:off + 4] = rid.to_bytes(2, "little") + (103).to_bytes(2, "little")
            off += 4 + 206
        store.save_preset(MAC, "t", {"desc": "test", "sliders": SLIDERS[3], "extra": [[6250, -3, 3]],
                                "coef": store.b64(bytes(tenband))})

    def tearDown(self):
        self.env.close()

    def test_probe_saves_backup_and_writes_nothing(self):
        code, out = run("probe", MAC)
        self.assertIsNone(code, out)
        self.assertEqual(len(store.backups(MAC)), 1)
        self.assertNotIn(p.NV_WRITE, self.env.sent_ids())
        self.assertEqual(store.original_slot(MAC, 3)[:2], self.env.slot(3))

    def test_failed_connect_saves_nothing(self):
        self.env.update(fail_connect=True)
        code, _ = run("probe", MAC)
        self.assertIn("did not connect", code)
        self.assertEqual(store.backups(MAC), [])

    def test_probe_without_firmware_reply_saves_nothing(self):
        self.env.update(no_version=True)
        code, _ = run("probe", MAC)
        self.assertIn("nothing saved", code)
        self.assertEqual(store.backups(MAC), [])

    def test_bad_numbers_give_a_message(self):
        for args in (["--set", "8k"], ["--sliders", "1 2 x"], ["--set", "8k=nan"]):
            code, _ = run("make-preset", MAC, "x", *(["--base-slot", "3"] if args[0] == "--set" else []), *args)
            self.assertTrue(isinstance(code, str) and code.startswith("error:"), (args, code))

    def test_write_check_restore_select(self):
        run("probe", MAC)
        before3 = self.env.slot(3)
        code, out = run("write", MAC, "--slot", "2", "--preset", "t", "--select")
        self.assertIsNone(code, out)
        coef, ui = self.env.slot(2)
        self.assertEqual(len(coef), p.COEF_10)
        self.assertEqual([r for r, _ in p.coef_rates(coef)], APP_ORDER)
        self.assertEqual(p.sliders_from_ui(ui), SLIDERS[3])
        self.assertEqual(self.env.read()["group"], 10)
        self.assertEqual(self.env.slot(3), before3)
        _, out = run("check", MAC, "--slot", "2")
        self.assertIn("written by this tool", out)
        code, out = run("write", MAC, "--slot", "2", "--preset", "t")       # known state: allowed
        self.assertIsNone(code, out)
        self.assertIsNone(run("restore", MAC, "--slot", "2")[0])
        self.assertEqual(self.env.slot(2), app_slot(SLIDERS[2]))
        self.assertIsNone(store.written(MAC, 2))
        self.assertIsNone(run("select", MAC, "--slot", "1")[0])
        self.assertEqual(self.env.read()["group"], 3)

    def test_live_sends_realtime_only(self):
        run("probe", MAC)
        before = {n: self.env.slot(n) for n in (1, 2, 3)}
        self.env.update(log=[])
        code, out = run("live", MAC, "--preset", "t")
        self.assertIsNone(code, out)
        rt = bytes.fromhex(self.env.read()["realtime"])
        self.assertEqual((rt[0], len(rt)), (0, p.COEF_10 + 1))
        self.assertEqual([r for r, _ in p.coef_rates(rt[1:])], APP_ORDER)
        self.assertNotIn(p.NV_WRITE, self.env.sent_ids())
        self.assertEqual({n: self.env.slot(n) for n in (1, 2, 3)}, before)

    def test_write_refused_when_app_changed_slot(self):
        run("probe", MAC)
        st = self.env.read()
        coef, ui = app_slot([0] * 8)
        st["slots"]["1"] = {"coef": store.b64(coef), "ui": store.b64(ui)}
        self.env.write(st)
        code, _ = run("write", MAC, "--slot", "1", "--preset", "t")
        self.assertIn("restore", code)
        self.assertEqual(self.env.slot(1), (coef, ui))

    def test_firmware_gate(self):
        run("probe", MAC)
        self.env.update(firmware="JPC1ZB 1.030", log=[])
        code, _ = run("write", MAC, "--slot", "1", "--preset", "t")
        self.assertIn("not verified", code)
        self.assertNotIn(p.NV_WRITE, self.env.sent_ids())
        self.assertIsNone(run("write", MAC, "--slot", "1", "--preset", "t", "--unverified-firmware")[0])
        self.env.update(no_version=True, log=[])
        code, _ = run("select", MAC, "--slot", "2", "--unverified-firmware")
        self.assertIn("no firmware version reply", code)
        self.assertNotIn(p.PEQ_SELECT, self.env.sent_ids())

    def test_rejected_write_restores_previous(self):
        run("probe", MAC)
        self.env.update(reject_writes=True)
        code, out = run("write", MAC, "--slot", "1", "--preset", "t")
        self.assertIn("rejected", code)
        self.assertEqual(self.env.slot(1), app_slot(SLIDERS[1]))

    def test_write_without_backup_refused(self):
        code, _ = run("write", MAC, "--slot", "1", "--preset", "t")
        self.assertIn("run `probe` first", code)
        self.assertEqual(self.env.read()["log"], [])

    def test_probe_saves_a_backup_despite_a_damaged_slot(self):
        st = self.env.read()
        st["slots"]["3"]["coef"] = store.b64(b"\x04\x00\x00\x00\x01")
        self.env.write(st)
        code, out = run("probe", MAC)
        self.assertIsNone(code, out)
        self.assertIn("Custom 3 (active): ? bands", out)
        self.assertIsNotNone(store.original_slot(MAC, 1))
        self.assertIsNone(store.original_slot(MAC, 3))

    def test_slot_malformed_on_the_headset_does_not_block_the_others(self):
        st = self.env.read()
        good = st["slots"]["1"]["coef"]
        st["slots"]["1"]["coef"] = store.b64(bytes(p.COEF_9))
        self.env.write(st)
        self.assertIsNone(run("probe", MAC)[0])
        self.assertIsNone(store.original_slot(MAC, 1))
        self.assertIsNone(run("make-preset", MAC, "n", "--base-slot", "2")[0])
        st = self.env.read()
        st["slots"]["1"]["coef"] = good                                   # repaired by the app
        self.env.write(st)
        self.assertIsNone(run("probe", MAC)[0])
        self.assertIsNone(run("restore", MAC, "--slot", "1")[0])

    def test_damaged_presets_file_gives_a_message(self):
        run("probe", MAC)
        path = store.presets_path(MAC)
        entry = store.presets(MAC)["t"]
        for text in ("{broken", "[]", '{"t": 1}'):
            path.write_text(text)
            for args in (["presets", MAC], ["live", MAC, "--preset", "t"],
                         ["write", MAC, "--slot", "1", "--preset", "t"]):
                code, _ = run(*args)
                self.assertIn("presets.json", str(code), (text, args))
        for bad in ({"sliders": None}, {"sliders": ["x"] * 8}, {"extra": None}, {"extra": [[1]]}, {"bands": 5},
                    {"bands": [[1]]}):
            path.write_text(json.dumps({"t": dict(entry, **bad), "good": entry}))
            code, out = run("presets", MAC)
            self.assertIsNone(code, bad)
            self.assertIn("t: damaged", out)
            self.assertIn("good: test", out)
        path.write_text(json.dumps({"t": {"desc": "no record"}, "good": entry}))
        self.assertIn("is damaged", run("live", MAC, "--preset", "t")[0])
        for bad in ({"coef": "AAAA"}, {"coef": "A"}, {"coef": None}, {"sliders": ["x"] * 8}, {"sliders": None}):
            path.write_text(json.dumps({"t": dict(entry, **bad)}))
            for args in (["live", MAC, "--preset", "t"], ["write", MAC, "--slot", "1", "--preset", "t"]):
                code, _ = run(*args)
                self.assertIn("is damaged", str(code), (bad, args))
        self.assertNotIn(p.NV_WRITE, self.env.sent_ids())
        self.assertNotIn(p.PEQ_REALTIME, self.env.sent_ids())

    def test_damaged_written_record_is_ignored(self):
        run("probe", MAC)
        run("write", MAC, "--slot", "1", "--preset", "t")
        path = store.device_dir(MAC) / "written" / "slot1.json"
        for text in ("", "[]", '{"what": "t"}', '{"what": "t", "coef": "A", "ui": ""}'):
            path.write_text(text)
            code, out = run("check", MAC, "--slot", "1")
            self.assertIsNone(code, out)
            self.assertIn("unknown content", out)
        self.assertIsNone(run("probe", MAC)[0])
        self.assertIsNone(run("restore", MAC, "--slot", "1")[0])          # the way out still works
        self.assertEqual(self.env.slot(1), app_slot(SLIDERS[1]))

    def test_select_is_checked_after_write(self):
        run("probe", MAC)
        self.env.update(ignore_select=True)
        code, out = run("write", MAC, "--slot", "2", "--preset", "t", "--select")
        self.assertIn("still reports preset index 11", str(code))
        self.assertNotIn("now active", out)
        self.assertIsNotNone(store.written(MAC, 2))                       # the write itself is on record

    def test_live_with_only_custom_3_original(self):
        st = self.env.read()
        for slot in ("1", "2"):
            st["slots"][slot]["ui"] = store.b64(bytes(p.UI_9))
        self.env.write(st)
        run("probe", MAC)
        code, out = run("live", MAC, "--preset", "t")
        self.assertIsNone(code, out)

    def test_empty_sliders_argument(self):
        code, _ = run("make-preset", MAC, "x", "--sliders", "")
        self.assertIn("exactly 8 slider values", code)
        code, _ = run("make-preset", MAC, "x", "--sliders", "", "--set", "12k=-6")
        self.assertIn("exactly 8 slider values", code)

    def test_restore_never_takes_a_preset_of_ours_for_the_original(self):
        run("probe", MAC)
        first = store.backups(MAC)[0]
        run("make-preset", MAC, "n", "--sliders", "0 0 0 0 0 0 0 -3")     # 9 bands, like an app-made slot
        self.assertIsNone(run("write", MAC, "--slot", "1", "--preset", "n")[0])
        ours = self.env.slot(1)
        self.assertIsNone(run("probe", MAC)[0])
        content = first.read_text()
        first.write_text("{broken")
        code, _ = run("restore", MAC, "--slot", "1")
        self.assertIn(first.name, str(code))
        self.assertEqual(self.env.slot(1), ours)
        n = len(store.backups(MAC))
        code, out = run("probe", MAC)                                     # still saves a new backup
        self.assertIsNone(code, out)
        self.assertEqual(len(store.backups(MAC)), n + 1)
        first.unlink()                                                    # moved away: still not an original
        code, _ = run("restore", MAC, "--slot", "1")
        self.assertIn("no clean backup", str(code))
        first.write_text(content)
        self.assertIsNone(run("restore", MAC, "--slot", "1")[0])
        self.assertEqual(self.env.slot(1), app_slot(SLIDERS[1]))

    def test_control_characters_in_firmware_are_not_printed(self):
        self.env.update(firmware="JPC\x1b]0;x\x07")
        code, out = run("probe", MAC)
        self.assertIsNone(code, out)
        self.assertNotIn("\x1b", out)
        self.assertNotIn("\x07", out)


class LinkTest(unittest.TestCase):
    """Small stand-in bridges, for what the simulated headset does not do."""

    def bridge(self, *lines):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "bridge.py")
        with open(path, "w") as f:
            f.write("\n".join(("import sys, time",) + lines))
        return path

    def test_open_cleans_up_when_the_bridge_dies_after_connecting(self):
        link = Link(MAC, verbose=False, bridge=self.bridge(
            "print('connected: x', file=sys.stderr, flush=True)", "time.sleep(0.2)"))
        with self.assertRaises(BridgeError):
            link.open()
        self.assertTrue(link._bridge_proc.stdin.closed)

    def test_log_pump_survives_a_closed_pipe(self):
        link = Link(MAC, verbose=False)
        pipe = io.BytesIO()
        pipe.close()
        link._bridge_proc = types.SimpleNamespace(stderr=pipe)
        link._pump_log()                                # close() may pull the pipe away while it reads

    def test_control_characters_in_the_log_are_not_printed(self):
        link = Link(MAC, bridge=self.bridge(
            "print('device: \\x1b]0;x\\x07 name', file=sys.stderr, flush=True)",
            "print('connected: x', file=sys.stderr, flush=True)", "sys.stdin.read()"))
        log = io.StringIO()
        with contextlib.redirect_stderr(log), link:
            pass
        self.assertIn("[bridge] device: ?]0;x? name", log.getvalue())


# sha256 of the records the Technics app's own PEQ library produced for these settings
# (slider values, extra band FREQ/GAIN/Q); the built-in generator must match them exactly.
GOLDEN = {
    "slider_set_1": ([2, 0, 1, 2, -5, -1, -6, -8], None,
                     "3e7778e16f593627b9bb589495949141b227e7294afcccf72d172d51578c813b"),
    "slider_set_2": ([2, 0, 1, 2, -4, 2, -2, -7], None,
                     "0b861e60cbe34efcc045be25e33f3d4ac832f32f08ef7a1773712c1e97aa81a7"),
    "slider_set_3_extra": ([2, 0, 1, 2, -3, 2, 0, -6], (6250.0, -3.0, 3.0),
                           "2de3bc75ffbdeec79467f84213e4168e1ffa6d56d0b9b933b8741653f6e49963"),
    "all_minus_10": ([-10] * 8, (20.0, -12.0, 10.0),
                     "8b86eaf783acd95118deb99a22f3610ae6093b920e16e72705228b94208b9e61"),
    "random_1": ([8, 0, -4, 8, -10, -4, -1, -3], (9956.1, -0.1, 2.27),
                 "aad6a1fb53434d98648ccfd9f35b0ba25beb4236dbe7752a13602c2dbd654157"),
    "random_2": ([-10, 8, 3, 1, 6, 4, 0, 1], (15531.1, 4.3, 7.82),
                 "85bbe55b0afc8597ba1415f8a8673a6fc23804445f92165a4f927d56c28bf10f"),
    "max_sliders_11_6_db": ([-10, 10, 10, 10, 10, 10, 10, 10], None,
                            "13bad4055e1b7bbc15280b0a0c1403ffbf6edf368c941f8e5026d06b6357942d"),
    "near_limit_11_8_db": ([-10, 10, 10, 10, 10, 10, 10, 8], (3000.0, 0.3, 1.0),
                           "bc721874d56fdff61880201fb9e2a2c637bf08e40d74963a73b48977fd4c48b3"),
    # combined peak above +12 dB: the library lowers the headroom
    "above_12_db": ([10] * 8, (20000.0, 6.0, 0.3),
                    "5b87487cc59bae443d42d9f4a817f603742bd1395d79c68f5f697ac71acaf4fe"),
    # deep cuts: the library keeps a band's b0 in the chain
    "cut_kept_raw": ([9, 3, -9, 0, -8, -5, -10, 9], (15861.4, -10.0, 0.66),
                     "b360dbbeedc9ace16e4200dc7efa72ccaac236f3b0377f5f93277958bf1e3be0"),
}


class PeqTest(unittest.TestCase):
    def test_matches_the_app_library(self):
        for name, (sliders, extra, digest) in GOLDEN.items():
            bands = p.slider_bands(sliders) + ([(p.PEAKING,) + extra] if extra else [])
            self.assertEqual(hashlib.sha256(peq.coefficients(bands)).hexdigest(), digest, name)
        # one band, master 0 dB instead of the app's -7.5 dB
        self.assertEqual(hashlib.sha256(peq.coefficients([(p.PEAKING, 1000, 6, 3.0)], 0)).hexdigest(),
                         "85d19c730eb2f80cb01fbf9088dbd3d54313b1043f04f864b75dbdfdd9c3d97e")

    def test_parametric_matches_the_app_library(self):
        # own bands in the form make-preset --band stores them: padded with 0 dB bands to 10
        for specs, digest in (
            (["low_shelf:60:4:0.7", "peaking:5800:-3.5:4", "high_shelf:11000:-2:0.8"],
             "2e0d80878eecf22395d82a57bb802d47ec8d18addc606985fab75630ea80870c"),
            (["low_shelf:80:5:0.7", "peaking:3200:3:2", "peaking:160:2:1.4", "peaking:650:0:2",
              "peaking:1800:-2.5:4", "peaking:5600:-4:5", "peaking:9200:-3:3", "peaking:400:-1.5:1",
              "peaking:14000:-5:2.5", "high_shelf:10000:-6:0.8"],
             "ed26a5d1efa7a459c70185ce7a6d104ec052d976b3c41200470829feffacabc5"),
            (["high_shelf:10281.9:-6.2:4.77", "peaking:66.8:-6.3:1.25"],      # raw cut at 88.2/96 kHz only
             "ec514efd9ff256da52750c98458416d280e4fbfa261081d92566c1809f337f07"),
            (["high_shelf:456.6:7.3:7.28", "high_shelf:3279.4:-5.5:3.91"],     # peak above +18 dB: gain capped
             "4583121ed23e03f5fe8469e8facca58b5491b86ed7e220120fa3fb1424ab8d59"),
            (ELEVEN, "4d06a97c7ae010d73b15b2db15d1f62d6b4ef8887ff39cd79fc90e0fded39644"),   # largest stored
            (FIFTEEN, "bb7f15cbb4a43c97cb11c9dbb4ab4af5b76bc4a43c77ae3e069c3a104da36ea3"),  # live only
        ):
            bands = [parse_band(x) for x in specs]
            full = bands + [NEUTRAL] * max(0, 10 - len(bands))
            self.assertEqual(hashlib.sha256(peq.coefficients(full)).hexdigest(), digest, specs)

    def test_ambiguous_threshold_refused(self):
        near = [(p.LOW_SHELF, 200.0, 11.5, 0.7), (p.HIGH_SHELF, 12000.0, -2.9806, 0.5)]   # level within 0.002 of 4
        self.assertTrue(peq.ambiguous(near))
        with self.assertRaises(GenError):
            generate(near)
        self.assertFalse(peq.ambiguous(p.slider_bands([10] * 8)))

    def test_gain_overflow_refused(self):
        stacked = [(p.HIGH_SHELF, 20.0, 10.0, 0.7)] * 4               # overall gain about 3.1 > 1
        self.assertTrue(peq.overflows(stacked))
        with self.assertRaises(GenError):
            generate(stacked)
        self.assertFalse(peq.overflows(p.slider_bands([10] * 8) + [(p.PEAKING, 20000.0, 6.0, 0.3)]))


class GeneratorTest(unittest.TestCase):
    def setUp(self):
        self.env = Env()

    def tearDown(self):
        self.env.close()

    def test_make_preset_self_test_and_limits(self):
        run("probe", MAC)
        code, out = run("make-preset", MAC, "mine", "--base-slot", "3", "--set", "8k=0", "--extra", "6250:-3:3")
        self.assertIsNone(code, out)
        e = store.presets(MAC)["mine"]
        self.assertEqual(e["sliders"][6], 0)
        self.assertEqual(p.band_count(store.unb64(e["coef"])), 10)
        self.assertEqual(e["self_test_slots"], [1, 2, 3])
        for bad in (["--extra", "6250:-30:3"], ["--extra", "5:-3:3"], ["--extra", "6250:-3:3"] * 7,
                    ["--set", "12k=40"]):
            code, _ = run("make-preset", MAC, "bad", "--base-slot", "3", *bad)
            self.assertIsNotNone(code, bad)
        self.assertNotIn("bad", store.presets(MAC))

    def test_parametric_preset_write(self):
        run("probe", MAC)
        code, out = run("make-preset", MAC, "own", "--band", "low_shelf:60:4:0.7",
                        "--band", "peaking:5800:-3.5:4", "--band", "high_shelf:11000:-2:0.8")
        self.assertIsNone(code, out)
        e = store.presets(MAC)["own"]
        self.assertEqual(p.band_count(store.unb64(e["coef"])), 10)
        self.assertEqual(e["sliders"], [0.0] * 8)
        self.assertEqual(len(e["bands"]), 3)
        self.assertEqual(hashlib.sha256(store.unb64(e["coef"])).hexdigest(),
                         "2e0d80878eecf22395d82a57bb802d47ec8d18addc606985fab75630ea80870c")
        code, out = run("write", MAC, "--slot", "1", "--preset", "own")
        self.assertIsNone(code, out)
        coef, ui = self.env.slot(1)
        self.assertEqual(len(coef), p.COEF_10)
        self.assertEqual(p.sliders_from_ui(ui), [0.0] * 8)            # the app shows flat sliders
        for bad in (["--band", "notch:1000:-3:2"], ["--band", "peaking:1000:-3"], ["--band", "peaking:1000:15:2"],
                    ["--band", "peaking:1000:-3:2", "--extra", "500:1:1"], ["--band", "peaking:1000:-3:2"] * 16,
                    ["--band", "peaking:1000:-3:2", "--set", "8k=0"]):
            code, _ = run("make-preset", MAC, "bad", *bad)
            self.assertIsNotNone(code, bad)
        self.assertNotIn("bad", store.presets(MAC))

    def test_eleven_bands_stored_fifteen_live_only(self):
        run("probe", MAC)
        for name, specs in (("eleven", ELEVEN), ("fifteen", FIFTEEN)):
            code, out = run("make-preset", MAC, name, *[a for x in specs for a in ("--band", x)])
            self.assertIsNone(code, out)
        code, out = run("write", MAC, "--slot", "2", "--preset", "eleven")
        self.assertIsNone(code, out)
        self.assertEqual(len(self.env.slot(2)[0]), p.coef_size(11))
        code, _ = run("write", MAC, "--slot", "1", "--preset", "fifteen")
        self.assertIn("read back", code)
        self.assertEqual(len(self.env.slot(1)[0]), p.COEF_9)            # untouched
        code, out = run("live", MAC, "--preset", "fifteen")
        self.assertIsNone(code, out)

    def test_self_test_mismatch_refuses(self):
        st = self.env.read()
        coef = bytearray(base64.b64decode(st["slots"]["3"]["coef"]))
        coef[20] ^= 1                                   # a headset whose EQ does not match the generator
        st["slots"]["3"]["coef"] = base64.b64encode(bytes(coef)).decode()
        self.env.write(st)
        run("probe", MAC)
        code, _ = run("make-preset", MAC, "x", "--base-slot", "2")
        self.assertIn("self-test failed", code)
        self.assertNotIn("x", store.presets(MAC))


class RepositoryHygieneTest(unittest.TestCase):
    def test_no_real_addresses_or_user_paths(self):
        mac = re.compile(r"\b[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}\b")
        for path in ROOT.rglob("*"):
            if not path.is_file() or any(part in (".git", ".venv", "__pycache__") for part in path.parts):
                continue
            if path.suffix not in (".py", ".md", ".swift", ".txt", ".json", ".toml", "") or path.name == "rfcomm_bridge":
                continue
            text = path.read_text(errors="ignore")
            found = {m.upper().replace("-", ":") for m in mac.findall(text)} - {MAC, "11:22:33:44:55:66"}
            self.assertEqual(found, set(), path)
            self.assertNotIn("/" + "Users/", text, path)


if __name__ == "__main__":
    unittest.main()
