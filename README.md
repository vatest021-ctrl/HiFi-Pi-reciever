<div align="center">

# 🔊 PI-HiFi-Receiver

<img src="docs/hero.png" width="100%" alt="PI-HiFi-Receiver — speakers, Orange Pi, and wireless connections">

**A headless Hi-Fi network audio receiver & home media hub for Orange Pi 3B (RK3566) — and other Armbian SBCs.**

### 🎧 Got speakers and a Pi? You're one install away from a great receiver.

Active speakers or any amplifier (passive speakers need one) + a single-board computer = a wireless receiver that plays from **any phone, Mac or PC**: Bluetooth (LDAC/aptX), AirPlay 2, Spotify, DLNA and internet radio — with a slick web remote. Three commands to install.

Bluetooth A2DP · AirPlay 2 · Spotify Connect · DLNA/UPnP · 250+ internet radio stations · Navidrome · web remote · Home Assistant

[![Tests](https://github.com/vatest021-ctrl/PI-HiFi-Receiver/actions/workflows/tests.yml/badge.svg)](https://github.com/vatest021-ctrl/PI-HiFi-Receiver/actions/workflows/tests.yml)
[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-blue.svg)](LICENSE)
![Board](https://img.shields.io/badge/board-Orange%20Pi%203B%20v2.1-orange)
![SoC](https://img.shields.io/badge/SoC-RK3566-blue)
![OS](https://img.shields.io/badge/OS-Armbian-lightgrey)
![Python](https://img.shields.io/badge/python-3.10%2B-3776AB)
![Audio](https://img.shields.io/badge/audio-PipeWire-8A2BE2)

**English** · [Русский](docs/README.ru.md) · [中文](docs/README.zh-CN.md) · [Español](docs/README.es.md) · [Deutsch](docs/README.de.md) · [Français](docs/README.fr.md)

<img src="docs/screenshots/mobile-dark.png" width="250" alt="Web remote, dark theme"> <img src="docs/screenshots/mobile-light.png" width="250" alt="Web remote, light theme">

</div>

---

## What it is

Plug an Orange Pi 3B into your stereo amplifier's line-in and it becomes a zero-configuration wireless audio receiver: any phone, tablet or PC on your network can simply "play to **HiFi-Receiver**". No screen or keyboard is needed. A mobile-friendly web remote controls everything, and a set of small supervisor services keeps it running unattended.

## Features

### Audio sources (network name / Bluetooth name: `HiFi-Receiver`)

| Source | Details |
|---|---|
| **Bluetooth A2DP sink** | PIN-less pairing, auto-trust, codecs LDAC / aptX HD / aptX / SBC-XQ / SBC, exclusive lock: while one phone is connected the adapter hides itself and rejects a second one |
| **AirPlay 2** | `shairport-sync` + `nqptp`, lossless from iPhone / iPad / macOS, `soxr` resampling, output via PipeWire |
| **Spotify Connect** | `go-librespot`, 320 kbps, zeroconf discovery, guest mode (no account binding) |
| **UPnP / DLNA** | `gmediarender` + GStreamer, FLAC / WAV / MP3 / AAC from BubbleUPnP, Symfonium, Hi-Fi Cast, etc. |
| **Internet radio** | 251 curated stations in 13 genre groups, favourites, live ICY artist/title + cover art |
| **Local library** | Navidrome (`:4533`) and a file browser/queue over the NVMe drive, in-browser streaming |

### Smart audio logic (`audio_arbiter.py`)
- **Active-channel protection** — a playing source is not interrupted by another one (3 s grace for track changes); the intruder is muted and paused via API / D-Bus / JSON-RPC.
- **60 s idle timeout** — a silent or paused connection is dropped automatically.
- **Night mode** with volume cap, **ducking** for TTS announcements (`edge-tts`, `ru-RU-SvetlanaNeural`, NVMe cache with offline fallback), **3-band EQ** via PipeWire filter-chain, **sleep timer** that can also switch the amplifier off.

### Web remote (`:8091`)
Mobile-first control panel with **light / dark / auto theme**, sticky mini-player with volume, source switching, Bluetooth device management, EQ, radio, file browser, Kodi remote, smart-home / TV / projector control, telemetry and logs, guest QR codes, and a full-screen **Now Playing** page with 4 visual themes. Accessible (ARIA tabs, visible focus, 44 px touch targets, zoom allowed), confirms risky actions, shows an offline banner and can be protected with an optional access token.

<p align="center"><img src="docs/screenshots/desktop-media-dark.png" width="48%" alt="Media & radio tab"> <img src="docs/screenshots/desktop-audio-light.png" width="48%" alt="Audio tab, light theme"></p>

### Smart home (`smarthome_bridge.py`)
Amplifier power trigger with hysteresis (Tuya / SmartLife LAN + Cloud, webhooks), projector IR scenes, TV control over HDMI-CEC, **MQTT with Home Assistant auto-discovery**.

### Media & downloads
- **Music Grabber** (`:8090`) — search/download from YouTube, Spotify and Yandex Music with a wishlist and automatic Navidrome rescan; throttles itself while Bluetooth audio is playing.
- **Movies** — range-streaming from NVMe, DLNA casting to a projector/TV, **Jackett** search, **Transmission** downloads, optional **TorrServer**, self-hosted **Lampa** UI (`/lampa/`).
- **Display modes** — hardware-decoded Aerials screensaver (`rkvdec` + `kmssink`, ~8 % CPU), Kodi GBM, KDE Plasma or fully headless, auto-selected by HDMI presence.

### Reliability
`hifi_watchdog` (service restarts, temperature / free-space / RAM checks, Telegram alerts), `hifi_backup` (daily rotated SQLite + config snapshots), `check_media_health` (ffprobe audit with quarantine), real-time scheduling for PipeWire, adaptive Bluetooth-aware download throttling.

## Hardware

| | |
|---|---|
| Board | **Orange Pi 3B v2.1** (RK3566, 2/4/8 GB) — v1.1 needs its own device-tree and is not tested |
| Bluetooth / Wi-Fi | Ampak **AP6256** (custom DT overlay raises the BT UART to 1.5 Mbit/s) |
| Audio out | 3.5 mm jack, **Analog RK809** codec (or an external USB DAC — wireplumber is pre-configured to prefer it) |
| Storage | microSD/eMMC for the OS, **M.2 NVMe mounted at `/mnt/nvme`** for music, movies, caches and backups |
| Power | Stable 5 V / 3 A USB-C |

> **Memory:** the full stack (Navidrome, Jackett, Transmission, grabber, Kodi) is comfortable on **4 GB**. On **2 GB** keep it to audio sources + web remote + smart home and skip the media extras.

## Quick start

1. Flash a recent **Armbian** (Debian/Ubuntu, Orange Pi 3B v2.1) and boot the board with network access. Mount your NVMe at `/mnt/nvme` (optional but recommended).
2. Install:
   ```bash
   git clone https://github.com/vatest021-ctrl/PI-HiFi-Receiver.git
   cd PI-HiFi-Receiver
   sudo ./install.sh <linux-user>      # defaults to $SUDO_USER
   ```
   The script is idempotent: it installs packages, builds `nqptp` and `shairport-sync`, fetches `go-librespot`, Navidrome and Jackett, sets up the Python venv for the grabber, deploys configs and systemd units and starts everything.
3. Open **`http://<board-ip>:8091`** on your phone, or just look for **HiFi-Receiver** in Bluetooth / AirPlay / Spotify / your DLNA app.
4. **Power-cycle once** (unplug USB-C for 5–10 s) — on some Armbian kernels the AP6256 Wi-Fi does not come back after a soft `reboot`.

## Configuration

| File | Purpose |
|---|---|
| `~/.config/hifi-receiver/receiver.env` | Service URLs, directories, `RECEIVER_WEB_TOKEN` (template: [`config/receiver.env.example`](config/receiver.env.example)) |
| `~/.config/hifi-receiver/smarthome.json` | Amplifier plug, MQTT, HDMI-CEC, scenes (template: [`config/smarthome/config.example.json`](config/smarthome/config.example.json)) |
| `~/.config/hifi-receiver/watchdog.json` | Watchdog thresholds and Telegram credentials |
| `~/.config/pipewire/…`, `~/.config/wireplumber/…` | PipeWire rate/buffers, EQ, output priority |

**Access token.** On an untrusted network set `RECEIVER_WEB_TOKEN=<secret>` in `receiver.env` and restart `receiver-web`. All `POST /api/*` calls then require `Authorization: Bearer <token>`; the web UI asks for it once and remembers it.

## Services and ports

| Service | Port | Bound to |
|---|---|---|
| Web remote + Now Playing (`receiver-web`) | 8091 | LAN |
| Audio arbiter API (`audio-arbiter`) | 3680 | localhost |
| Smart-home bridge (`smarthome-bridge`) | 3681 | localhost |
| Music Grabber (`music-grabber`) | 8090 | LAN |
| Navidrome | 4533 | LAN |
| Jackett / Transmission RPC | 9117 / 9091 | LAN / localhost |
| TorrServer (optional, not installed) | 8095 | configurable via `TORRSERVER_URL` |

Everything except the Bluetooth agent and the display services runs as **systemd user units**, so `systemctl --user status audio-arbiter receiver-web …` (with `XDG_RUNTIME_DIR` set when using `sudo -u`) shows their state.

## Repository layout

```
install.sh                 idempotent installer
scripts/                   arbiter, web server, smart-home bridge, watchdog, backup, DLNA cast, Aerials player…
music-grabber/             downloader service (YouTube / Spotify / Yandex Music)
web/                       index.html (remote) and now-playing.html
config/                    PipeWire, WirePlumber, BlueZ, shairport-sync, go-librespot, DT overlay, 251 radio stations
systemd/                   system and user units
tests/                     28 unit/integration tests (no hardware needed)
docs/                      translations, architecture, screenshots
```

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for how the pieces fit together.

## Development

```bash
python3 -m unittest discover -s tests -v    # runs on Linux and macOS, no board required
```
CI runs shell/Python syntax checks and the whole suite on every push. See [`CONTRIBUTING.md`](CONTRIBUTING.md).

## Security & legal notes

- The remote has **no authentication by default** — fine for a trusted home LAN, otherwise set `RECEIVER_WEB_TOKEN` and do not expose the ports to the internet.
- Music Grabber, Jackett, Transmission and TorrServer are general-purpose tools. **You are responsible** for complying with copyright law and the terms of service of the services you use; use them only with content you are entitled to.
- This project is not affiliated with Orange Pi, Apple, Spotify, Google or Yandex. Trademarks belong to their owners.

## Known limitations

- The web remote UI supports **Russian and English** (auto-detected from the browser with a `RU / EN` switcher in the header); additional UI languages are welcome.
- Only Orange Pi 3B **v2.1** is tested; other boards need adjustments to the DT overlay and the ALSA mixer calls in `install.sh`.
- Hardware video decoding (`rkvdec` / `kmssink`) depends on the Armbian kernel build.
- Licensed under the [GNU General Public License v3.0](LICENSE).
