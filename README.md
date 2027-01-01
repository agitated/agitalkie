# AGI Talkie for Windows

Push-to-talk from a Teenage Engineering EP-2350 FX mic into the Claude desktop app on Windows.

The mic works like a walkie-talkie. You squeeze the orange lever and talk. When you let go, the speech is transcribed and the text lands in Claude's message box, or in whichever app you were using. The grey button sends it, and the white button takes it back. You don't have to switch windows.

The mic side and the tone scheme come from [fx-mic-claude](https://github.com/migueldelag/fx-mic-claude) (macOS, MIT). This repo is a separate Windows listener for the same tones.

| Mic action | Tone | What happens |
|---|---|---|
| Squeeze the orange lever | 4.0 + 5.6 kHz | Recording starts (short high beep, red tray icon) |
| Let go of the lever | 4.4 + 6.0 kHz | Transcribes (amber), then the text goes into Claude's box |
| Shake while squeezing | 4.8 + 6.4 kHz | Discards the recording |
| White button | 4.8 + 6.4 kHz | **Undo:** removes your last dictation. Press again for the one before. Works for 60 s after a dictation, until you send. If the text hasn't appeared yet, it's dropped. While recording, it discards the recording. |
| Grey button | 5.2 + 6.8 kHz | Sends what's in the box. If a transcription is still running, it sends when that finishes |

<img src="docs/screenshots/settings-gestures.png" alt="AGI Talkie settings window, Gestures tab: what each control on the mic does" width="560">

## 1. Python environment

The project folder's path is too long for Windows to load the audio library from a virtual environment inside it (error 0xce). The environment lives at a short path instead:

```powershell
python -m venv "$env:USERPROFILE\.venvs\agitalkie"
& "$env:USERPROFILE\.venvs\agitalkie\Scripts\python" -m pip install -r requirements.txt
```

Run every command below from this folder.

Your settings live in `config.toml`. It's made from `config.example.toml` the first time AGI Talkie runs, and git ignores it, so your word list and device names stay on your computer.

## 2. Groq API key

Create a key at console.groq.com, then save it as a user environment variable. Type it yourself; don't paste it into a chat:

```powershell
[Environment]::SetEnvironmentVariable("GROQ_API_KEY", "<your key>", "User")
```

Open a new terminal afterwards so it picks up the variable. To check speech-to-text with any mic, for example your HyperX:

```powershell
& "$env:USERPROFILE\.venvs\agitalkie\Scripts\python" -m agitalkie --device "HyperX" test-stt --seconds 4
```

## 3. Plug the mic in

The EP-2350 sends audio only through its 3.5 mm line out. USB-C carries power and the file disk.

- Turn the mic's volume knob low. Its line out is hot (about 2 Vrms).
- Your Realtek chip has a **Line In** as well as a **Microphone** input. Line In suits a line-level source better. If you use the mic jack, set Microphone Boost to 0 dB.
- In Windows Sound settings, open that input, then **Advanced**, and **turn off audio enhancements**. Keep **NVIDIA Broadcast** out of the path, because its noise removal strips the marker tones.
- The input must run at 44.1 or 48 kHz.

See what Windows exposes:

```powershell
& "$env:USERPROFILE\.venvs\agitalkie\Scripts\python" -m agitalkie devices
```

`config.toml` defaults to `device = "Realtek"` with `hostapi = "WASAPI"`, which is the Realtek Microphone input. To use Line In, which right now only shows up under WDM-KS, set `device = "Line In"` and `hostapi = "WDM-KS"`.

## 4. Mic-side script (from fx-mic-claude)

The `mic\` folder has Windows versions of fx-mic-claude's mic-side tools. The patch logic is that repo's, copied unchanged into `mic\vendor\` with its MIT license. Connect the mic's USB-C to the PC with a data cable and turn the mic on. An "FX MIC" drive and a COM port appear. Then:

```powershell
& "$env:USERPROFILE\.venvs\agitalkie\Scripts\python" mic\mictool.py ports
& "$env:USERPROFILE\.venvs\agitalkie\Scripts\python" mic\mictool.py build
& "$env:USERPROFILE\.venvs\agitalkie\Scripts\python" mic\mictool.py markers
powershell -ExecutionPolicy Bypass -File mic\install.ps1 install
```

- `ports` lists the serial ports. The mic is the one with Teenage Engineering's USB ID. `build` won't guess: if it can't find that ID, pass `--port COMx` yourself.
- `build` reads TE's startup script off your mic over serial and only reads, then writes the patched copy to `mic\build\fxmic.py`. The patch adds the lever markers and shake-to-cancel, and points the grey button at slot 1 (the send chirp). AGI Talkie's own change on top (`mic\agitalkie_patches.py`) makes the white button, which no longer steps through samples, play the cancel marker: undo. If the mic restarts during the read (fx-mic-claude found some serial line changes reset it), wait for it to boot and run `build` again, adding `--no-dtr` if it keeps happening.
- `markers` generates the four marker sounds as `1.wav`–`4.wav`, at the frequencies in `config.toml`.

**How this mic differs from fx-mic-claude's** (found on 2026-12-16):

- **Its audio only carries tones up to about 7 kHz,** so the markers are at 4–6.8 kHz, not 12–18.5 kHz.
- **Its firmware has a bug in loading `config.json`.** The loader overwrites each sample's play mode, so every sample named in a config falls back to the factory sound (a bell on squeeze, a horn on grey). So no `config.json` is installed. The mic loads `1.wav`–`4.wav` directly instead.
- **New samples only load on a full power-on.** Unplug the USB-C, power off with the small button, then squeeze to start.

| File | Slot | Marker | Tones |
|---|---|---|---|
| `1.wav` | 1 | grey (send) | 5.2 + 6.8 kHz |
| `2.wav` | 2 | shake (cancel) | 4.8 + 6.4 kHz |
| `3.wav` | 3 | squeeze (press) | 4.0 + 5.6 kHz |
| `4.wav` | 4 | let go (release) | 4.4 + 6.0 kHz |
- `install` **backs up the whole mic disk to `mic\backup\` first**, then copies `main.py`, `fxmic.py` and the marker pack. The marker pack **replaces the four sample slots** (horn, applause, bell, beep).

Then eject the drive in Explorer, unplug the USB, power the mic off with the small button above the USB port, and squeeze the lever to start.

To undo it:
- `install.ps1 remove` deletes the two scripts, and the mic's stock startup runs again.
- `install.ps1 restore` puts your backed-up files, including your sample setup, back on the disk.
- If a bad script ever stops the mic from starting, fx-mic-claude's README has a recovery route ("Troubleshooting and recovery").

Don't use `mpremote` on the mic's serial port: it resets the device.

## 5. Tune the tones

```powershell
& "$env:USERPROFILE\.venvs\agitalkie\Scripts\python" -m agitalkie monitor
```

Squeeze, let go, shake and press grey, and check that each prints `>>> PRESS`, `>>> RELEASE` and so on. If they're missed, raise the mic's volume a little or lower `min_amplitude` in `config.toml`. If they fire while you're just talking, raise `min_amplitude` or `min_fraction`.

## 6. Test delivery into Claude

Open a session in the Claude desktop app, then:

```powershell
& "$env:USERPROFILE\.venvs\agitalkie\Scripts\python" -m agitalkie test-deliver "hello from agitalkie"
```

The text is added after any draft already in the box. Add `--send` to press Send as well.

## 7. Run it

```powershell
& "$env:USERPROFILE\.venvs\agitalkie\Scripts\python" -m agitalkie
```

- **Tray icon:** an orange walkie-talkie. It turns white on red while recording, on amber while transcribing and on purple after an error.
- **Popup:** a small popup at the bottom right says "Recording: speak now" while you hold the lever, then "Transcribing…". If it doesn't appear, the mic was probably asleep (on batteries it turns off after 20 minutes): squeeze again. Turn the popup off in Settings, under **Gestures**.
- **Tray menu:** **Type into** picks where the text goes (see below). **Send when I let go (auto-send)** turns auto-send on and off, for testing. **Open undelivered log** opens the log. **Quit** stops the listener. Closing the Settings window doesn't: AGI Talkie stays in the tray (and starts there if it wasn't running).
- **Which session gets the text:** the session currently showing in Claude. In split view, it's the pane whose box last had focus.
- **If delivery fails** (Claude closed, no session showing, Claude still replying), the transcript goes to `~/.agitalkie/undelivered.log` and the clipboard, and an error beep plays.

## Typing into other apps

The text can go somewhere other than Claude. Choose under tray menu → **Type into**, or in the Settings window:

| Setting | Where the text goes | Grey button |
|---|---|---|
| **Claude** (default) | Claude's message box, even with Claude in the background | clicks Claude's Send |
| **The window in front** | wherever your cursor is, in any app | presses the send key |
| **Auto** | Claude's box when Claude is in front, otherwise the window in front | either of the above |

How the window-in-front mode works:

- **The text is pasted** with Ctrl+V, followed by a space so the next dictation doesn't run into it. Your clipboard's text is put back afterwards. An image on the clipboard is lost.
- **The text goes to the window you squeezed in.** If you click over to another window while talking or while it transcribes, AGI Talkie switches back to the first one and pastes there. Grey and undo go there too. Set `paste_into = "front"` under `[target]` to paste into whatever is in front instead. Two tabs of one browser count as one window, so this can't switch tabs for you.
- **Grey presses Enter** by default. Apps where Enter only starts a new line get their own key under `[target.send_keys]` in `config.toml`, or **Per-app keys** in Settings. A name ending in `.exe` matches the program; anything else matches text in the window title. It comes set up with Ctrl+Enter for Outlook (classic and new), Outlook on the web and Gmail. Use `none` to make grey do nothing in an app.
- **In a terminal, grey runs what you dictated as a command.** Look before you press it.
- **Undo (white button)** presses Ctrl+Z, or Backspaces in a terminal, where Ctrl+Z means something else.
- **Windows running as administrator** ignore the paste, because Windows blocks other programs from typing into them.

## Recent dictations

The tray menu's **Recent dictations** lists your last 10 dictations. Click one to copy it to the clipboard, for when it went to the wrong place. If speech-to-text failed (no network, say), the entry says so: click it to transcribe the recording again, and the text is copied when it's done.

The recordings are kept as WAV files in `~/.agitalkie/recent/`, with the transcripts in `index.json` there. **Open recordings folder** and **Clear** are in the same menu. Set `keep_recent` under `[behaviour]` to keep more, or `0` to keep none.

## Start at login

```powershell
powershell -ExecutionPolicy Bypass -File .\startup.ps1 install
```

This adds a shortcut to your Windows Startup folder that runs the listener with no console window. You'll see only the tray icon.

- **Log:** the listener's messages go to `~/.agitalkie/agitalkie.log`.
- **Only one copy runs:** starting it by hand while it's already running prints a message and exits.
- **At login:** it waits up to two minutes for the audio input to appear.
- **Check or remove it:** `startup.ps1 status` shows where it points. `startup.ps1 remove` takes it out, or switch it off in Task Manager → Startup apps.

## Settings window

Click the tray icon (or right-click it and choose **Settings…**), or run:

```powershell
powershell -ExecutionPolicy Bypass -File .\agitalkie.ps1 settings
```

It follows Windows' dark or light mode, and has a tab for each part:

- **Gestures:** what each control on the mic does, auto-send, and how long undo works.
- **Where text goes:** Claude, the window in front, or auto; the key grey presses; per-app keys; the space after each dictation.
- **Speech-to-text:** the engine, the language, and the word list for spelling.
- **Mic:** the input device and sample rate. **Test input** shows a live level meter, shows CLIPPING if the level is too hot, and names each gesture as it hears it. Tone sensitivity: raise it if squeezes are missed, lower it if talking sets off events.
- **Recent:** your recent dictations. Copy one, or transcribe a failed one again (the result is copied).
- **API keys:** set or remove the Groq and Deepgram keys. They're saved as Windows user environment variables, never in a file.

Click **Save**, and a running listener applies the changes within a second. No restart is needed.

| Where text goes | Mic | Recent |
|---|---|---|
| <img src="docs/screenshots/settings-where-text-goes.png" alt="Where text goes tab: Claude, the window in front or auto, the grey button's key and per-app keys" width="300"> | <img src="docs/screenshots/settings-mic.png" alt="Mic tab: input device, sample rate, input test meter and tone sensitivity" width="300"> | <img src="docs/screenshots/settings-recent.png" alt="Recent tab: recent dictations with Copy and Transcribe again" width="300"> |

## Switching speech-to-text engine

In `config.toml`, set `[stt] engine`:

- `groq` (default) uses `whisper-large-v3-turbo`. The `prompt` line sets the spelling of the words you use.
- `deepgram` uses Nova-3 with the `keyterms` list. Needs `DEEPGRAM_API_KEY`. Try it if code words keep coming out wrong.
- `local` runs Whisper on your own PC. It's free, needs no key, works offline, and your recordings never leave the computer. Install it with the command below. The first start downloads the model (1.6 GB).

```powershell
& "$env:USERPROFILE\.venvs\agitalkie\Scripts\python" -m pip install -r requirements-local.txt
```

The local engine is best with an NVIDIA card: a dictation takes about 0.1 s on an RTX 4080 Super, but about 5 s on a fast processor without one. If you don't have a card, set `model = "small.en"` under `[stt.local]`. It takes about 1.5 s but makes more mistakes.

## Tests

```powershell
& "$env:USERPROFILE\.venvs\agitalkie\Scripts\python" -m pytest -q tests
```

The tests cover tone detection (including speech that must not trigger anything), the push-to-talk state machine, and removing the tones before speech-to-text. They use synthesized tones, so the real mic's tone levels still need checking with `monitor`.

## License

MIT (see `LICENSE`). `mic\vendor\` is fx-mic-claude's code under its own MIT license.

AGI Talkie isn't made by or affiliated with teenage engineering. Their startup script, samples and manual aren't in this repo: `mictool.py build` reads the script off your own mic and patches it on your computer, and `install.ps1 backup` keeps your mic's original files in `mic\backup\`. Both stay on your computer (`.gitignore` keeps them out of git).
