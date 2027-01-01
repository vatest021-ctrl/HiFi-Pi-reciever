<div align="center">

# 🔊 PI-HiFi-Receiver

<img src="hero.png" width="100%" alt="PI-HiFi-Receiver — speakers, Orange Pi, and wireless connections">

**Headless-Hi-Fi-Netzwerk-Audioempfänger und Heim-Medienzentrale für den Orange Pi 3B (RK3566) – und andere Armbian-SBCs.**

### 🎧 Lautsprecher und einen Pi zur Hand? Dann bist du eine Installation von einem starken Receiver entfernt.

Aktivboxen oder irgendein Verstärker (Passivboxen brauchen einen) + ein Einplatinencomputer = ein drahtloser Receiver, der von **jedem Smartphone, Mac oder PC** abspielt: Bluetooth (LDAC/aptX), AirPlay 2, Spotify, DLNA und Internetradio – mit einer komfortablen Web-Fernbedienung. Installation in drei Befehlen.

Bluetooth A2DP · AirPlay 2 · Spotify Connect · DLNA/UPnP · über 250 Internetradios · Navidrome · Web-Fernbedienung · Home Assistant

[![Tests](https://github.com/vatest021-ctrl/PI-HiFi-Receiver/actions/workflows/tests.yml/badge.svg)](https://github.com/vatest021-ctrl/PI-HiFi-Receiver/actions/workflows/tests.yml)
[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-blue.svg)](../LICENSE)
![Board](https://img.shields.io/badge/board-Orange%20Pi%203B%20v2.1-orange)
![SoC](https://img.shields.io/badge/SoC-RK3566-blue)

[English](../README.md) · [Русский](README.ru.md) · [中文](README.zh-CN.md) · [Español](README.es.md) · **Deutsch** · [Français](README.fr.md)

<img src="screenshots/mobile-dark.png" width="250" alt="Web-Fernbedienung, dunkles Design"> <img src="screenshots/mobile-light.png" width="250" alt="Web-Fernbedienung, helles Design">

</div>

---

## Worum es geht

Schließe einen Orange Pi 3B an den Line-Eingang deines Stereoverstärkers an, und du erhältst einen drahtlosen Audioempfänger ohne Konfiguration: Jedes Smartphone, Tablet oder jeder PC im Netzwerk kann einfach auf **HiFi-Receiver** abspielen. Bildschirm und Tastatur sind nicht nötig. Eine für Smartphones optimierte Web-Fernbedienung steuert alles, und kleine Überwachungsdienste halten das System unbeaufsichtigt am Laufen.

## Funktionen

### Audioquellen (Netzwerk- und Bluetooth-Name: `HiFi-Receiver`)

| Quelle | Details |
|---|---|
| **Bluetooth A2DP** | Kopplung ohne PIN, automatisches Vertrauen, Codecs LDAC / aptX HD / aptX / SBC-XQ / SBC; exklusive Sperre: Solange ein Gerät verbunden ist, wird der Adapter versteckt und ein zweites Gerät abgelehnt |
| **AirPlay 2** | `shairport-sync` + `nqptp`, verlustfrei von iPhone / iPad / macOS, `soxr`-Resampling, Ausgabe über PipeWire |
| **Spotify Connect** | `go-librespot`, 320 kbit/s, Zeroconf-Erkennung, Gastmodus (keine Kontobindung) |
| **UPnP / DLNA** | `gmediarender` + GStreamer, FLAC / WAV / MP3 / AAC von BubbleUPnP, Symfonium, Hi-Fi Cast usw. |
| **Internetradio** | 251 kuratierte Sender in 13 Genregruppen, Favoriten, Live-ICY-Interpret/Titel und Cover |
| **Lokale Bibliothek** | Navidrome (`:4533`), Dateibrowser und Warteschlange auf dem NVMe-Laufwerk, Wiedergabe im Browser |

### Intelligente Audiologik (`audio_arbiter.py`)
- **Schutz des aktiven Kanals** – eine laufende Quelle wird nicht von einer anderen unterbrochen (3 s Toleranz beim Titelwechsel); der Eindringling wird per API / D-Bus / JSON-RPC stummgeschaltet und pausiert.
- **60 s Leerlauf-Timeout** – eine stille oder pausierte Verbindung wird automatisch getrennt.
- **Nachtmodus** mit Lautstärkebegrenzung, **Ducking** für Sprachansagen (`edge-tts`, NVMe-Cache, Offline-Fallback), **3-Band-Equalizer** (PipeWire filter-chain) und **Sleep-Timer**, der auch den Verstärker abschaltet.

### Web-Fernbedienung (`:8091`)
Mobile-First-Bedienfeld mit **hellem / dunklem / automatischem Design**, fixiertem Mini-Player mit Lautstärke, Quellenwahl, Bluetooth-Geräteverwaltung, Equalizer, Radio, Dateibrowser, Kodi-Fernbedienung, Smart-Home-/TV-/Beamer-Steuerung, Telemetrie und Logs, Gäste-QR-Codes sowie einer Vollbildseite **„Jetzt läuft“** (4 Designs). Barrierefrei (ARIA-Tabs, sichtbarer Fokus, 44-px-Touchflächen, Zoom erlaubt); riskante Aktionen müssen bestätigt werden, bei Verbindungsverlust erscheint ein Hinweisbanner, optional mit Token geschützt.

<p align="center"><img src="screenshots/desktop-media-dark.png" width="48%" alt="Reiter Medien und Radio"> <img src="screenshots/desktop-audio-light.png" width="48%" alt="Audio-Reiter, helles Design"></p>

### Smart Home (`smarthome_bridge.py`)
Einschaltauslöser für den Verstärker mit Hysterese (Tuya / SmartLife LAN und Cloud, Webhooks), IR-Szenen für den Beamer, TV-Steuerung über HDMI-CEC, **MQTT mit Home-Assistant-Autodiscovery**.

### Medien und Downloads
- **Music Grabber** (`:8090`) – Suche und Download von YouTube, Spotify und Yandex Music mit Wunschliste und automatischem Navidrome-Rescan; drosselt sich selbst, während Bluetooth-Audio läuft.
- **Filme** – Range-Streaming vom NVMe, DLNA-Cast auf Beamer/TV, **Jackett**-Suche, **Transmission**-Downloads, optional **TorrServer**, selbst gehostete **Lampa**-Oberfläche (`/lampa/`).
- **Anzeigemodi** – hardwaredekodierter Aerials-Bildschirmschoner (`rkvdec` + `kmssink`, ~8 % CPU), Kodi GBM, KDE Plasma oder komplett headless; automatisch je nach HDMI-Anschluss.

### Zuverlässigkeit
`hifi_watchdog` (Dienstneustarts, Prüfung von Temperatur / Speicherplatz / RAM, Telegram-Warnungen), `hifi_backup` (täglich rotierende SQLite- und Konfigurations-Snapshots), `check_media_health` (ffprobe-Prüfung mit Quarantäne), Echtzeit-Scheduling für PipeWire, adaptive Download-Drosselung bei Bluetooth-Audio.

## Hardware

| | |
|---|---|
| Board | **Orange Pi 3B v2.1** (RK3566, 2/4/8 GB) – v1.1 benötigt einen eigenen Device Tree und ist ungetestet |
| Bluetooth / WLAN | Ampak **AP6256** (eigenes DT-Overlay erhöht die Bluetooth-UART auf 1,5 Mbit/s) |
| Audioausgang | 3,5-mm-Buchse, Codec **Analog RK809** (oder externer USB-DAC – wireplumber bevorzugt ihn bereits) |
| Speicher | microSD/eMMC fürs System, **M.2-NVMe unter `/mnt/nvme`** für Musik, Filme, Caches und Backups |
| Stromversorgung | Stabiles 5 V / 3 A per USB-C |

> **Arbeitsspeicher:** Der komplette Stack (Navidrome, Jackett, Transmission, Grabber, Kodi) läuft mit **4 GB** komfortabel. Bei **2 GB** sollten nur Audioquellen, Web-Fernbedienung und Smart Home aktiv bleiben.

## Schnellstart

1. Aktuelles **Armbian** (Debian/Ubuntu, Orange Pi 3B v2.1) installieren und das Board mit Netzwerk starten. NVMe unter `/mnt/nvme` einhängen (optional, empfohlen).
2. Installation:
   ```bash
   git clone https://github.com/vatest021-ctrl/PI-HiFi-Receiver.git
   cd PI-HiFi-Receiver
   sudo ./install.sh <linux-benutzer>      # Standard: $SUDO_USER
   ```
   Das Skript ist idempotent: Es installiert Pakete, baut `nqptp` und `shairport-sync`, lädt `go-librespot`, Navidrome und Jackett, legt das venv für den Grabber an, verteilt Konfigurationen und systemd-Units und startet alles.
3. Öffne **`http://<board-ip>:8091`** auf dem Smartphone oder suche **HiFi-Receiver** in Bluetooth / AirPlay / Spotify / deiner DLNA-App.
4. **Einmal komplett vom Strom trennen** (USB-C 5–10 s abziehen): Bei manchen Armbian-Kernels kommt das AP6256-WLAN nach einem Soft-`reboot` nicht zurück.

## Konfiguration

| Datei | Zweck |
|---|---|
| `~/.config/hifi-receiver/receiver.env` | Dienst-URLs, Verzeichnisse, `RECEIVER_WEB_TOKEN` (Vorlage: [`config/receiver.env.example`](../config/receiver.env.example)) |
| `~/.config/hifi-receiver/smarthome.json` | Verstärker-Steckdose, MQTT, HDMI-CEC, Szenen (Vorlage: [`config/smarthome/config.example.json`](../config/smarthome/config.example.json)) |
| `~/.config/hifi-receiver/watchdog.json` | Watchdog-Schwellwerte und Telegram-Zugangsdaten (`telegram_bot_token`, `telegram_chat_id`) |
| `~/.config/pipewire/…`, `~/.config/wireplumber/…` | PipeWire-Rate und -Puffer, EQ, Ausgabepriorität |

**Zugriffstoken.** In einem nicht vertrauenswürdigen Netz `RECEIVER_WEB_TOKEN=<Geheimnis>` in `receiver.env` setzen und `receiver-web` neu starten. Danach verlangt jeder `POST /api/*` den Header `Authorization: Bearer <Token>`; die Weboberfläche fragt ihn einmal ab und merkt ihn sich.

## Dienste und Ports

| Dienst | Port | Erreichbar über |
|---|---|---|
| Web-Fernbedienung + Jetzt läuft (`receiver-web`) | 8091 | LAN |
| Audio-Arbiter-API (`audio-arbiter`) | 3680 | localhost |
| Smart-Home-Bridge (`smarthome-bridge`) | 3681 | localhost |
| Music Grabber (`music-grabber`) | 8090 | LAN |
| Navidrome | 4533 | LAN |
| Jackett / Transmission-RPC | 9117 / 9091 | LAN / localhost |
| TorrServer (optional, nicht installiert) | 8095 | über `TORRSERVER_URL` einstellbar |

Die Anwendungsdienste laufen als **systemd-User-Units** (`systemctl --user status audio-arbiter receiver-web …`).

## Repository-Struktur

```
install.sh                 idempotentes Installationsskript
scripts/                   Arbiter, Webserver, Smart-Home-Bridge, Watchdog, Backup, DLNA-Cast, Aerials-Player…
music-grabber/             Download-Dienst (YouTube / Spotify / Yandex Music)
web/                       index.html (Fernbedienung) und now-playing.html
config/                    PipeWire, WirePlumber, BlueZ, shairport-sync, go-librespot, DT-Overlay, 251 Radiosender
systemd/                   System- und User-Units
tests/                     28 Unit-/Integrationstests (keine Hardware nötig)
docs/                      Übersetzungen, Architektur, Screenshots
```

Wie die Teile zusammenspielen, steht in [`docs/ARCHITECTURE.md`](ARCHITECTURE.md) (Englisch).

## Entwicklung

```bash
python3 -m unittest discover -s tests -v    # läuft unter Linux und macOS, ohne Board
```
Die CI prüft bei jedem Push die Shell-/Python-Syntax und führt alle Tests aus. Siehe [`CONTRIBUTING.md`](../CONTRIBUTING.md).

## Sicherheit und rechtliche Hinweise

- Die Fernbedienung hat **standardmäßig keine Authentifizierung** – in einem vertrauenswürdigen Heimnetz in Ordnung, sonst `RECEIVER_WEB_TOKEN` setzen und keine Ports ins Internet freigeben.
- Music Grabber, Jackett, Transmission und TorrServer sind allgemeine Werkzeuge. **Du bist selbst dafür verantwortlich**, Urheberrecht und Nutzungsbedingungen der Dienste einzuhalten; nutze sie nur mit Inhalten, zu denen du berechtigt bist.
- Das Projekt steht in keiner Verbindung zu Orange Pi, Apple, Spotify, Google oder Yandex. Marken gehören ihren jeweiligen Inhabern.

## Bekannte Einschränkungen

- Die Oberfläche der Web-Fernbedienung unterstützt **Russisch und Englisch** (automatisch nach Browsersprache, `RU / EN`-Umschalter oben); weitere Sprachen sind willkommen.
- Getestet ist nur der Orange Pi 3B **v2.1**; andere Boards erfordern Anpassungen am DT-Overlay und an den ALSA-Mixer-Aufrufen in `install.sh`.
- Die Hardware-Videodekodierung (`rkvdec` / `kmssink`) hängt vom Armbian-Kernel-Build ab.
- Lizenziert unter der [GNU General Public License v3.0](../LICENSE).
