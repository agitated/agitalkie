"""fxmic Settings: a small window for config.toml, a live input meter, and API keys.

python -m fxmic settings      (also: tray icon > Settings...)
A running listener notices the saved file within a second and applies it.
"""
from __future__ import annotations

import math
import pathlib
import queue
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

import numpy as np
import tomlkit

from .audio_utils import rms_dbfs
from .keys import get_key, set_key
from .tones import ToneDetector

ENGINES = {"Groq (cloud, default)": "groq", "Deepgram (cloud)": "deepgram", "Local Whisper (offline)": "local"}
AMP_MAX, AMP_MIN = 0.02, 0.0005  # tone level needed at sensitivity 1 and 10


def sens_to_amp(s: float) -> float:
    return AMP_MAX * (AMP_MIN / AMP_MAX) ** ((s - 1) / 9)


def amp_to_sens(a: float) -> float:
    return 1 + 9 * math.log(max(min(a, AMP_MAX), AMP_MIN) / AMP_MAX) / math.log(AMP_MIN / AMP_MAX)


def list_inputs():
    import sounddevice as sd
    seen, out = set(), []
    for d in sd.query_devices():
        if d["max_input_channels"] <= 0:
            continue
        api = sd.query_hostapis(d["hostapi"])["name"].replace("Windows ", "")
        if (d["name"], api) in seen:
            continue
        seen.add((d["name"], api))
        out.append((f"{d['name']}  —  {api}", d["name"], api))
    return out


class SettingsApp:
    def __init__(self, config_path: pathlib.Path):
        self.path = config_path
        self.doc = tomlkit.parse(config_path.read_text(encoding="utf-8"))
        self.root = tk.Tk()
        self.root.title("fxmic Settings")
        self.root.resizable(False, False)
        self.stream = None
        self.q: queue.Queue = queue.Queue()
        self.det: ToneDetector | None = None
        self._tone_clear = None
        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    # -- layout --------------------------------------------------------------------
    def _build(self):
        a, t, b, s = (self.doc.get(k, {}) for k in ("audio", "tones", "behaviour", "stt"))
        pad = {"padx": 10, "pady": 4}
        f = ttk.Frame(self.root, padding=12)
        f.grid()

        # Input
        box = ttk.LabelFrame(f, text="Mic input", padding=8)
        box.grid(row=0, column=0, sticky="ew", **pad)
        self.inputs = list_inputs()
        labels = [x[0] for x in self.inputs]
        cur = next((x[0] for x in self.inputs
                    if str(a.get("device", "")).lower() in x[1].lower()
                    and str(a.get("hostapi", "")).lower() in x[2].lower()), labels[0] if labels else "")
        self.device = tk.StringVar(value=cur)
        ttk.Label(box, text="Device").grid(row=0, column=0, sticky="w")
        dev = ttk.Combobox(box, textvariable=self.device, values=labels, state="readonly", width=58)
        dev.grid(row=0, column=1, columnspan=3, sticky="w")
        dev.bind("<<ComboboxSelected>>", lambda e: self._restart_meter())
        ttk.Label(box, text="Sample rate").grid(row=1, column=0, sticky="w")
        self.rate = tk.StringVar(value=str(a.get("sample_rate", 48000)))
        r = ttk.Combobox(box, textvariable=self.rate, values=["48000", "44100"], state="readonly", width=8)
        r.grid(row=1, column=1, sticky="w")
        r.bind("<<ComboboxSelected>>", lambda e: self._restart_meter())
        self.meter_btn = ttk.Button(box, text="Test input", command=self.toggle_meter)
        self.meter_btn.grid(row=2, column=0, sticky="w", pady=(6, 0))
        self.level = ttk.Progressbar(box, length=300, maximum=100)
        self.level.grid(row=2, column=1, columnspan=2, sticky="w", pady=(6, 0))
        self.level_txt = ttk.Label(box, text="", width=22)
        self.level_txt.grid(row=2, column=3, sticky="w", pady=(6, 0))
        self.tone_txt = ttk.Label(box, text="Squeeze, release, shake or press grey to see the tones.", foreground="#666")
        self.tone_txt.grid(row=3, column=0, columnspan=4, sticky="w")

        # Push-to-talk
        box = ttk.LabelFrame(f, text="Push-to-talk", padding=8)
        box.grid(row=1, column=0, sticky="ew", **pad)
        self.auto_send = tk.BooleanVar(value=bool(b.get("auto_send", False)))
        ttk.Checkbutton(box, text="Send as soon as I let go of the lever (otherwise the grey button sends)",
                        variable=self.auto_send).grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(box, text="Tone sensitivity").grid(row=1, column=0, sticky="w")
        self.sens = tk.DoubleVar(value=round(amp_to_sens(float(t.get("min_amplitude", 0.003))), 1))
        self._sens_initial = self.sens.get()
        ttk.Scale(box, from_=1, to=10, variable=self.sens, length=260,
                  command=lambda v: self._sens_changed()).grid(row=1, column=1, sticky="w")
        self.sens_txt = ttk.Label(box, width=34)
        self.sens_txt.grid(row=1, column=2, sticky="w")
        self._sens_changed()

        # Where the text goes
        tg = self.doc.get("target", {})
        box = ttk.LabelFrame(f, text="Where the text goes", padding=8)
        box.grid(row=2, column=0, sticky="ew", **pad)
        self.target = tk.StringVar(value=tg.get("mode", "claude"))
        for i, (mode, label) in enumerate([
                ("claude", "Claude's message box (works with Claude in the background)"),
                ("active", "The window in front, wherever the cursor is"),
                ("auto", "Auto: Claude when it's in front, otherwise the window in front")]):
            ttk.Radiobutton(box, text=label, value=mode, variable=self.target).grid(row=i, column=0, columnspan=3, sticky="w")
        ttk.Label(box, text="Grey button presses").grid(row=3, column=0, sticky="w", pady=(6, 0))
        self.send_key = tk.StringVar(value=tg.get("send_key", "enter"))
        ttk.Combobox(box, textvariable=self.send_key, width=14,
                     values=["enter", "ctrl+enter", "shift+enter", "none"]).grid(row=3, column=1, sticky="w", pady=(6, 0))
        ttk.Label(box, text="in the window in front", foreground="#666").grid(row=3, column=2, sticky="w", pady=(6, 0))
        ttk.Label(box, text="Per-app keys\n(app = key, one a line)").grid(row=4, column=0, sticky="nw", pady=(6, 0))
        self.app_keys = tk.Text(box, width=40, height=4, wrap="none", font=("Consolas", 9))
        self.app_keys.insert("1.0", "\n".join(f"{k} = {v}" for k, v in tg.get("send_keys", {}).items()))
        self.app_keys.grid(row=4, column=1, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Label(box, text="An app is a program (outlook.exe) or text in the window title (- Gmail).",
                  foreground="#666").grid(row=5, column=0, columnspan=3, sticky="w")
        self.trailing_space = tk.BooleanVar(value=bool(tg.get("trailing_space", True)))
        ttk.Checkbutton(box, text="Add a space after each dictation", variable=self.trailing_space).grid(
            row=6, column=0, columnspan=3, sticky="w")

        # Speech-to-text
        box = ttk.LabelFrame(f, text="Speech-to-text", padding=8)
        box.grid(row=3, column=0, sticky="ew", **pad)
        eng = s.get("engine", "groq")
        self.engine = tk.StringVar(value=next(k for k, v in ENGINES.items() if v == eng))
        ttk.Label(box, text="Engine").grid(row=0, column=0, sticky="w")
        ttk.Combobox(box, textvariable=self.engine, values=list(ENGINES), state="readonly", width=28).grid(row=0, column=1, sticky="w")
        ttk.Label(box, text="Language").grid(row=0, column=2, sticky="e", padx=(16, 4))
        self.language = tk.StringVar(value=s.get("language", "en"))
        ttk.Entry(box, textvariable=self.language, width=6).grid(row=0, column=3, sticky="w")
        ttk.Label(box, text="Words to spell right\n(comma-separated)").grid(row=1, column=0, sticky="nw", pady=(6, 0))
        self.prompt = tk.Text(box, width=58, height=4, wrap="word", font=("Segoe UI", 9))
        self.prompt.insert("1.0", s.get("prompt", ""))
        self.prompt.grid(row=1, column=1, columnspan=3, sticky="w", pady=(6, 0))

        # API keys
        box = ttk.LabelFrame(f, text="API keys (saved in your Windows user environment, never in files)", padding=8)
        box.grid(row=4, column=0, sticky="ew", **pad)
        self.key_labels = {}
        for i, (name, label) in enumerate([("GROQ_API_KEY", "Groq"), ("DEEPGRAM_API_KEY", "Deepgram")]):
            ttk.Label(box, text=label, width=10).grid(row=i, column=0, sticky="w")
            self.key_labels[name] = ttk.Label(box, width=14)
            self.key_labels[name].grid(row=i, column=1, sticky="w")
            ttk.Button(box, text="Set…", command=lambda n=name, l=label: self.set_key(n, l)).grid(row=i, column=2, padx=4)
            ttk.Button(box, text="Remove", command=lambda n=name, l=label: self.clear_key(n, l)).grid(row=i, column=3)
        self._refresh_keys()

        # Buttons
        row = ttk.Frame(f)
        row.grid(row=5, column=0, sticky="ew", padx=10, pady=(8, 0))
        self.status = ttk.Label(row, text="", foreground="#2a7a2a")
        self.status.pack(side="left")
        ttk.Button(row, text="Close", command=self.close).pack(side="right")
        ttk.Button(row, text="Save", command=self.save).pack(side="right", padx=6)

    # -- helpers -------------------------------------------------------------------
    def _sens_changed(self):
        amp = sens_to_amp(self.sens.get())
        self.sens_txt.config(text=f"{self.sens.get():.1f}  (needs tones ≥ {20*math.log10(amp):.0f} dBFS)")
        if self.det:
            self.det.min_amplitude = amp

    def _refresh_keys(self):
        for name, lbl in self.key_labels.items():
            ok = bool(get_key(name))
            lbl.config(text="✓ set" if ok else "not set", foreground="#2a7a2a" if ok else "#a33")

    def set_key(self, name, label):
        v = simpledialog.askstring(f"{label} API key", f"Paste your {label} API key:", show="•", parent=self.root)
        if v and v.strip():
            set_key(name, v.strip())
            self._refresh_keys()
            self.status.config(text=f"{label} key saved.")

    def clear_key(self, name, label):
        if get_key(name) and messagebox.askyesno("Remove key", f"Remove the saved {label} API key?", parent=self.root):
            set_key(name, "")
            self._refresh_keys()

    def _selected_device(self):
        return next((x for x in self.inputs if x[0] == self.device.get()), None)

    # -- live meter ----------------------------------------------------------------
    def toggle_meter(self):
        if self.stream:
            self._stop_meter()
        else:
            self._start_meter()

    def _restart_meter(self):
        if self.stream:
            self._stop_meter()
            self._start_meter()

    def _start_meter(self):
        import sounddevice as sd
        sel = self._selected_device()
        if not sel:
            return
        _, name, api = sel
        idx = next(i for i, d in enumerate(sd.query_devices())
                   if d["name"] == name and d["max_input_channels"] > 0
                   and sd.query_hostapis(d["hostapi"])["name"].replace("Windows ", "") == api)
        rate = int(self.rate.get())
        from .__main__ import tone_pairs
        self.det = ToneDetector(sample_rate=rate, block_size=int(rate * 0.01), min_amplitude=sens_to_amp(self.sens.get()),
                                tones=tone_pairs(self.doc.unwrap()))
        try:
            self.stream = sd.InputStream(device=idx, samplerate=rate, channels=1, dtype="float32",
                                         blocksize=int(rate * 0.02), callback=lambda d, *_: self.q.put(d[:, 0].copy()))
            self.stream.start()
        except Exception as e:
            self.stream = None
            messagebox.showerror("Can't open input", f"{name} ({api}) at {rate} Hz:\n{e}", parent=self.root)
            return
        self.meter_btn.config(text="Stop test")
        self._poll()

    def _stop_meter(self):
        if self.stream:
            self.stream.close()
        self.stream, self.det = None, None
        self.meter_btn.config(text="Test input")
        self.level["value"] = 0
        self.level_txt.config(text="")

    def _poll(self):
        if not self.stream:
            return
        blocks = []
        while not self.q.empty():
            blocks.append(self.q.get_nowait())
        if blocks:
            x = np.concatenate(blocks)
            db, peak = rms_dbfs(x), float(np.max(np.abs(x)))
            self.level["value"] = max(0, min(100, (db + 80) * 1.25))
            clip = peak > 0.98
            self.level_txt.config(text=f"{db:5.0f} dBFS{'  CLIPPING' if clip else ''}",
                                  foreground="#c00" if clip else "#000")
            for ev, _ in self.det.feed(x):
                names = {"press": "SQUEEZE (start)", "release": "RELEASE (transcribe)",
                         "cancel": "SHAKE (cancel)", "play": "GREY (send)"}
                self.tone_txt.config(text=f"Heard: {names[ev]}", foreground="#1a5fb4")
                if self._tone_clear:
                    self.root.after_cancel(self._tone_clear)
                self._tone_clear = self.root.after(1500, lambda: self.tone_txt.config(text="", foreground="#666"))
        self.root.after(50, self._poll)

    # -- save / close --------------------------------------------------------------
    def _read_app_keys(self) -> dict[str, str] | None:
        from .active import parse_key
        rules = {}
        for n, line in enumerate(self.app_keys.get("1.0", "end").splitlines(), 1):
            if not line.strip() or line.strip().startswith("#"):
                continue
            app, sep, key = line.rpartition("=")
            app, key = app.strip().strip('"'), key.strip().strip('"')
            try:
                if not sep or not app:
                    raise ValueError("write it as  app = key")
                parse_key(key)
            except ValueError as e:
                messagebox.showerror("Per-app keys", f"Line {n}: {line.strip()}\n{e}", parent=self.root)
                return None
            rules[app] = key
        return rules

    def save(self):
        from .active import parse_key
        try:
            parse_key(self.send_key.get())
        except ValueError as e:
            messagebox.showerror("Grey button key", str(e), parent=self.root)
            return
        rules = self._read_app_keys()
        if rules is None:
            return
        sel = self._selected_device()
        d = self.doc
        if "target" not in d:
            d["target"] = tomlkit.table()
        d["target"]["mode"] = self.target.get()
        d["target"]["send_key"] = self.send_key.get().strip().lower()
        d["target"]["trailing_space"] = bool(self.trailing_space.get())
        if dict(d["target"].get("send_keys", {})) != rules:
            keys = tomlkit.table()
            for app, key in rules.items():
                keys[app] = key
            d["target"]["send_keys"] = keys
        if sel:
            d["audio"]["device"] = sel[1]
            d["audio"]["hostapi"] = sel[2]
        d["audio"]["sample_rate"] = int(self.rate.get())
        if abs(self.sens.get() - self._sens_initial) > 1e-6:  # don't rewrite it just from slider rounding
            d["tones"]["min_amplitude"] = round(sens_to_amp(self.sens.get()), 5)
            self._sens_initial = self.sens.get()
        d["behaviour"]["auto_send"] = bool(self.auto_send.get())
        d["stt"]["engine"] = ENGINES[self.engine.get()]
        d["stt"]["language"] = self.language.get().strip() or "en"
        d["stt"]["prompt"] = " ".join(self.prompt.get("1.0", "end").split())
        self.path.write_text(tomlkit.dumps(d), encoding="utf-8")
        self.status.config(text="Saved. A running listener applies it within a second.")

    def close(self):
        self._stop_meter()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def run_settings(config_path: pathlib.Path):
    SettingsApp(config_path).run()
