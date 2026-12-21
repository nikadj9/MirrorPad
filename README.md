# MirrorPad

Read this in [Russian](README.ru.md)

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)

Mirror an iPhone, iPad, or Mac to a Windows PC over AirPlay. iPhone, iPad, and Android can also connect over USB.

## Features

- **Three connection modes**: AirPlay for iPhone, iPad, and Mac, Apple USB through pymobiledevice3, and Android USB through scrcpy.
- **Auto-start and auto-revive**: the AirPlay receiver is launched by the panel and restarted automatically if it crashes.
- **Presets**: Drawing, Text, Movies — resolution/FPS/codec in one click.
- **Monitor selection** for the video window on multi-monitor setups.
- **Screenshots** of the mirrored stream — the "Snapshot" button saves PNG files to the `screenshots/` folder next to MirrorPad.exe.
- **Audio ducking**: lower the PC volume while mirroring.
- **Freeze frame**: pause the picture (`Ctrl+Alt+P`) — handy for photos and diagrams.
- **Sleep prevention** while mirroring; removed on exit.
- **Windows toast notifications** on stream start/stop.
- **Autostart with Windows** (HKCU Run, checkbox in the panel).
- **Event log** (`mirrorpad-events.log`) — what happened and when.
- **Audio device selection** for iPad sound output.
- **Global hotkeys** for panel, window mode, and freeze.

## Requirements

- Windows 10/11 x64 on the receiving PC.
- AirPlay requires an iPhone, iPad, or Mac on the same local network.
- Apple USB requires iOS/iPadOS 17+ with Developer Mode, Chrome or Edge, and a working Apple USB driver. The release includes Python.
- Android USB requires Android 5.0+ and USB debugging. Audio forwarding is available from Android 11.

## Download & run

1. Download the latest release — `MirrorPad-windows.zip` — from the [Releases page](https://github.com/nikadj9/MirrorPad/releases/latest).
2. Unzip it to any folder. The folder is fully portable — you can keep it on a USB stick.
3. Run `MirrorPad.exe`. There is nothing to install.

> **SmartScreen:** the executable is not code-signed, so on the first launch Windows may show "Windows protected your PC" — click **More info** → **Run anyway**.

## Wireless (AirPlay) setup

1. Select **Wi-Fi (AirPlay)** in MirrorPad. The receiver appears under the PC's hostname. With **Fullscreen** enabled, the panel hides when streaming starts.
2. On your iPhone, iPad, or Mac, open **Control Center → Screen Mirroring**.
3. Pick your PC from the list.
4. The shared screen appears on your monitor.

To bring the panel back: `Ctrl+Alt+M` or the "Show window" button in the panel. To stop: "Quit" in the panel — the receiver is closed too.

If the iPad doesn't see the PC: make sure both devices are on the same Wi-Fi network (not a guest network), allow the receiver through the Windows firewall, then press "Reconnect" to restart the receiver, and toggle Wi-Fi on the iPad.

## iPhone and iPad over USB

1. Connect the device with a data cable, unlock it, and trust the PC when prompted.
2. Enable Developer Mode under Settings → Privacy & Security.
3. Select **iPhone / iPad · USB** in MirrorPad. The release includes a standalone Python runtime and pymobiledevice3 in `usb-runtime/`.

MirrorPad mounts the Developer Disk Image and opens Chrome or Edge once the local streaming server is ready. The device controls stream resolution and FPS. Use F11 in the browser to toggle fullscreen. See `usb-mode.log` if setup fails. To check whether Windows sees the device, run:

```powershell
.\usb-runtime\python.exe -m pymobiledevice3 usbmux list
```

If the device is missing, verify the cable and the trust prompt, and check the Apple Devices app or Apple's USB driver.

## Android over USB

1. On the phone, enable **Developer options → USB debugging**.
2. Connect a data cable, unlock the phone, and approve the USB debugging prompt.
3. Select **Android · USB** in MirrorPad. If you have connected more than one phone, choose it in the device list.

The panel shows the phone model and video resolution. In windowed mode, the window fits the phone screen’s aspect ratio. Android mode uses the FPS, codec, and audio settings. Clear H.265 if the phone cannot encode HEVC. If the device is missing, check the cable, debugging prompt, and USB driver. See `android-mode.log` for details.

## Building from source

On Windows x64, install Python 3.14 x64 and run `powershell -ExecutionPolicy Bypass -File build-exe.ps1`. The output is `dist/MirrorPad/`, including UxPlay, the standalone Apple USB runtime, and scrcpy. The previous release folder is saved under `build/release/`. To run Apple USB from source without building, create `usb-venv` with `python -m venv usb-venv` and install `pymobiledevice3==11.75.0` into it.

## Hotkeys

| Shortcut | Action |
|---|---|
| `Ctrl+Alt+M` | Show/hide the control panel |
| `Ctrl+Alt+W` | Toggle the video window between fullscreen and windowed |
| `Ctrl+Alt+P` | Freeze / resume the picture |

Note: `Ctrl+Alt+W` is ignored while the picture is frozen (`Ctrl+Alt+P`) — unfreeze first (press `Ctrl+Alt+P` again or click the freeze overlay).

## Settings

MirrorPad saves settings to `settings.json` next to `MirrorPad.exe` and applies changes immediately. Changing stream parameters restarts the receiver. Use **Reconnect** to restart the selected connection manually.

| Setting | What it does |
|---|---|
| Connection | Wi-Fi (AirPlay), Apple USB, or Android USB |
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

## License and credits

- MirrorPad is licensed under the **GNU GPL v3** — see [LICENSE](LICENSE). The release ships UxPlay binaries in `engine/`, which are GPLv3, so the whole work is distributed under a compatible license.
- Wireless mirroring is powered by **[UxPlay](https://github.com/antimof/UxPlay)** (copyright FDH2 / antimof) — the open-source AirPlay server that accepts the mirroring connection. The `engine/` folder contains UxPlay Windows binaries (GPLv3).
- USB mode uses **[pymobiledevice3](https://github.com/doronz88/pymobiledevice3)** (GPL-3.0-or-later).- Android mirroring uses [scrcpy](https://github.com/Genymobile/scrcpy) (Apache-2.0).
