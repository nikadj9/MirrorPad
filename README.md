# MirrorPad

Read this in [Russian](README.ru.md)

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)

Mirror iPad screen to a Windows PC — wirelessly over AirPlay or over a USB cable. A small Tkinter control panel launches and supervises the receiver, applies presets, and gets out of the way.

## Features

- **Two mirroring modes**: wireless AirPlay (UxPlay receiver bundled in `engine/`) and wired USB (pymobiledevice3 developer services).
- **Auto-start and auto-revive**: the AirPlay receiver is launched by the panel and restarted automatically if it crashes.
- **Presets**: Drawing, Text, Movies — resolution/FPS/codec in one click.
- **Monitor selection** for the video window on multi-monitor setups.
- **Screenshots** of the mirrored stream (PNG into `screenshots/`).
- **Audio ducking**: lower the PC volume while mirroring.
- **Freeze frame**: pause the picture (`Ctrl+Alt+P`) — handy for photos and diagrams.
- **Sleep prevention** while mirroring; removed on exit.
- **Windows toast notifications** on stream start/stop.
- **Autostart with Windows** (HKCU Run, checkbox in the panel).
- **Event log** (`mirrorpad-events.log`) — what happened and when.
- **Audio device selection** for iPad sound output.
- **Global hotkeys** for panel, window mode, and freeze.

## Requirements

- Windows 10/11.
- Python 3.10+ — **only** if you run from source (tkinter is part of the standard library). Not needed for the portable `.exe` build.
- An iPad with iOS/iPadOS.
- For USB mode: iPadOS 17+, **Developer Mode** enabled on the iPad, and Chrome or Edge installed.

## Quick start (from source)

```powershell
git clone https://github.com/nikadj9/MirrorPad.git
cd MirrorPad
pythonw mirrorpad.pyw
```

Or double-click `MirrorPad.cmd`. The AirPlay receiver (`engine/uxplay-windows.exe`) is already in the repository — nothing else to install for wireless mode.

## Wireless (AirPlay) setup

1. Start MirrorPad — the AirPlay receiver launches automatically and advertises itself on your network under the PC's hostname. The panel hides itself once a stream begins — but only if the **Fullscreen** setting is enabled (it is, by default).
2. On the iPad: open **Control Center → Screen Mirroring**.
3. Pick your PC from the list.
4. A couple of seconds later the iPad screen appears on your monitor.

To bring the panel back: `Ctrl+Alt+M` or the "Show window" button in the panel. To stop: "Quit" in the panel — the receiver is closed too.

If the iPad doesn't see the PC: make sure both devices are on the same Wi-Fi network (not a guest network), allow the receiver through the Windows firewall, then press "Apply" to restart the receiver, and toggle Wi-Fi on the iPad.

## Wired (USB) setup

USB mode uses the iOS developer services via [pymobiledevice3](https://github.com/doronz88/pymobiledevice3).

### 1. Create the USB environment

The environment lives in a separate virtual environment next to the program (it is git-ignored and must be created once):

```powershell
python -m venv usb-venv
usb-venv\Scripts\pip install pymobiledevice3
```

### 2. Prepare the iPad

1. Connect the iPad to the PC with a cable.
2. Tap **Trust** on the iPad when prompted.
3. If required, enable **Developer Mode**: Settings → Privacy & Security → Developer Mode. (A passcode must be set on the iPad first; the device reboots after enabling.)

### 3. Start mirroring

In the MirrorPad panel select **USB** connection mode and press **Apply**. The panel then:

- runs `usb-venv\Scripts\python.exe -m pymobiledevice3 --reconnect developer core-device display serve-web --http-port 8099` (output goes to `usb-mode.log`);
- after a short delay opens Chrome or Edge in app mode at `http://127.0.0.1:8099/` in a fullscreen window — that window is your mirrored iPad screen.

Notes:

- Resolution/FPS settings do not apply in USB mode — the device decides the stream parameters.
- Screenshots and freeze are AirPlay-only; in the browser window use F11 to toggle fullscreen.
- If the stream process exits, the panel shows the last error line from `usb-mode.log`.

### 4. Troubleshooting

- Check that the PC sees the iPad at all:

  ```powershell
  usb-venv\Scripts\python -m pymobiledevice3 usbmux list
  ```

  If the device is not listed, reinstall the Apple Devices app (or iTunes) to refresh the USB drivers, then reconnect the cable and re-tap "Trust".
- If the browser window never opens, look at `usb-mode.log` — usually a pairing/Developer Mode issue.

## Hotkeys

| Shortcut | Action |
|---|---|
| `Ctrl+Alt+M` | Show/hide the control panel |
| `Ctrl+Alt+W` | Toggle the video window between fullscreen and windowed |
| `Ctrl+Alt+P` | Freeze / resume the picture |

Note: `Ctrl+Alt+W` is ignored while the picture is frozen (`Ctrl+Alt+P`) — unfreeze first (press `Ctrl+Alt+P` again or click the freeze overlay).

## Settings

Stored in `settings.json` next to the program; changed from the panel, and "Apply" restarts the receiver when stream parameters change.

| Setting | What it does |
|---|---|
| Connection | Wi-Fi (AirPlay) or USB cable |
| Resolution | 1920×1080, 2360×1640, native 2732×2048, or 4K 3840×2160 |
| FPS | 30 / 60 / 120 (120 — iPad Pro only) |
| H.265 | HEVC instead of H.264 — cleaner picture at the same bitrate |
| iPad audio | Stream iPad sound to the PC |
| Fullscreen | Auto-expand the video window |
| Low latency | Disable A/V sync — less lag, slightly jerkier picture |
| Monitor | Which monitor the video window opens on |
| Ducking | Lower PC volume during mirroring |
| Audio device | Output device for iPad sound |

About quality: AirPlay caps the bitrate around 6 Mbit/s, so 2732×2048 looks soft on H.264 and noticeably better on H.265; 4K only makes sense with H.265; for drawing/gaming use 1080p@60 with Low latency; for text use the native resolution.

## Portable .exe and building

One-time build with PyInstaller (needs Python in PATH and network access for pip):

```powershell
powershell -ExecutionPolicy Bypass -File build-exe.ps1
```

The script creates a `build-venv` with PyInstaller, builds a windowed app, and copies `engine/` and `MirrorPad.cmd` next to the executable. The result is the portable folder `dist\MirrorPad` (`MirrorPad.exe` + `engine\` + `MirrorPad.cmd`) — copy it to another PC as-is.

Notes for the portable folder:

- `engine\` must stay next to `MirrorPad.exe` (the build script copies it automatically);
- for USB mode, a `usb-venv\Scripts\python.exe` must exist next to the exe — otherwise the panel reports that USB mode is unavailable (soft fallback, AirPlay keeps working);
- `build\`, `dist\`, and `build-venv\` are not committed to git.

## License and credits

- MirrorPad is licensed under the **GNU GPL v3** — see [LICENSE](LICENSE). The repository ships UxPlay binaries in `engine/`, which are GPLv3, so the whole work is distributed under a compatible license.
- Wireless mirroring is powered by **[UxPlay](https://github.com/antimof/UxPlay)** (copyright FDH2 / antimof) — the open-source AirPlay server that accepts the mirroring connection. The `engine/` folder contains UxPlay Windows binaries (GPLv3).
- USB mode uses **[pymobiledevice3](https://github.com/doronz88/pymobiledevice3)** (GPL-3.0-or-later).