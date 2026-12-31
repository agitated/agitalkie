"""AGI Talkie Settings: config.toml in tabs, a live input meter, recent dictations and API keys.

python -m agitalkie settings      (also: tray icon > Settings...)
A running listener notices the saved file within a second and applies it.
"""
from __future__ import annotations

import ctypes
import math
import pathlib
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

import numpy as np
import tomlkit

from . import listener
from .audio_utils import rms_dbfs
from .keys import get_key, set_key
from .tones import ToneDetector

ENGINES = {"Groq (cloud, default)": "groq", "Deepgram (cloud)": "deepgram", "Local Whisper (offline)": "local"}
AMP_MAX, AMP_MIN = 0.02, 0.0005  # tone level needed at sensitivity 1 and 10
TITLE = "AGI Talkie Settings"
RECENT = pathlib.Path("~/.agitalkie/recent").expanduser()

GESTURES = [
    ("Squeeze the orange lever", "Start recording"),
    ("Let go", "Transcribe, then type the text"),
    ("White button", "Undo the last dictation (while recording: throw it away)"),
    ("Grey button", "Send (presses Enter, or the app's own send key)"),
    ("Shake while squeezing", "Throw the recording away"),
]
HEARD = {"press": "Squeeze", "release": "Let go", "cancel": "White button / shake", "play": "Grey button"}

GREEN, RED, BLUE = "#3fa34d", "#d9534f", "#3d8bfd"


def sens_to_amp(s: float) -> float:
    return AMP_MAX * (AMP_MIN / AMP_MAX) ** ((s - 1) / 9)


def amp_to_sens(a: float) -> float:
    return 1 + 9 * math.log(max(min(a, AMP_MAX), AMP_MIN) / AMP_MAX) / math.log(AMP_MIN / AMP_MAX)


def windows_dark_mode() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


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
        self.start_on_close = not listener.is_running()
        self.doc = tomlkit.parse(config_path.read_text(encoding="utf-8"))
        self.root = tk.Tk()
        self.root.title(TITLE)
        self.dark = windows_dark_mode()
        self._theme()
        self.stream = None
        self.q: queue.Queue = queue.Queue()
        self.det: ToneDetector | None = None
        self._tone_clear = None
        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.update_idletasks()
        self.root.minsize(self.root.winfo_width(), self.root.winfo_height())

    # -- look ----------------------------------------------------------------------
    def _theme(self):
        try:
            import sv_ttk
            sv_ttk.set_theme("dark" if self.dark else "light")
        except ImportError:  # still works, in the plain Windows look
            pass
        self.muted = "#9a9a9a" if self.dark else "#6b6b6b"
        self.text_bg, self.text_fg = ("#1c1c1c", "#fafafa") if self.dark else ("#ffffff", "#1c1c1c")
        st = ttk.Style()
        st.configure("Title.TLabel", font=("Segoe UI Semibold", 16))
        st.configure("Muted.TLabel", foreground=self.muted)
        st.configure("Key.TLabel", font=("Segoe UI Semibold", 10))
        if self.dark:  # dark title bar to match
            try:
                hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
                on = ctypes.c_int(1)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), ctypes.sizeof(on))
            except Exception:
                pass

    def _text(self, parent, **kw) -> tk.Text:
        return tk.Text(parent, bg=self.text_bg, fg=self.text_fg, insertbackground=self.text_fg,
                       relief="flat", highlightthickness=1, highlightbackground=self.muted, padx=6, pady=4, **kw)

    # -- layout --------------------------------------------------------------------
    def _build(self):
        outer = ttk.Frame(self.root, padding=(16, 12, 16, 12))
        outer.grid(sticky="nsew")
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(1, weight=1)

        head = ttk.Frame(outer)
        head.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        ttk.Label(head, text="AGI Talkie", style="Title.TLabel").pack(side="left")
        ttk.Label(head, text="  push-to-talk from your EP-2350", style="Muted.TLabel").pack(side="left", pady=(6, 0))

        nb = ttk.Notebook(outer)
        nb.grid(row=1, column=0, sticky="nsew")
        for title, build in [("Gestures", self._tab_gestures), ("Where text goes", self._tab_target),
                             ("Speech-to-text", self._tab_stt), ("Mic", self._tab_mic),
                             ("Recent", self._tab_recent), ("API keys", self._tab_keys)]:
            page = ttk.Frame(nb, padding=16)
            page.columnconfigure(0, minsize=170)
            page.columnconfigure(1, weight=1)
            build(page)
            nb.add(page, text=title)
        nb.bind("<<NotebookTabChanged>>", lambda e: self._tab_changed(nb))
        self.nb = nb

        bar = ttk.Frame(outer)
        bar.grid(row=2, column=0, sticky="ew", pady=(12, 0))
        self.status = ttk.Label(bar, text="", foreground=GREEN)
        self.status.pack(side="left")
        ttk.Button(bar, text="Close", command=self.close).pack(side="right")
        ttk.Button(bar, text="Save", style="Accent.TButton", command=self.save).pack(side="right", padx=8)

    def _tab_gestures(self, p):
        ttk.Label(p, text="On the mic", style="Key.TLabel").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        for i, (what, does) in enumerate(GESTURES, 1):
            ttk.Label(p, text=what).grid(row=i, column=0, sticky="w", padx=(0, 24), pady=3)
            ttk.Label(p, text=does, style="Muted.TLabel").grid(row=i, column=1, sticky="w", pady=3)
        b = self.doc.get("behaviour", {})
        ttk.Separator(p).grid(row=10, column=0, columnspan=2, sticky="ew", pady=14)
        self.auto_send = tk.BooleanVar(value=bool(b.get("auto_send", False)))
        ttk.Checkbutton(p, text="Send as soon as I let go (then grey isn't needed)",
                        variable=self.auto_send).grid(row=11, column=0, columnspan=2, sticky="w")
        ttk.Label(p, text="Undo works for").grid(row=12, column=0, sticky="w", pady=(10, 0))
        row = ttk.Frame(p)
        row.grid(row=12, column=1, sticky="w", pady=(10, 0))
        self.undo_s = tk.StringVar(value=str(int(b.get("undo_window_s", 60))))
        ttk.Spinbox(row, from_=10, to=600, increment=10, width=6, textvariable=self.undo_s).pack(side="left")
        ttk.Label(row, text="seconds after a dictation, until you send", style="Muted.TLabel").pack(side="left", padx=8)
        self.popup = tk.BooleanVar(value=bool(b.get("popup", True)))
        ttk.Checkbutton(p, text="Show a popup on screen while recording and transcribing",
                        variable=self.popup).grid(row=13, column=0, columnspan=2, sticky="w", pady=(10, 0))

    def _tab_target(self, p):
        tg = self.doc.get("target", {})
        self.target = tk.StringVar(value=tg.get("mode", "claude"))
        for i, (mode, label) in enumerate([
                ("auto", "Auto: Claude when it's in front, otherwise the window in front"),
                ("claude", "Always Claude's message box (works with Claude in the background)"),
                ("active", "Always the window in front")]):
            ttk.Radiobutton(p, text=label, value=mode, variable=self.target).grid(
                row=i, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Label(p, text="The text goes to the window you squeezed in, even if you click away while talking.",
                  style="Muted.TLabel").grid(row=3, column=0, columnspan=2, sticky="w", pady=(2, 0))
        ttk.Separator(p).grid(row=4, column=0, columnspan=2, sticky="ew", pady=14)

        ttk.Label(p, text="Grey button presses").grid(row=5, column=0, sticky="w", padx=(0, 16))
        self.send_key = tk.StringVar(value=tg.get("send_key", "enter"))
        ttk.Combobox(p, textvariable=self.send_key, width=14,
                     values=["enter", "ctrl+enter", "shift+enter", "none"]).grid(row=5, column=1, sticky="w")
        ttk.Label(p, text="Per-app keys").grid(row=6, column=0, sticky="nw", pady=(10, 0))
        self.app_keys = self._text(p, width=44, height=5, wrap="none", font=("Cascadia Mono", 9))
        self.app_keys.insert("1.0", "\n".join(f"{k} = {v}" for k, v in tg.get("send_keys", {}).items()))
        self.app_keys.grid(row=6, column=1, sticky="ew", pady=(10, 0))
        ttk.Label(p, text="One a line: app = key. An app is a program (outlook.exe) or text in the window "
                          "title (- Gmail).", style="Muted.TLabel", wraplength=460).grid(
            row=7, column=1, sticky="w", pady=(4, 0))
        self.trailing_space = tk.BooleanVar(value=bool(tg.get("trailing_space", True)))
        ttk.Checkbutton(p, text="Add a space after each dictation", variable=self.trailing_space).grid(
            row=8, column=0, columnspan=2, sticky="w", pady=(10, 0))

    def _tab_stt(self, p):
        s = self.doc.get("stt", {})
        eng = s.get("engine", "groq")
        self.engine = tk.StringVar(value=next(k for k, v in ENGINES.items() if v == eng))
        ttk.Label(p, text="Engine").grid(row=0, column=0, sticky="w", padx=(0, 16))
        row = ttk.Frame(p)
        row.grid(row=0, column=1, sticky="w")
        ttk.Combobox(row, textvariable=self.engine, values=list(ENGINES), state="readonly", width=26).pack(side="left")
        ttk.Label(row, text="Language").pack(side="left", padx=(16, 6))
        self.language = tk.StringVar(value=s.get("language", "en"))
        ttk.Entry(row, textvariable=self.language, width=6).pack(side="left")
        ttk.Label(p, text="Words to spell right").grid(row=1, column=0, sticky="nw", pady=(12, 0))
        self.prompt = self._text(p, width=52, height=6, wrap="word", font=("Segoe UI", 10))
        self.prompt.insert("1.0", s.get("prompt", ""))
        self.prompt.grid(row=1, column=1, sticky="ew", pady=(12, 0))
        ttk.Label(p, text="Comma-separated names and jargon you use, so they come out spelled your way.",
                  style="Muted.TLabel").grid(row=2, column=1, sticky="w", pady=(4, 0))

    def _tab_mic(self, p):
        a, t = self.doc.get("audio", {}), self.doc.get("tones", {})
        self.inputs = list_inputs()
        labels = [x[0] for x in self.inputs]
        cur = next((x[0] for x in self.inputs
                    if str(a.get("device", "")).lower() in x[1].lower()
                    and str(a.get("hostapi", "")).lower() in x[2].lower()), labels[0] if labels else "")
        self.device = tk.StringVar(value=cur)
        ttk.Label(p, text="Input").grid(row=0, column=0, sticky="w", padx=(0, 16))
        dev = ttk.Combobox(p, textvariable=self.device, values=labels, state="readonly", width=56)
        dev.grid(row=0, column=1, sticky="ew")
        dev.bind("<<ComboboxSelected>>", lambda e: self._restart_meter())
        ttk.Label(p, text="Sample rate").grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.rate = tk.StringVar(value=str(a.get("sample_rate", 48000)))
        r = ttk.Combobox(p, textvariable=self.rate, values=["48000", "44100"], state="readonly", width=8)
        r.grid(row=1, column=1, sticky="w", pady=(8, 0))
        r.bind("<<ComboboxSelected>>", lambda e: self._restart_meter())
        ttk.Label(p, text="Use the line input the mic's cable is plugged into, with Windows audio enhancements off.",
                  style="Muted.TLabel").grid(row=2, column=1, sticky="w", pady=(4, 0))

        ttk.Separator(p).grid(row=3, column=0, columnspan=2, sticky="ew", pady=14)
        self.meter_btn = ttk.Button(p, text="Test input", command=self.toggle_meter)
        self.meter_btn.grid(row=4, column=0, sticky="w")
        row = ttk.Frame(p)
        row.grid(row=4, column=1, sticky="ew")
        self.level = ttk.Progressbar(row, length=320, maximum=100)
        self.level.pack(side="left", fill="x", expand=True)
        self.level_txt = ttk.Label(row, text="", width=18)
        self.level_txt.pack(side="left", padx=(10, 0))
        self.tone_txt = ttk.Label(p, text="Start the test, then use the mic: each gesture shows up here.",
                                  style="Muted.TLabel")
        self.tone_txt.grid(row=5, column=1, sticky="w", pady=(8, 0))

        ttk.Label(p, text="Tone sensitivity").grid(row=6, column=0, sticky="w", pady=(16, 0))
        row = ttk.Frame(p)
        row.grid(row=6, column=1, sticky="ew", pady=(16, 0))
        self.sens = tk.DoubleVar(value=round(amp_to_sens(float(t.get("min_amplitude", 0.003))), 1))
        self._sens_initial = self.sens.get()
        ttk.Scale(row, from_=1, to=10, variable=self.sens, length=260,
                  command=lambda v: self._sens_changed()).pack(side="left")
        self.sens_txt = ttk.Label(row, style="Muted.TLabel")
        self.sens_txt.pack(side="left", padx=10)
        self._sens_changed()

    def _tab_recent(self, p):
        p.rowconfigure(0, weight=1)
        cols = ("when", "text")
        self.recent = ttk.Treeview(p, columns=cols, show="headings", height=9, selectmode="browse")
        self.recent.heading("when", text="Time")
        self.recent.heading("text", text="Dictation")
        self.recent.column("when", width=60, stretch=False)
        self.recent.column("text", width=480)
        self.recent.grid(row=0, column=0, columnspan=2, sticky="nsew")
        self.recent.bind("<Double-1>", lambda e: self._copy_recent())
        sb = ttk.Scrollbar(p, orient="vertical", command=self.recent.yview)
        sb.grid(row=0, column=2, sticky="ns")
        self.recent.configure(yscrollcommand=sb.set)
        row = ttk.Frame(p)
        row.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        ttk.Button(row, text="Copy", command=self._copy_recent).pack(side="left")
        self.retry_btn = ttk.Button(row, text="Transcribe again", command=self._retranscribe)
        self.retry_btn.pack(side="left", padx=8)
        ttk.Button(row, text="Open folder", command=self._open_recent).pack(side="left")
        ttk.Button(row, text="Refresh", command=self._load_recent).pack(side="right")
        ttk.Label(p, text="Double-click to copy. Recordings are kept on this computer only.",
                  style="Muted.TLabel").grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self._entries = []
        self._load_recent()

    def _tab_keys(self, p):
        p.columnconfigure(0, minsize=0)
        p.columnconfigure(1, weight=0)
        p.columnconfigure(4, weight=1)
        ttk.Label(p, text="Saved in your Windows user environment, never in files.", style="Muted.TLabel").grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 10))
        self.key_labels = {}
        for i, (name, label) in enumerate([("GROQ_API_KEY", "Groq"), ("DEEPGRAM_API_KEY", "Deepgram")], 1):
            ttk.Label(p, text=label, width=10).grid(row=i, column=0, sticky="w", pady=4)
            self.key_labels[name] = ttk.Label(p, width=12)
            self.key_labels[name].grid(row=i, column=1, sticky="w")
            ttk.Button(p, text="Set…", command=lambda n=name, l=label: self.set_key(n, l)).grid(row=i, column=2, padx=6)
            ttk.Button(p, text="Remove", command=lambda n=name, l=label: self.clear_key(n, l)).grid(row=i, column=3)
        self._refresh_keys()

    def _tab_changed(self, nb):
        if nb.tab(nb.select(), "text") == "Recent":
            self._load_recent()
        elif self.stream and nb.tab(nb.select(), "text") != "Mic":
            self._stop_meter()

    # -- helpers -------------------------------------------------------------------
    def _sens_changed(self):
        amp = sens_to_amp(self.sens.get())
        self.sens_txt.config(text=f"{self.sens.get():.1f}   (hears tones ≥ {20*math.log10(amp):.0f} dBFS)")
        if self.det:
            self.det.min_amplitude = amp

    def _refresh_keys(self):
        for name, lbl in self.key_labels.items():
            ok = bool(get_key(name))
            lbl.config(text="✓ set" if ok else "not set", foreground=GREEN if ok else RED)

    def set_key(self, name, label):
        v = simpledialog.askstring(f"{label} API key", f"Paste your {label} API key:", show="•", parent=self.root)
        if v and v.strip():
            set_key(name, v.strip())
            self._refresh_keys()
            self._say(f"{label} key saved.")

    def clear_key(self, name, label):
        if get_key(name) and messagebox.askyesno("Remove key", f"Remove the saved {label} API key?", parent=self.root):
            set_key(name, "")
            self._refresh_keys()

    def _say(self, text, color=GREEN):
        self.status.config(text=text, foreground=color)

    def _selected_device(self):
        return next((x for x in self.inputs if x[0] == self.device.get()), None)

    # -- recent dictations (read-only here: the listener owns the history file) ------
    def _load_recent(self):
        from .history import History
        self._entries = History(RECENT, keep=100).entries
        self.recent.delete(*self.recent.get_children())
        for i, e in enumerate(self._entries):
            text = " ".join(e.text.split()) if e.text else "(not transcribed: select and press Transcribe again)"
            self.recent.insert("", "end", iid=str(i), values=(e.when, text))

    def _picked(self):
        sel = self.recent.selection()
        return self._entries[int(sel[0])] if sel else None

    def _copy_recent(self):
        e = self._picked()
        if e and e.text:
            self.root.clipboard_clear()
            self.root.clipboard_append(e.text)
            self._say("Copied.")
        elif e:
            self._say("Not transcribed yet: press Transcribe again.", RED)

    def _retranscribe(self):
        e = self._picked()
        if not e:
            return
        from .history import History
        from .stt import make_transcriber
        cfg = self.doc.unwrap()
        self.retry_btn.config(state="disabled")
        self._say("Transcribing…", self.muted)

        def work():
            try:
                audio, rate = History(RECENT, keep=100).audio(e)  # saved already cleaned, at 16 kHz
                text, err = make_transcriber(cfg.get("stt", {}))(audio, rate).strip(), None
            except Exception as ex:
                text, err = "", str(ex)
            self.root.after(0, lambda: self._retranscribed(text, err))
        threading.Thread(target=work, daemon=True).start()

    def _retranscribed(self, text, err):
        self.retry_btn.config(state="normal")
        if err or not text:
            self._say(f"Couldn't transcribe: {err or 'no words heard'}", RED)
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self._say(f"Copied: {text[:60]}{'…' if len(text) > 60 else ''}")

    def _open_recent(self):
        import os
        RECENT.mkdir(parents=True, exist_ok=True)
        os.startfile(RECENT)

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
                                  foreground=RED if clip else "")
            for ev, _ in self.det.feed(x):
                self.tone_txt.config(text=f"Heard: {HEARD[ev]}", foreground=BLUE)
                if self._tone_clear:
                    self.root.after_cancel(self._tone_clear)
                self._tone_clear = self.root.after(1500, lambda: self.tone_txt.config(text="", foreground=self.muted))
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
                self.nb.select(1)
                messagebox.showerror("Per-app keys", f"Line {n}: {line.strip()}\n{e}", parent=self.root)
                return None
            rules[app] = key
        return rules

    def save(self):
        from .active import parse_key
        try:
            parse_key(self.send_key.get())
        except ValueError as e:
            self.nb.select(1)
            messagebox.showerror("Grey button key", str(e), parent=self.root)
            return
        try:
            undo_s = max(5, int(float(self.undo_s.get())))
        except ValueError:
            self.nb.select(0)
            messagebox.showerror("Undo", "Undo time must be a number of seconds.", parent=self.root)
            return
        rules = self._read_app_keys()
        if rules is None:
            return
        sel = self._selected_device()
        d = self.doc
        for section in ("target", "audio", "tones", "behaviour", "stt"):
            if section not in d:
                d[section] = tomlkit.table()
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
        d["behaviour"]["undo_window_s"] = undo_s
        d["behaviour"]["popup"] = bool(self.popup.get())
        d["stt"]["engine"] = ENGINES[self.engine.get()]
        d["stt"]["language"] = self.language.get().strip() or "en"
        d["stt"]["prompt"] = " ".join(self.prompt.get("1.0", "end").split())
        self.path.write_text(tomlkit.dumps(d), encoding="utf-8")
        self._say("Saved. The listener applies it within a second.")

    def close(self):
        """Close the window but leave AGI Talkie in the tray. If it wasn't running when the window opened,
        start it. If it was, and has gone since, the user picked Quit: leave it off."""
        self._stop_meter()
        self.root.destroy()
        if self.start_on_close and not listener.is_running():
            listener.start(self.path)

    def run(self):
        self.root.mainloop()


def _show_open_window() -> bool:
    """Bring the Settings window that's already open to the front. False if there isn't one (yet)."""
    from .active import Foreground, activate
    from .deliver import DeliveryError
    hwnd = ctypes.windll.user32.FindWindowW("TkTopLevel", TITLE)
    if not hwnd:
        return False
    try:
        activate(Foreground(hwnd, "", TITLE, "TkTopLevel"))
    except DeliveryError:
        pass  # Windows wouldn't switch to it; it's still open
    return True


def run_settings(config_path: pathlib.Path):
    """One window only. A second click can come before the first window has appeared, so wait for it."""
    deadline = time.time() + 10
    while not listener.claim(listener.SETTINGS_MUTEX):
        if _show_open_window() or time.time() > deadline:
            return
        time.sleep(0.1)
    SettingsApp(config_path).run()
