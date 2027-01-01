"""AGI Talkie: EP-2350 FX mic push-to-talk for the Claude desktop app on Windows.

  python -m agitalkie                 run the listener (tray icon + terminal log)
  python -m agitalkie devices         list audio inputs
  python -m agitalkie monitor         show input level and any marker tones heard (for setup)
  python -m agitalkie test-deliver "text" [--send]   put text in Claude's box (and optionally send)
  python -m agitalkie test-stt [--seconds 4] [--device NAME]   record from a mic and transcribe
"""
from __future__ import annotations

import argparse
import pathlib
import queue
import sys
import threading
import time
import tomllib

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent


def ensure_config(path: pathlib.Path) -> pathlib.Path:
    """config.toml is each person's own (git ignores it). The first time, start it from config.example.toml."""
    example = ROOT / "config.example.toml"
    if not path.exists() and example.exists():
        path.write_bytes(example.read_bytes())
    return path


def load_config(path: pathlib.Path) -> dict:
    with ensure_config(path).open("rb") as f:
        return tomllib.load(f)


# -- audio device ----------------------------------------------------------
def find_device(name: str, hostapi: str | None):
    import sounddevice as sd
    devices = sd.query_devices()
    inputs = [(i, d) for i, d in enumerate(devices) if d["max_input_channels"] > 0 and name.lower() in d["name"].lower()]
    if hostapi:
        preferred = [(i, d) for i, d in inputs if hostapi.lower() in sd.query_hostapis(d["hostapi"])["name"].lower()]
        inputs = preferred or inputs
    if not inputs:
        raise SystemExit(f"No input device matching {name!r}. Run: python -m agitalkie devices")
    return inputs[0]


def cmd_devices(_cfg, _args):
    import sounddevice as sd
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0:
            api = sd.query_hostapis(d["hostapi"])["name"]
            print(f"{i:3}  {d['name']:<55} {api:<22} {int(d['default_samplerate'])} Hz  {d['max_input_channels']} ch")


def open_stream(cfg: dict, on_block, device_name: str | None = None):
    import sounddevice as sd
    a = cfg["audio"]
    idx, dev = find_device(device_name or a["device"], None if device_name else a.get("hostapi"))
    rate = int(a.get("sample_rate", 48000))
    ch = int(a.get("channel", 0))
    n_ch = min(dev["max_input_channels"], max(ch + 1, 1))

    def callback(indata, frames, t, status):
        on_block(indata[:, min(ch, indata.shape[1] - 1)].astype(np.float32).copy())

    stream = sd.InputStream(device=idx, samplerate=rate, channels=n_ch, dtype="float32",
                            blocksize=int(rate * 0.02), callback=callback)
    print(f"Listening on [{idx}] {dev['name']} ({sd.query_hostapis(dev['hostapi'])['name']}) at {rate} Hz")
    return stream, rate


def tone_pairs(cfg: dict) -> dict[str, tuple[float, float]]:
    from .tones import DEFAULT_TONES
    pairs = cfg.get("tones", {}).get("pairs", {})
    return {name: tuple(float(f) for f in pairs.get(name, DEFAULT_TONES[name])) for name in DEFAULT_TONES}


def make_detector(cfg: dict, rate: int):
    from .tones import ToneDetector
    t = cfg.get("tones", {})
    return ToneDetector(sample_rate=rate, block_size=int(rate * 0.01),
                        min_blocks=int(t.get("min_blocks", 3)),
                        min_amplitude=float(t.get("min_amplitude", 0.003)),
                        min_fraction=float(t.get("min_fraction", 0.5)),
                        tones=tone_pairs(cfg))


# -- feedback ----------------------------------------------------------------
def beep(kind: str):
    import winsound
    patterns = {"start": [(880, 60)], "stop": [(660, 60)], "cancel": [(440, 80), (330, 80)],
                "sent": [(990, 50), (1320, 50)], "error": [(220, 250)]}

    def play():
        for f, d in patterns.get(kind, []):
            winsound.Beep(f, d)
    threading.Thread(target=play, daemon=True).start()


# -- commands ----------------------------------------------------------------
def cmd_monitor(cfg, args):
    from .audio_utils import rms_dbfs
    q: queue.Queue = queue.Queue()
    stream, rate = open_stream(cfg, q.put, args.device)
    det = make_detector(cfg, rate)
    print("Squeeze the lever, let go, shake, press grey. Ctrl+C to stop.\n")
    last = 0.0
    with stream:
        try:
            while True:
                block = q.get()
                for name, _ in det.feed(block):
                    print(f"\n  >>> {name.upper()} detected")
                now = time.time()
                if now - last > 0.25:
                    last = now
                    lv = det.last_levels
                    tones = "  ".join(f"{n}:{lv[n][2]*100:4.0f}%" for n in lv) if lv else ""
                    print(f"\r level {rms_dbfs(block):6.1f} dBFS   tone share  {tones}   ", end="", flush=True)
        except KeyboardInterrupt:
            print()


def cmd_diagnose(cfg, args):
    """Record while the user squeezes/releases, then report what reached the PC above 3.5 kHz."""
    from .audio_utils import rms_dbfs
    chunks: list = []
    stream, rate = open_stream(cfg, chunks.append, args.device)
    print("\nWhen it says GO: squeeze the lever, hold 1 s, let go. Do that 3 times, then press grey once.")
    for n in (3, 2, 1):
        print(f"  {n}...", flush=True); time.sleep(1)
    print(f"GO ({args.seconds:g} s)", flush=True)
    with stream:
        time.sleep(args.seconds)
    x = np.concatenate(chunks).astype(np.float64)
    from .audio_utils import to_wav_bytes
    wav = pathlib.Path("~/.agitalkie/diagnose.wav").expanduser()
    wav.parent.mkdir(parents=True, exist_ok=True)
    wav.write_bytes(to_wav_bytes(x.astype(np.float32), rate))
    print(f"\nSaved the recording to {wav}")
    print(f"Recorded {len(x)/rate:.1f} s. Overall level {rms_dbfs(x):.1f} dBFS, peak {np.max(np.abs(x)):.3f}")
    if np.max(np.abs(x)) == 0:
        print("PURE SILENCE: nothing is reaching this input. Cable in the wrong jack, or wrong device selected.")
        return
    # strongest content above 3.5 kHz, in 50 ms frames
    n = int(rate * 0.05)
    best = []
    for i in range(0, len(x) - n, n):
        seg = x[i:i + n] * np.hanning(n)
        spec = np.abs(np.fft.rfft(seg)) * 2 / (n / 2)
        f = np.fft.rfftfreq(n, 1 / rate)
        hi = f > 3500
        k = np.argmax(spec[hi])
        best.append((spec[hi][k], f[hi][k], i / rate))
    best.sort(reverse=True)
    print("\nLoudest moments above 3.5 kHz:")
    for amp, freq, t in best[:8]:
        print(f"  t={t:5.2f}s  {freq/1000:5.2f} kHz  level {20*np.log10(max(amp,1e-9)):6.1f} dBFS")
    det = make_detector(cfg, rate)
    events = det.feed(x.astype(np.float32))
    print("\nMarker events detected:", [f"{e} @ {t:.2f}s" for e, t in events] or "none")
    pairs = {name: f"{a/1000:g}+{b/1000:g} kHz" for name, (a, b) in tone_pairs(cfg).items()}
    print("Expected:", pairs)


def make_claude_composer(cfg):
    from .deliver import ClaudeComposer
    c = cfg.get("claude", {})
    return ClaudeComposer(c.get("window_name", "Claude"), c.get("box_name", "Prompt"), c.get("send_name", "Send"))


def make_composer(cfg):
    """Where the text goes: Claude, the window in front, or auto ([target] in config.toml)."""
    from .active import ActiveWindowTyper, TargetRouter
    t = cfg.get("target", {})
    active = ActiveWindowTyper(send_key=t.get("send_key", "enter"), send_keys=dict(t.get("send_keys", {})),
                               trailing_space=bool(t.get("trailing_space", True)))
    undo_window = float(cfg.get("behaviour", {}).get("undo_window_s", 60))
    return TargetRouter(t.get("mode", "claude"), make_claude_composer(cfg), active, undo_window_s=undo_window,
                        follow_start=t.get("paste_into", "start") == "start")


def cmd_test_deliver(cfg, args):
    comp = make_claude_composer(cfg)
    comp.insert(args.text)
    print("Text placed in Claude's message box.")
    if args.send:
        comp.send()
        print("Sent.")


def cmd_test_stt(cfg, args):
    from .audio_utils import clean_speech, rms_dbfs
    from .stt import load_now, make_transcriber
    transcribe = make_transcriber(cfg["stt"])
    where = load_now(transcribe)
    if where:
        print(f"Local model ready, running on: {where}")
    chunks: list = []
    stream, rate = open_stream(cfg, chunks.append, args.device)
    for n in (3, 2, 1):
        print(f"Get ready... {n}", flush=True)
        time.sleep(1)
    print(f"SPEAK NOW ({args.seconds:g} s)", flush=True)
    with stream:
        time.sleep(args.seconds)
    clip = np.concatenate(chunks)
    level, peak = rms_dbfs(clip), float(np.max(np.abs(clip))) if len(clip) else 0.0
    print(f"Done. Level {level:.1f} dBFS, peak {peak:.3f}")
    if peak == 0.0:
        print("The mic sent pure silence: it's muted (headset mute button, Windows input volume, or the app's own mute).")
        return
    if level < -55:
        print("Very quiet. Speak closer or raise the input volume in Windows sound settings.")
    t0 = time.time()
    text = transcribe(clean_speech(clip, rate), 16000)
    print(f"\nTranscript ({time.time() - t0:.2f}s): {text}")


def cmd_run(cfg, args):
    from . import listener
    if not listener.claim():
        print("AGI Talkie is already running (look for its tray icon). Not starting a second copy.", flush=True)
        return
    import pystray

    from .controller import Controller, Settings, State
    from .deliver import fallback
    from .stt import LocalWhisper, load_now, make_transcriber
    from .tones import all_tone_freqs

    from .history import History
    from .icon import draw
    from .popup import Popup

    b = cfg.get("behaviour", {})
    log_path = pathlib.Path(cfg.get("log", {}).get("file", "~/.agitalkie/undelivered.log")).expanduser()
    transcribe = make_transcriber(cfg["stt"])
    composer = make_composer(cfg)
    history = History(pathlib.Path("~/.agitalkie/recent").expanduser(), keep=int(b.get("keep_recent", 10)))

    icons = {st: draw(st.value) for st in State}
    icon = pystray.Icon("agitalkie", icons[State.IDLE], "AGI Talkie: idle")

    def on_state(st):
        popup.show(st.value)
        icon.icon = icons[st]
        icon.title = f"AGI Talkie: {st.value}"

    def log(msg):
        print(time.strftime("%H:%M:%S"), msg, flush=True)

    popup = Popup(enabled=bool(b.get("popup", True)), log=log)
    q: queue.Queue = queue.Queue()
    config_path = pathlib.Path(args.config)
    stream, rate = open_stream_waiting(cfg, q.put, args.device)
    live = {"stream": stream, "det": make_detector(cfg, rate), "cfg": cfg}
    def on_result(audio, audio_rate, text, error):
        history.add(audio, audio_rate, text, error)
        icon.update_menu()

    ctl = Controller(
        Settings(sample_rate=rate, auto_send=bool(b.get("auto_send", False)),
                 max_record_s=float(b.get("max_record_s", 120)), silence_dbfs=float(b.get("silence_dbfs", -55)),
                 notch_freqs=tuple(all_tone_freqs(tone_pairs(cfg)))),
        transcribe, composer, on_state=on_state, on_feedback=beep,
        on_undelivered=lambda text, why: fallback(text, why, log_path), on_result=on_result, log=log)

    stop = threading.Event()
    told_in_tray = threading.Event()
    swap = threading.Lock()

    def pump():
        while not stop.is_set():
            try:
                block = q.get(timeout=0.2)
            except queue.Empty:
                continue
            with swap:
                det = live["det"]
                if len(block) and det.sample_rate != ctl.s.sample_rate:
                    continue  # stale block from a stream that's being replaced
                ctl.audio(block)
                events = det.feed(block)
            for name, _ in events:
                ctl.event(name)

    def apply(new):
        old = live["cfg"]
        nb = new.get("behaviour", {})
        ctl.s.auto_send = bool(nb.get("auto_send", False))
        ctl.s.max_record_s = float(nb.get("max_record_s", 120))
        ctl.s.silence_dbfs = float(nb.get("silence_dbfs", -55))
        ctl.composer.undo_window_s = float(nb.get("undo_window_s", 60))
        history.keep = int(nb.get("keep_recent", 10))
        popup.enabled = bool(nb.get("popup", True))
        if new.get("stt") != old.get("stt"):
            try:
                fresh = make_transcriber(new["stt"])
                load_now(fresh)  # a local model that can't load mustn't replace an engine that works
                ctl.transcribe = fresh
                log(f"speech-to-text: {new['stt'].get('engine', 'groq')}")
            except Exception as e:
                log(f"! kept the previous speech-to-text settings: {e}")
        if new.get("claude") != old.get("claude") or new.get("target") != old.get("target"):
            try:
                ctl.composer = make_composer(new)
                log(f"text goes to {ctl.composer.describe()}")
            except Exception as e:
                log(f"! kept the previous delivery settings: {e}")
        with swap:
            if new.get("audio") != old.get("audio") and not args.device:
                ctl.event("cancel")  # drop a half-finished recording; the input is changing
                live["stream"].close()  # close first: some drivers won't open the same input twice
                try:
                    new_stream, new_rate = open_stream(new, q.put)
                    new_stream.start()
                except BaseException as e:  # find_device raises SystemExit
                    log(f"! couldn't open the new input, going back to the previous one: {e}")
                    new = {**new, "audio": old.get("audio")}
                    new_stream, new_rate = open_stream(old, q.put)
                    new_stream.start()
                live["stream"] = new_stream
                ctl.s.sample_rate = new_rate
                live["det"] = make_detector(new, new_rate)
            if new.get("tones") != old.get("tones"):
                live["det"] = make_detector(new, ctl.s.sample_rate)
                ctl.s.notch_freqs = tuple(all_tone_freqs(tone_pairs(new)))
        live["cfg"] = new
        log("settings applied")

    def load_local_model():
        t0 = time.time()
        try:
            where = load_now(transcribe)
            log(f"local model ready in {time.time() - t0:.1f} s, running on: {where}")
        except Exception as e:
            log(f"! {e}")

    def watch_config():
        last = config_path.stat().st_mtime
        while not stop.wait(1.0):
            try:
                m = config_path.stat().st_mtime
                if m == last:
                    continue
                last = m
                time.sleep(0.2)  # let the writer finish
                apply(load_config(config_path))
            except Exception as e:
                log(f"! couldn't read config.toml: {e}")

    def write_setting(section, key, value):
        import tomlkit
        doc = tomlkit.parse(config_path.read_text(encoding="utf-8"))
        if section not in doc:
            doc[section] = tomlkit.table()
        doc[section][key] = value
        config_path.write_text(tomlkit.dumps(doc), encoding="utf-8")

    def set_target(mode):
        def handler(_icon, _item):
            ctl.composer.mode = mode
            write_setting("target", "mode", mode)  # the config watcher logs and keeps the window in sync
        return handler

    def toggle_auto(_icon, _item):
        ctl.s.auto_send = not ctl.s.auto_send
        write_setting("behaviour", "auto_send", ctl.s.auto_send)  # keep the file (and Settings window) in sync
        log(f"auto-send {'on' if ctl.s.auto_send else 'off'}")

    def open_settings(_icon, _item):
        import subprocess
        window = subprocess.Popen([sys.executable, "-m", "agitalkie", "--config", str(config_path), "settings"],
                                  cwd=str(ROOT), creationflags=subprocess.CREATE_NO_WINDOW)

        def closed():
            window.wait()
            if stop.is_set() or told_in_tray.is_set():
                return
            if listener.is_running(listener.SETTINGS_MUTEX):
                return  # that was an extra click: the window it found is still open
            told_in_tray.set()  # once per run is enough
            log("Settings closed; still running in the tray")
            icon.notify("Still running here in the tray. Right-click the icon to quit.", "AGI Talkie")
        threading.Thread(target=closed, daemon=True).start()

    def use_recent(entry):
        def handler(_icon, _item):
            if entry.text:
                import pyperclip
                pyperclip.copy(entry.text)
                log(f"copied to clipboard: {entry.text}")
                beep("sent")
                return

            def retry():  # never transcribed (e.g. network down): try again, then copy
                try:
                    audio, audio_rate = history.audio(entry)
                    text = ctl.transcribe(audio, audio_rate).strip()
                except Exception as e:
                    log(f"! transcribing again failed: {e}")
                    beep("error")
                    return
                history.set_text(entry, text or None, None if text else "no words recognised")
                icon.update_menu()
                if text:
                    import pyperclip
                    pyperclip.copy(text)
                    log(f"transcribed again, copied to clipboard: {text}")
                    beep("sent")
            threading.Thread(target=retry, daemon=True).start()
        return handler

    def recent_items():
        if not history.entries:
            yield pystray.MenuItem("(nothing yet)", None, enabled=False)
            return
        for e in history.entries:
            yield pystray.MenuItem(e.label(), use_recent(e))
        yield pystray.Menu.SEPARATOR
        yield pystray.MenuItem("Open recordings folder", lambda i, it: __import__("os").startfile(history.folder))
        yield pystray.MenuItem("Clear", lambda i, it: (history.clear(), icon.update_menu()))

    def open_log(_icon, _item):
        import os
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.touch(exist_ok=True)
        os.startfile(log_path)

    def quit_(_icon, _item):
        stop.set()
        icon.stop()

    icon.menu = pystray.Menu(
        pystray.MenuItem("Settings…", open_settings, default=True),
        pystray.MenuItem("Type into", pystray.Menu(
            pystray.MenuItem("Claude", set_target("claude"), radio=True,
                             checked=lambda item: ctl.composer.mode == "claude"),
            pystray.MenuItem("The window in front", set_target("active"), radio=True,
                             checked=lambda item: ctl.composer.mode == "active"),
            pystray.MenuItem("Auto (Claude when it's in front)", set_target("auto"), radio=True,
                             checked=lambda item: ctl.composer.mode == "auto"),
        )),
        pystray.MenuItem("Recent dictations (click to copy)", pystray.Menu(recent_items)),
        pystray.MenuItem("Send when I let go (auto-send)", toggle_auto, checked=lambda item: ctl.s.auto_send),
        pystray.MenuItem("Open undelivered log", open_log),
        pystray.MenuItem("Quit", quit_),
    )
    stream.start()
    threading.Thread(target=pump, daemon=True).start()
    threading.Thread(target=watch_config, daemon=True).start()
    if isinstance(transcribe, LocalWhisper):
        log("loading the local speech model (the first time, it's downloaded: about 1.6 GB)")
        threading.Thread(target=load_local_model, daemon=True).start()
    log(f"Ready. Engine: {cfg['stt'].get('engine', 'groq')}. Text goes to {ctl.composer.describe()}. "
        f"Auto-send: {ctl.s.auto_send}. "
        "Click the tray icon for Settings; right-click it to quit.")
    try:
        icon.run()
    except KeyboardInterrupt:
        pass
    stop.set()
    live["stream"].close()


LOG_FILE = pathlib.Path("~/.agitalkie/agitalkie.log").expanduser()


def _log_to_file_if_no_console():
    """Started at login with pythonw there's no console: send output to ~/.agitalkie/agitalkie.log instead."""
    if sys.stdout is not None:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        return
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    if LOG_FILE.exists() and LOG_FILE.stat().st_size > 1_000_000:
        LOG_FILE.replace(LOG_FILE.with_suffix(".old.log"))  # keep it small: one old copy
    f = LOG_FILE.open("a", encoding="utf-8", buffering=1)
    f.write(f"\n--- AGI Talkie started {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
    sys.stdout = sys.stderr = f


def open_stream_waiting(cfg, on_block, device, wait_s: float = 120.0):
    """At login the audio device can take a while to appear: keep trying for `wait_s`."""
    deadline = time.time() + wait_s
    while True:
        try:
            return open_stream(cfg, on_block, device)
        except BaseException as e:  # find_device raises SystemExit
            if isinstance(e, KeyboardInterrupt) or time.time() > deadline:
                raise
            print(time.strftime("%H:%M:%S"), f"waiting for the audio input: {e}", flush=True)
            time.sleep(5)


def main(argv=None):
    _log_to_file_if_no_console()
    p = argparse.ArgumentParser(prog="agitalkie")
    p.add_argument("--config", default=str(ROOT / "config.toml"))
    p.add_argument("--device", help="override the input device name from config")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("devices")
    sub.add_parser("monitor")
    d = sub.add_parser("test-deliver"); d.add_argument("text"); d.add_argument("--send", action="store_true")
    s = sub.add_parser("test-stt"); s.add_argument("--seconds", type=float, default=4.0)
    sub.add_parser("settings")
    g = sub.add_parser("diagnose"); g.add_argument("--seconds", type=float, default=10.0)
    args = p.parse_args(argv)
    if args.cmd == "settings":
        from .settings import run_settings
        return run_settings(ensure_config(pathlib.Path(args.config)))
    cfg = load_config(pathlib.Path(args.config))
    {"devices": cmd_devices, "monitor": cmd_monitor, "test-deliver": cmd_test_deliver,
     "test-stt": cmd_test_stt, "diagnose": cmd_diagnose, None: cmd_run}[args.cmd](cfg, args)


if __name__ == "__main__":
    main()
