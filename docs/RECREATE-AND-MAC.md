# Rebuilding AGI Talkie, and porting it to a Mac

Read `README.md` first for how AGI Talkie works and how to set it up.

## Decisions already made (keep unless the user changes them)

- The orange lever is push-to-talk, signalled by marker tones over the 3.5 mm cable (no USB audio from this mic: its USB-C carries only power, a 1 MB FAT disk "FX MIC DISK" and a MicroPython serial REPL).
- Cloud speech-to-text: Groq `whisper-large-v3-turbo` by default; Deepgram Nova-3 as the switch-over; local Whisper (faster-whisper, `large-v3-turbo`) for offline and private use, best with an NVIDIA card. English only.
- Text goes into whichever Claude session is showing, appended to any draft, never sent automatically. Grey sends. `auto_send` exists for testing, off by default.
- Failed delivery: undelivered log + clipboard + error beep. Nothing is ever lost.
- Tray icon colours: grey idle, red recording, amber transcribing, purple error. Click → Settings window; right-click → menu.
- The mic's sample slots are overwritten with markers (originals backed up in `mic/backup/`).

## Rebuild from scratch (either OS)

Each step ends on its check; don't move on until it passes.

1. **Python env** outside long paths, with numpy, sounddevice, httpx, pyperclip, pystray, pillow, tomlkit, pyserial, pytest (+ the OS's UI-automation library). Check: `pytest -q tests` passes.
2. **Audio input.** The mic's line out (TRS) into a line or mic input. Turn off any input processing (Windows enhancements; on Mac, voice isolation / mic modes). Check: `agitalkie.ps1 devices` lists it; `agitalkie.ps1 test-stt` transcribes a sentence without clipping (lower the mic's knob if peak ≈ 1.0).
3. **Speech-to-text key.** User sets `GROQ_API_KEY` themselves. Check: `test-stt` prints a transcript.
4. **Mic script.** `mictool.py build` reads `/rom/main.py` over serial and patches it with `mic/vendor/build_fxmic_script.py` (expect 4 hunks, only `if sam_pos >= 4:` changed). `mictool.py markers` writes `1.wav`–`4.wav`. Install with backup first, no `config.json`, flush, full power cycle. Then `mic/agitalkie_patches.py` (white button = undo). Check: after power-on the white button no longer moves the light, and `diagnose` hears it as cancel.
5. **Markers.** Check: `agitalkie.ps1 diagnose` with three squeeze/let-go pairs and one grey shows exactly `press, release ×3, play`, and no events from talking.
6. **Delivery.** Check: `test-deliver "hello"` appears in Claude's box without focus changing, and the user's draft is preserved.
7. **End to end**, then start-at-login. Check: a real squeeze/talk/let-go lands in Claude; a second launch refuses to start.

## Porting to macOS

fx-mic-claude itself is a macOS project: read its listener for working Mac answers before inventing one. What's platform-specific here, and what replaces it:

| Piece | Windows (now) | Mac |
|---|---|---|
| Audio input | Realtek jack, WASAPI, `hostapi = "WASAPI"` | Recent Macs have a headset (TRRS) jack, not line in: use a USB audio interface or a TRS→TRRS adapter. `hostapi = "Core Audio"`. Grant Microphone permission to the terminal / Python. |
| Delivery `deliver.py` | `uiautomation` on window "Claude", EditControl "Prompt", Button "Send" | Accessibility API (pyobjc `ApplicationServices` AXUIElement, or AppleScript System Events). Inspect Claude's tree with Accessibility Inspector first; element names may differ. Needs Accessibility permission. Keep the same contract: append, never steal focus, `send()` presses Send. |
| Keys `keys.py` | env, then HKCU\Environment via winreg | env, then macOS Keychain (`keyring` package). |
| Single instance | named mutex | lock file with `fcntl.flock` in `~/.agitalkie/`. |
| No-console logging | `pythonw` → `~/.agitalkie/agitalkie.log` | launchd `StandardOutPath` / `StandardErrorPath`. |
| Start at login `startup.ps1` | Startup-folder shortcut | LaunchAgent plist in `~/Library/LaunchAgents`, `RunAtLoad`, `WorkingDirectory` = project. |
| Tray | pystray | pystray works (must run on the main thread on macOS) — or `rumps`. |
| Mic disk `install.ps1` | `F:\`, `Write-VolumeCache` | `/Volumes/FX MIC DISK`, `sync` then `diskutil eject`. Port to a shell or Python script. |
| Serial `mictool.py` | COMx, matched by VID 0x2367 | `/dev/cu.usbmodem*`, same VID match; pyserial is cross-platform. |
| Error beep | `winsound` | `afplay /System/Library/Sounds/Basso.aiff` or `NSBeep`. |
| Launcher `agitalkie.ps1` | PowerShell | a small `AGI Talkie.sh` that activates the venv and runs `python -m agitalkie "$@"`. |

Unchanged on Mac: `tones.py`, `audio_utils.py`, `stt.py`, `controller.py`, `settings.py` (Tk; use a Python build with Tk, e.g. python.org or Homebrew `python-tk`), the tests, the mic script and markers. The marker frequencies may need re-checking with `diagnose`, since a different input path can filter differently.

Mac-port checks: all the rebuild checks above, plus delivery works while another app is focused, and the LaunchAgent starts it after a log out / log in.
