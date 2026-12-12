"""Offline tests: run with `python3 -m unittest discover -s tests` from the repository root."""
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
from helpers import APP_ORDER, HERE, MAC, SLIDERS, Env, app_slot  # noqa: E402

from a1000eq import cli, store  # noqa: E402
from a1000eq import protocol as p  # noqa: E402
from a1000eq.generate import GenError, Generator  # noqa: E402
from a1000eq.transport import Blocked, Policy  # noqa: E402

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
            code, _ = run("make-preset", MAC, "x", *(["--base-slot", "3"] if args[0] == "--set" else []), *args,
                          "--technics-rev", "/nonexistent")
            self.assertTrue(isinstance(code, str) and code.startswith("error:"), (args, code))
            self.assertNotIn("not found", code, args)          # rejected before the generator is looked up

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


class GeneratorTest(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        run("probe", MAC)
        self.rev = tempfile.TemporaryDirectory()
        root = Path(self.rev.name)
        (root / "tools").mkdir()
        (root / "tools" / "peq_gen.py").write_text(
            f"import runpy\nrunpy.run_path({str(Path(HERE) / 'fake_peq_gen.py')!r}, run_name='__main__')\n")
        lib = root / "android/app/src/main/jniLibs/arm64-v8a/libnative-peq.so"
        lib.parent.mkdir(parents=True)
        lib.write_bytes(b"not the real library")
        self.root = str(root)

    def tearDown(self):
        os.environ.pop("FAKE_GEN_SKEW", None)
        self.rev.cleanup()
        self.env.close()

    def test_unknown_library_refused(self):
        with self.assertRaises(GenError):
            Generator(self.root, sys.executable)

    def test_make_preset_self_test_and_limits(self):
        args = ["make-preset", MAC, "mine", "--base-slot", "3", "--set", "8k=0", "--extra", "6250:-3:3",
                "--technics-rev", self.root, "--allow-other-lib"]
        code, out = run(*args)
        self.assertIsNone(code, out)
        e = store.presets(MAC)["mine"]
        self.assertEqual(e["sliders"][6], 0)
        self.assertEqual(p.band_count(store.unb64(e["coef"])), 10)
        self.assertEqual(e["self_test_slots"], [1, 2, 3])
        for bad in (["--extra", "6250:-30:3"], ["--extra", "5:-3:3"], ["--extra", "6250:-3:3", "--extra", "500:1:1"],
                    ["--set", "12k=40"]):
            code, _ = run("make-preset", MAC, "bad", "--base-slot", "3", *bad,
                          "--technics-rev", self.root, "--allow-other-lib")
            self.assertIsNotNone(code, bad)
        self.assertNotIn("bad", store.presets(MAC))

    def test_self_test_mismatch_refuses(self):
        os.environ["FAKE_GEN_SKEW"] = "1"
        code, _ = run("make-preset", MAC, "x", "--base-slot", "3", "--technics-rev", self.root, "--allow-other-lib")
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
