# Architecture

PI-HiFi-Receiver is a set of small, single-purpose services glued together by a local HTTP API. Everything is plain Python (standard library, plus `dbus`/`gi` on the board) and systemd.

```mermaid
flowchart LR
  subgraph Sources
    BT[Bluetooth A2DP<br/>BlueZ + bluez_auto_agent]
    AP[AirPlay 2<br/>shairport-sync + nqptp]
    SP[Spotify Connect<br/>go-librespot]
    DL[DLNA / UPnP<br/>gmediarender]
    WEB[Browser / radio / files<br/>receiver_web]
  end
  PW[PipeWire + WirePlumber<br/>EQ filter-chain]
  OUT[(3.5 mm RK809<br/>or USB DAC)]
  ARB[audio_arbiter :3680<br/>leader lock, idle timeout,<br/>ducking, night mode, metadata]
  WUI[receiver_web :8091<br/>web remote + Now Playing]
  SH[smarthome_bridge :3681<br/>amp plug, MQTT/HA, CEC, IR]
  BT & AP & SP & DL --> PW --> OUT
  ARB -- controls / mutes --> PW
  ARB -. D-Bus / JSON-RPC .-> BT & AP & SP & DL
  WUI <--> ARB
  WUI <--> SH
  ARB -- playing? --> SH
  SH --> AMP[Amplifier / TV / projector]
```

## Components

| Component | File | Role |
|---|---|---|
| Audio arbiter | `scripts/audio_arbiter.py` | Decides which source owns the output. Polls PipeWire and each source, mutes intruders, enforces the 60 s idle timeout, night volume cap, ducking for TTS, collects "now playing" metadata and exposes a local HTTP API on `127.0.0.1:3680`. |
| Bluetooth agent | `scripts/bluez_auto_agent.py` | D-Bus agent: PIN-less pairing, auto-trust, exclusive connection lock. |
| Web server | `scripts/receiver_web.py` | Serves `web/`, proxies the arbiter / smart-home / grabber APIs, browser audio streaming (HTTP Range), radio, file browser, EQ, Kodi remote, torrents/DLNA, optional token auth. |
| Smart-home bridge | `scripts/smarthome_bridge.py` | Switches the amplifier on/off (with hysteresis), projector scenes, HDMI-CEC, MQTT + Home Assistant discovery. |
| BT throttle | `scripts/bt_throttle.py` | Lets background downloads back off while Bluetooth audio is active (Wi-Fi and BT share the AP6256 radio). |
| DLNA / torrents | `scripts/dlna_cast.py` | SOAP client for renderers, Jackett search, Transmission and TorrServer clients. |
| Display | `scripts/aerials_player.py`, `scripts/display-mode` | Hardware-decoded screensaver and display-mode switching (auto / aerials / kodi / plasma / headless). |
| Reliability | `scripts/hifi_watchdog.py`, `hifi_backup.py`, `check_media_health.py` | Health checks + alerts, rotated backups, media audit. |
| Music Grabber | `music-grabber/` | Queue-based downloader with a small web API (`:8090`). |

## Bluetooth throughput note

The AP6256 combo chip shares one antenna between Wi-Fi and Bluetooth. `config/dts/orangepi-3b-bt-speed.dts` raises the Bluetooth UART to 1.5 Mbit/s (PIO, hardware RTS/CTS, no RX DMA) and `bt_throttle.py` limits background downloads to one stream at 500 KB/s while Bluetooth audio plays, to avoid dropouts.

## Diagnostics on the board

```bash
# Bluetooth state
bluetoothctl show
journalctl -u bluez-auto-agent -f

# Active PipeWire output (should be "Analog RK809")
sudo -u <user> XDG_RUNTIME_DIR=/run/user/<uid> wpctl status

# User services
sudo -u <user> XDG_RUNTIME_DIR=/run/user/<uid> DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/<uid>/bus \
  systemctl --user status pipewire wireplumber shairport-sync go-librespot gmediarender \
  audio-arbiter receiver-web smarthome-bridge music-grabber navidrome
```

## Display modes

`display-auto.service` runs `display-mode auto` at boot: with an HDMI display connected the hardware Aerials player starts (decoding 1080p H.264 through `rkvdec` / `/dev/video1`, zero-copy NV12 to `kmssink`, clips cached in `/mnt/nvme/aerials-cache`); without one nothing graphical starts and the board stays a pure audio appliance.

```bash
sudo display-mode auto | aerials | plasma | kodi | headless
sudo display-mode boot-auto | boot-aerials | boot-plasma | boot-kodi | boot-headless
sudo display-mode status
```

## Security model

Internal APIs (`:3680`, `:3681`) listen on localhost only. The web remote (`:8091`) and grabber (`:8090`) listen on the LAN. Set `RECEIVER_WEB_TOKEN` to require a bearer token on every `POST /api/*` of the web remote; `GET` endpoints stay open, so this is an access guard for a semi-trusted network, not a substitute for a firewall or VPN.
