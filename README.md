# technics-a1000-eq

*[Polska wersja: README.pl.md](README.pl.md)*

A small macOS command-line tool for the custom EQ slots of the **Technics EAH-A1000** headphones.

The Technics Audio Connect app gives you 8 sliders at fixed frequencies. The headphones run a
parametric EQ underneath. This tool lets you add bands the app can't show, for example a
narrow cut at a frequency no slider reaches, or replace the sliders with up to 11 parametric
bands of your own (15 to try out with `live`). You keep using the app as usual to switch presets.

What it does:

- reads the firmware, battery and all three Custom slots, and keeps a backup of them (read-only);
- makes a preset from your own slider values plus extra bands, or from up to 11 bands of your own (15 with `live`);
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

Not yet tried on the headphones: records of 11 bands in a slot and 12 to 15 bands with `live`
(the 15-band limit was measured on an EAH-AZ100), and the connection code as rewritten in this
version (it passes the same tests against a simulated headset). Reports welcome.

## How it works, briefly

The tool opens the headphones' serial channel (RFCOMM) through a small Swift helper in
`bridge/`. It then speaks the Airoha RACE protocol the app uses. Each Custom slot is two
records in the headphones' settings memory:

- **coefficients:** what the DSP plays, 9 bands from the app, up to 11 with this tool;
- **UI record:** what the app displays, always the app's 9 bands.

The tool writes its coefficients together with a 9-band UI record in the app's own format,
so the app keeps working. The extra bands stay invisible there.

## What the app's sliders really do

The 8 sliders are fixed filters. The app turns them into 9 bands. A *peaking* band is a bell
around one frequency; a *low shelf* lifts or lowers everything below its frequency (a *high
shelf* everything above); a higher *Q* means a narrower band.

| Slider | Filter | Q | Width |
|---|---|---|---|
| 110 Hz | low shelf at 110 Hz, plus a hidden peaking band at 20 Hz | 1 | shelf; the 20 Hz band about 1.4 octaves |
| 250, 500, 1k | peaking | 3 | about 0.5 octave |
| 2.5k, 4k, 8k, 12k | peaking | 3.5 | about 0.4 octave |

What follows from that:

- **The 110 Hz slider is a bass shelf.** At +6 it adds about 5.9 dB at 50 Hz but only 2.9 dB
  at 110 Hz itself. The hidden 20 Hz band gets minus half of that slider's value, so the boost
  eases off at the very bottom: +3.1 dB at 20 Hz in the same example, instead of about +6.
- **There are gaps between sliders.** The bands are narrow, so the space between two sliders is
  barely reachable. With 4k and 8k both at +6, 5–6.3 kHz rises by only about 1.5–2 dB; with 1k
  and 2.5k at +6, 1.5 kHz rises by about 1.3 dB. A peak or dip in such a gap is what the extra
  band is for.
- Every Custom preset is computed with a fixed −7.5 dB pre-gain, and the coefficients are
  stored for four sample rates (44.1, 48, 88.2 and 96 kHz).

## Requirements

- macOS with the Xcode Command Line Tools (`xcode-select --install`), for `swiftc`
- Python 3.9 or newer (the system `python3` is fine); nothing else to install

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

## Usage

The examples use `AA:BB:CC:DD:EE:FF`; put your own address there.

```sh
# 1. Read everything and keep a backup (writes nothing). Do this first.
python3 -m a1000eq probe AA:BB:CC:DD:EE:FF

# 2. Make a preset: start from your original Custom 3 sliders (first backup), set 8k to 0,
#    and add a peaking cut at 6250 Hz, -3 dB, Q 3.
python3 -m a1000eq make-preset AA:BB:CC:DD:EE:FF my-cut \
    --base-slot 3 --set 8k=0 --extra 6250:-3:3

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

- `--base-slot N` or `--sliders "2 0 1 2 -3 2 0 -7"` (one of the two is required, or `--band`, see below): start from the original sliders of Custom N, or give all 8 sliders yourself, in the order 110, 250, 500, 1k, 2.5k, 4k, 8k, 12k;
- `--set 12k=-6`: change one slider (repeatable);
- `--extra FREQ:GAIN:Q`: an extra peaking band (frequency 20–20000 Hz, gain −12…+6 dB, Q 0.3–10),
  repeatable: up to 2 for a preset you store, up to 6 for `live`.

Slider values are whole dB from −10 to +10, like the app's.

### Full parametric mode: up to 11 bands of your own

The headphones do not know about sliders; they just play a list of filters. With `--band`
instead of `--base-slot`/`--sliders`, the preset uses only your own bands, and the app shows
all sliders at 0:

```sh
python3 -m a1000eq make-preset AA:BB:CC:DD:EE:FF my-peq \
    --band low_shelf:80:4:0.7 --band peaking:2800:-2:2 --band peaking:6250:-3:3 \
    --band high_shelf:10000:-2:0.8
python3 -m a1000eq live AA:BB:CC:DD:EE:FF --preset my-peq      # listen first
python3 -m a1000eq write AA:BB:CC:DD:EE:FF --slot 2 --preset my-peq --select
```

`--band TYPE:FREQ:GAIN:Q`, repeatable: TYPE is `peaking`, `low_shelf` or
`high_shelf`; frequency 20–20000 Hz, gain −12…+10 dB, Q 0.3–10. It cannot be combined with
`--set` or `--extra`. With fewer than 10 bands the rest is filled with 0 dB bands, which pass
the signal unchanged.
For shelves, Q around 0.7 gives a smooth slope; a higher Q adds a bump near the corner frequency.
All three filter types match the app's library byte for byte, for 1 to 15 bands.

**How many bands.** The firmware takes up to 15 bands (measured on an EAH-AZ100; see Status), but the headphones return at most 1000
bytes when a slot is read. A record of 11 bands is 924 bytes; 12 bands would be 1004. So 11 is
the most this tool stores: everything it writes is read back and compared byte for byte, and
a backup has to be complete to be any use. Presets with 12 to 15 bands work with `live`, which
plays them until you switch presets or power off, and `write` refuses them.

**Big boosts and deep cuts.** The DSP works in fixed point, so the app's PEQ library keeps the
signal inside each filter in range. If the combined EQ curve peaks above +12 dB, it lowers the
level at the start of the chain and raises it by the same amount at the end, but by 6 dB at
most: above about +18 dB the preset plays quieter than its curve says. If a deep cut would
push the chain built so far past that same level, it stores that filter differently. Up to +18 dB
the sound stays the same; only the stored numbers change. The app's own sliders top out at
about +11.6 dB, so in the app this mostly matters with deep cuts; with the extra band or your own
bands it can happen either way. The tool reproduces both behaviours. It refuses two rare cases:
a cut that lands within a hair of the switching point, where it cannot tell which way the
library goes (change a slider by 1 dB, or the extra band or one of your own bands by 0.1 dB), and
own bands that stack so many boosts in one place that the overall gain no longer fits the
headset's number format.

The coefficients come from a generator built into the tool (`a1000eq/peq.py`, plain Python).
It was written by comparing inputs and outputs of the Technics app's own PEQ library, and it
reproduces every reference record byte for byte, including both cases above. Before it trusts
the generator, `make-preset` regenerates every original slot from your backup. Unless all of
them match what the headphones stored **byte for byte**, it refuses to create anything.

## Tips

- **Listen before you write.** `live` applies a preset until you switch presets or power off,
  without storing anything.
- **Compare two versions.** Put them in Custom 1 and Custom 2 and switch with `select` or in the
  app. Small changes (1 dB at 12 kHz, say) are easier to judge back to back.
- **Use the extra band for what the sliders cannot do:** a narrow cut between two sliders, or
  a cut narrower than a slider. Higher Q means narrower: Q 3 is about half an octave, Q 1 about
  1.4 octaves. Cuts are safer than boosts.
- **One listener's example:** sliders 110 +2, 250 0, 500 +1, 1k +2, 2.5k −3, 4k +2, 8k 0,
  12k −6, plus 6250 Hz −3 dB Q 3 to soften harsh hi-hats. Taste varies; treat it as a starting
  point:
  `python3 -m a1000eq make-preset AA:BB:CC:DD:EE:FF example --sliders "2 0 1 2 -3 2 0 -6" --extra 6250:-3:3`
- Before each session on the Mac, turn Bluetooth off on the phone; when you are done, connect
  the phone again and the app shows your presets as before.

## Things to know

- **In the app, only switch presets.** Moving a slider makes the app rewrite the slot with its
  own 9 bands, and the extra band (or all your own bands) is gone. If the app asks whether to save changes, answer no.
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
allowlist, backups, the firmware gate, write/restore/select, the generator self-test and the
generator's output against reference results from the app's library.

## Credits

- **[feiudfyg/technics-rev](https://github.com/feiudfyg/technics-rev)**: the reverse
  engineering this tool stands on. That project worked out the RACE commands, the EQ slot keys
  and formats, and the band layout of the app. Its PEQ generator served as the reference the
  built-in generator was checked against. This repository is an independent implementation and
  contains no code from that project. The protocol facts it relies on (command ids, record
  layouts, the 15-band and 1000-byte read limits) come from that project's documentation.

## License

MIT, see [LICENSE](LICENSE).
