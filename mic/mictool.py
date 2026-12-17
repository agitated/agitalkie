"""Windows tools for the EP-2350 side of AGI Talkie (ported from fx-mic-claude, MIT; see vendor/LICENSE).

  python mic\\mictool.py ports                 list serial ports (find the mic's COM port)
  python mic\\mictool.py build [--port COM5]   read TE's /rom/main.py from the mic, patch it -> mic\\build\\fxmic.py
  python mic\\mictool.py build --from-file X   patch a local copy instead
  python mic\\mictool.py markers               generate the four marker WAVs + config.json -> mic\\build\\markers

Serial safety: fx-mic-claude found that toggling DTR/RTS resets the mic. We set the line states
before opening the port so Windows applies them once, with no toggle afterwards. A reset only reboots
the mic (nothing is written over serial); if it happens, wait for it to start and run the command again.
"""
from __future__ import annotations

import json
import math
import pathlib
import struct
import sys
import time
import wave

TE_VID = 0x2367  # Teenage Engineering's USB vendor ID
HERE = pathlib.Path(__file__).resolve().parent
BUILD = HERE / "build"
sys.path.insert(0, str(HERE / "vendor"))


# -- serial raw REPL ----------------------------------------------------------------
def find_port(explicit: str | None):
    from serial.tools import list_ports
    if explicit:
        return explicit
    ports = list(list_ports.comports())
    for p in ports:
        text = f"{p.description} {p.manufacturer or ''} {p.product or ''}".lower()
        if p.vid == TE_VID or "ep-" in text or "teenage" in text or "fx mic" in text:
            return p.device
    # Never guess: other serial devices (this PC has an HP one on COM4) must not get REPL bytes.
    sys.exit("Couldn't find the mic's COM port (Teenage Engineering USB ID). Is it on and connected by a USB-C "
             "data cable? Run: mictool.py ports  -- then, if you're sure which one it is, pass --port COMx")


def open_serial(port: str, dtr: bool, rts: bool):
    import serial
    s = serial.Serial()
    s.port, s.baudrate, s.timeout = port, 115200, 0.05
    s.dtr, s.rts = dtr, rts  # applied at open, never toggled afterwards
    s.open()
    return s


def read_until(s, marker: bytes, timeout: float, buf: bytes = b"") -> tuple[bytes, bytes, bool]:
    """Read until `marker`; return (data up to and including marker, leftover after it, found)."""
    end = time.time() + timeout
    while marker not in buf and time.time() < end:
        buf += s.read(65536)
    i = buf.find(marker)
    if i < 0:
        return buf, b"", False
    j = i + len(marker)
    return buf[:j], buf[j:], True


def raw_exec(s, code: str, timeout: float) -> tuple[str | None, str]:
    s.reset_input_buffer()
    s.write(b"\r\x01")
    buf, rest, ok = read_until(s, b"raw REPL; CTRL-B to exit\r\n>", 3)
    if not ok:
        return None, "no raw REPL prompt: " + buf[-200:].decode("utf-8", "replace")
    data = code.encode()
    for i in range(0, len(data), 256):
        s.write(data[i:i + 256]); time.sleep(0.01)
    s.write(b"\x04")
    buf, rest, ok = read_until(s, b"OK", 3, rest)
    if not ok:
        return None, "no OK after submit: " + buf[-200:].decode("utf-8", "replace")
    out, _, done = read_until(s, b"\x04\x04>", timeout, rest)  # keep what arrived with the OK
    s.write(b"\x02")
    text = out.decode("utf-8", "replace")
    if text.endswith("\x04\x04>"):
        text = text[:-1]
    parts = text.split("\x04")
    stdout, stderr = parts[0], (parts[1] if len(parts) > 1 else "")
    if not done:
        stderr += "\n[timeout waiting for completion]"
    return stdout, stderr


# -- commands -----------------------------------------------------------------------
def cmd_ports(_args):
    from serial.tools import list_ports
    for p in list_ports.comports():
        print(f"{p.device:8} {p.description}  (vid={p.vid} pid={p.pid} mfr={p.manufacturer})")


def cmd_build(args):
    from build_fxmic_script import patch  # vendored, reviewed
    if args.from_file:
        original = pathlib.Path(args.from_file).read_text(encoding="utf-8")
    else:
        port = find_port(args.port)
        print(f"Reading /rom/main.py from the mic on {port} (read-only)...")
        s = open_serial(port, dtr=not args.no_dtr, rts=args.rts)
        try:
            out, err = raw_exec(s, "f=open('/rom/main.py')\nwhile True:\n b=f.read(512)\n if not b: break\n print(b, end='')\nf.close()", 30)
        finally:
            s.close()
        if out is None or (err and err.strip()):
            sys.exit(f"Couldn't read the startup script from the mic: {err}\n"
                     "If the mic restarted, wait for it to boot and try again (add --no-dtr if it keeps resetting).")
        original = out.replace("\r\n", "\n")
    BUILD.mkdir(exist_ok=True)
    (BUILD / "te_main_original.py").write_text(original, encoding="utf-8")  # your own copy, for reference
    sys.path.insert(0, str(HERE))
    from agitalkie_patches import apply_all  # AGI Talkie's own changes on top (white button = undo)
    patched = apply_all(patch(original))
    (BUILD / "fxmic.py").write_text(patched, encoding="utf-8", newline="\n")
    print(f"Wrote mic\\build\\fxmic.py ({len(patched)} bytes) from a {len(original)}-byte original.")


def _burst(freqs, sr=48000, dur=0.12, amp=0.35, fade=0.005):
    n, nf = int(dur * sr), int(fade * sr)
    out = []
    for i in range(n):
        env = 0.5 - 0.5 * math.cos(math.pi * i / nf) if i < nf else (
            0.5 - 0.5 * math.cos(math.pi * (n - i) / nf) if i > n - nf else 1.0)
        out.append(sum(math.sin(2 * math.pi * f * i / sr) for f in freqs) * amp * env)
    return out


def cmd_markers(_args):
    """fx-mic-claude's marker spec (120 ms, two tones at 0.35 each, 5 ms fades) at the frequencies in config.toml."""
    import tomllib
    sys.path.insert(0, str(HERE.parent))
    from agitalkie.__main__ import tone_pairs
    with (HERE.parent / "config.toml").open("rb") as f:
        pairs = tone_pairs(tomllib.load(f))
    out = BUILD / "markers"
    if out.exists():
        for old in out.iterdir():
            old.unlink()
    out.mkdir(parents=True, exist_ok=True)
    # Slot files 1.wav-4.wav with NO config.json: this mic's firmware loads those directly. Its config.json
    # loader overwrites the play mode with the "duck" value, so every sample named in a config falls back
    # to the factory sound (seen 2026-12-16: bell on squeeze, horn on grey).
    sounds = {"1.wav": pairs["play"],      # slot 1: grey button (the patch pins play to slot 1)
              "2.wav": pairs["cancel"],    # slot 2: CANCEL_SLOT = 1
              "3.wav": pairs["press"],     # slot 3: PRESS_SLOT = 2
              "4.wav": pairs["release"]}   # slot 4: RELEASE_SLOT = 3
    labels = {"1.wav": "grey/send", "2.wav": "cancel", "3.wav": "press", "4.wav": "release"}
    for name, (a, b) in sounds.items():
        print(f"  {name:6} {labels[name]:10} {a/1000:g} + {b/1000:g} kHz")
    for name, freqs in sounds.items():
        with wave.open(str(out / name), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(48000)
            w.writeframes(b"".join(struct.pack("<h", int(max(-1.0, min(1.0, x)) * 32767)) for x in _burst(freqs)))
    print("Wrote", ", ".join(sorted(p.name for p in out.iterdir())), "to mic\\build\\markers")


def main():
    import argparse
    p = argparse.ArgumentParser(prog="mictool")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ports")
    b = sub.add_parser("build")
    b.add_argument("--port"); b.add_argument("--from-file")
    b.add_argument("--no-dtr", action="store_true", help="open with DTR low (try if the mic resets)")
    b.add_argument("--rts", action="store_true", help="open with RTS high")
    sub.add_parser("markers")
    args = p.parse_args()
    {"ports": cmd_ports, "build": cmd_build, "markers": cmd_markers}[args.cmd](args)


if __name__ == "__main__":
    main()
