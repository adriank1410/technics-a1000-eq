# technics-a1000-eq

*[Polska wersja: README.pl.md](README.pl.md)*

A small macOS command-line tool for the custom EQ slots of the **Technics EAH-A1000** headphones.

The Technics Audio Connect app gives you 8 sliders at fixed frequencies. The headphones run a
parametric EQ underneath and accept one more band than the app can show. This tool lets you add
that band, for example a narrow cut at a frequency no slider reaches, and keep using the app
as usual to switch presets.

What it does:

- reads the firmware, battery and all three Custom slots, and keeps a backup of them (read-only);
- makes a preset from your own slider values plus one extra band;
- stores a preset in **Custom 1 or 2**, checks it by reading it back and can make it active;
- puts the original slot back at any time;
- switches the active Custom preset.

**Custom 3 is never written.** Keep it as your untouched fallback.

> **Unofficial, no warranty.** This tool is not affiliated with Panasonic or Technics. It writes
> to the headphones' settings memory. It refuses anything outside a short allowlist and keeps
> backups, but you use it at your own risk.

## Status

Verified on one EAH-A1000 with firmware **JPC1ZB 1.020**, on macOS (Intel Mac), against a
Pixel running Technics Audio Connect. Commands that change anything (`write`, `restore`,
`select`, `live`) refuse other firmware unless you pass `--unverified-firmware`. That flag never loosens the allowlist: only the EQ slot keys, with
their exact sizes, can be written. If you try another firmware or model, please open an issue
with the `probe` output.

## How it works, briefly

The tool opens the headphones' serial channel (RFCOMM) through a small Swift helper in
`bridge/`. It then speaks the Airoha RACE protocol the app uses. Each Custom slot is two
records in the headphones' settings memory:

- **coefficients:** what the DSP plays, 9 bands from the app, 10 with this tool;
- **UI record:** what the app displays, always the app's 9 bands.

The tool writes 10-band coefficients together with a 9-band UI record in the app's own format,
so the app keeps working. The extra band stays invisible there.

## Requirements

- macOS with the Xcode Command Line Tools (`xcode-select --install`), for `swiftc`
- Python 3.9 or newer (the system `python3` is fine)
- For `make-preset` only:
  - a clone of [feiudfyg/technics-rev](https://github.com/feiudfyg/technics-rev), which holds the PEQ generator and the PEQ library it runs;
  - Python 3.12 with `unicorn==2.1.4`, `pyelftools` and `capstone`.

## Setup

```sh
git clone https://github.com/adriank1410/technics-a1000-eq.git
cd technics-a1000-eq
swiftc -O -framework IOBluetooth -framework Foundation bridge/rfcomm_bridge.swift -o bridge/rfcomm_bridge
```

1. Pair the headphones with the Mac (System Settings → Bluetooth) and connect them.
2. On your phone, **turn Bluetooth off**. Closing the app is not always enough. Only one
   device can hold the channel, so otherwise you get `connect failed: 0xe00002bc`.
3. Find the address:
   `system_profiler SPBluetoothDataType | grep -A3 "EAH-A1000"`
4. Run the commands below from **Terminal.app or iTerm**. On the first run macOS asks whether
   that app may use Bluetooth; allow it. If it was refused, the helper exits with code 134. Fix
   it in System Settings → Privacy & Security → Bluetooth.

For `make-preset`:

```sh
git clone https://github.com/feiudfyg/technics-rev.git ../technics-rev
python3.12 -m venv .venv
.venv/bin/pip install 'unicorn==2.1.4' pyelftools capstone
```

## Usage

The examples use `AA:BB:CC:DD:EE:FF`; put your own address there.

```sh
# 1. Read everything and keep a backup (writes nothing). Do this first.
python3 -m a1000eq probe AA:BB:CC:DD:EE:FF

# 2. Make a preset: start from your original Custom 3 sliders (first backup), set 8k to 0,
#    and add a peaking cut at 6250 Hz, -3 dB, Q 3.
.venv/bin/python -m a1000eq make-preset AA:BB:CC:DD:EE:FF my-cut \
    --base-slot 3 --set 8k=0 --extra 6250:-3:3 --technics-rev ../technics-rev

# 3. Store it in Custom 1 and make Custom 1 active.
python3 -m a1000eq write AA:BB:CC:DD:EE:FF --slot 1 --preset my-cut --select

# Other commands
python3 -m a1000eq presets AA:BB:CC:DD:EE:FF            # list the presets made for this headset
python3 -m a1000eq check AA:BB:CC:DD:EE:FF --slot 1      # what a slot holds now (read-only)
python3 -m a1000eq select AA:BB:CC:DD:EE:FF --slot 2     # switch preset
python3 -m a1000eq live AA:BB:CC:DD:EE:FF --preset my-cut  # try a preset until you switch presets or power off
python3 -m a1000eq restore AA:BB:CC:DD:EE:FF --slot 1    # put the original slot back
```

`make-preset` options:

- `--base-slot N` or `--sliders "2 0 1 2 -3 2 0 -7"` (one of the two is required): start from the original sliders of Custom N, or give all 8 sliders yourself, in the order 110, 250, 500, 1k, 2.5k, 4k, 8k, 12k;
- `--set 12k=-6`: change one slider (repeatable);
- `--extra FREQ:GAIN:Q`: one extra peaking band (frequency 20–20000 Hz, gain −12…+6 dB, Q 0.3–10).

Slider values are whole dB from −10 to +10, like the app's. Advanced options:
`--gen-python` (the Python that has unicorn, pyelftools and capstone; default: the one running
the tool), `--lib` (a different copy of the PEQ library) and `--allow-other-lib` (accept a
library with another checksum; the byte-for-byte self-test still applies).
Run `make-preset` with `.venv/bin/python` as above, or with the system `python3` plus
`--gen-python .venv/bin/python`.

Before it trusts the generator, `make-preset` regenerates every original slot from your
backup. Unless all of them match what the headphones stored **byte for byte**, it refuses to
create anything. The tool only accepts a known build of the PEQ library: the one in
technics-rev, checked by its SHA-256.

## Things to know

- **In the app, only switch presets.** Moving a slider makes the app rewrite the slot with its
  own 9 bands, and the extra band is gone. If the app asks whether to save changes, answer no.
  `check` tells you whether a slot still holds what this tool wrote.
- `write` only overwrites a slot that holds the original or what this tool wrote last. If the
  app changed the slot, run `restore` first.
- **Volume:** a boost raises the level. Start quietly after writing a new preset.
- Backups, presets and the record of what was written live in
  `~/Library/Application Support/a1000-eq/`, kept per headset address. A preset can only be
  written to the headset it was made for, because its self-test ran on that headset. The first clean backup
  of a slot is what `restore` puts back, so do not delete it.

## Tests

```sh
python3 -m unittest discover -s tests
```

The tests run offline against a simulated headset (`tests/fake_bridge.py`). They cover the
allowlist, backups, the firmware gate, write/restore/select and the generator self-test.

## Credits

- **[feiudfyg/technics-rev](https://github.com/feiudfyg/technics-rev)**: the reverse
  engineering this tool stands on. That project worked out the RACE commands, the EQ slot keys
  and formats, the band layout of the app, and the PEQ generator that `make-preset` runs. This
  repository holds an independent implementation and contains no code from it.

## License

MIT for the code in this repository, see [LICENSE](LICENSE). It does not cover technics-rev or
the PEQ library, which have their own terms.
