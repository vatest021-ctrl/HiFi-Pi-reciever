<div align="center">

# 🔊 PI-HiFi-Receiver

<img src="hero.png" width="100%" alt="PI-HiFi-Receiver — speakers, Orange Pi, and wireless connections">

**Receptor de audio Hi-Fi en red «headless» y centro multimedia doméstico para Orange Pi 3B (RK3566), y otras SBC con Armbian.**

### 🎧 ¿Tienes altavoces y una Pi? Estás a una instalación de un gran receptor.

Altavoces activos o cualquier amplificador (los pasivos lo necesitan) + una placa de desarrollo = un receptor inalámbrico que reproduce desde **cualquier móvil, Mac u ordenador**: Bluetooth (LDAC/aptX), AirPlay 2, Spotify, DLNA y radio por Internet, con un mando web muy cómodo. Se instala con tres comandos.

Bluetooth A2DP · AirPlay 2 · Spotify Connect · DLNA/UPnP · más de 250 radios de Internet · Navidrome · mando web · Home Assistant

[![Tests](https://github.com/vatest021-ctrl/PI-HiFi-Receiver/actions/workflows/tests.yml/badge.svg)](https://github.com/vatest021-ctrl/PI-HiFi-Receiver/actions/workflows/tests.yml)
[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-blue.svg)](../LICENSE)
![Board](https://img.shields.io/badge/board-Orange%20Pi%203B%20v2.1-orange)
![SoC](https://img.shields.io/badge/SoC-RK3566-blue)

[English](../README.md) · [Русский](README.ru.md) · [中文](README.zh-CN.md) · **Español** · [Deutsch](README.de.md) · [Français](README.fr.md)

<img src="screenshots/mobile-dark.png" width="250" alt="Mando web, tema oscuro"> <img src="screenshots/mobile-light.png" width="250" alt="Mando web, tema claro">

</div>

---

## Qué es

Conecta una Orange Pi 3B a la entrada de línea de tu amplificador estéreo y obtendrás un receptor de audio inalámbrico sin configuración: cualquier móvil, tableta u ordenador de la red puede «reproducir en **HiFi-Receiver**». No hacen falta pantalla ni teclado. Un mando web adaptado al móvil lo controla todo y varios servicios supervisores mantienen el sistema funcionando sin atención.

## Funciones

### Fuentes de audio (nombre en red / Bluetooth: `HiFi-Receiver`)

| Fuente | Detalles |
|---|---|
| **Bluetooth A2DP** | Emparejamiento sin PIN, confianza automática, códecs LDAC / aptX HD / aptX / SBC-XQ / SBC; bloqueo exclusivo: con un dispositivo conectado el adaptador se oculta y rechaza un segundo |
| **AirPlay 2** | `shairport-sync` + `nqptp`, sin pérdidas desde iPhone / iPad / macOS, remuestreo `soxr`, salida por PipeWire |
| **Spotify Connect** | `go-librespot`, 320 kbps, descubrimiento zeroconf, modo invitado (sin vincular cuenta) |
| **UPnP / DLNA** | `gmediarender` + GStreamer, FLAC / WAV / MP3 / AAC desde BubbleUPnP, Symfonium, Hi-Fi Cast, etc. |
| **Radio por Internet** | 251 emisoras seleccionadas en 13 grupos de géneros, favoritas, artista/título ICY y carátula en vivo |
| **Biblioteca local** | Navidrome (`:4533`), explorador de archivos y cola sobre el NVMe, reproducción en el navegador |

### Lógica de audio inteligente (`audio_arbiter.py`)
- **Protección del canal activo**: una fuente que suena no es interrumpida por otra (3 s de margen al cambiar de pista); la intrusa se silencia y se pausa vía API / D-Bus / JSON-RPC.
- **Tiempo de inactividad de 60 s**: una conexión muda o en pausa se cierra automáticamente.
- **Modo noche** con límite de volumen, **atenuación** para avisos por voz (`edge-tts`, caché en NVMe, respaldo sin conexión), **ecualizador de 3 bandas** (PipeWire filter-chain) y **temporizador de apagado** que también apaga el amplificador.

### Mando web (`:8091`)
Panel adaptado al móvil con **tema claro / oscuro / automático**, minirreproductor fijo con volumen, cambio de fuente, gestión de dispositivos Bluetooth, ecualizador, radio, explorador de archivos, mando de Kodi, control de hogar inteligente / TV / proyector, telemetría y registros, códigos QR para invitados y una página a pantalla completa **«Reproduciendo ahora»** (4 temas). Accesible (pestañas ARIA, foco visible, zonas táctiles de 44 px, zoom permitido); pide confirmación en acciones arriesgadas, muestra un aviso sin conexión y admite protección opcional por token.

<p align="center"><img src="screenshots/desktop-media-dark.png" width="48%" alt="Pestaña multimedia y radio"> <img src="screenshots/desktop-audio-light.png" width="48%" alt="Pestaña de audio, tema claro"></p>

### Hogar inteligente (`smarthome_bridge.py`)
Disparo de encendido del amplificador con histéresis (Tuya / SmartLife LAN y nube, webhooks), escenas IR de proyector, control de TV por HDMI-CEC y **MQTT con autodescubrimiento de Home Assistant**.

### Multimedia y descargas
- **Music Grabber** (`:8090`): búsqueda y descarga de YouTube, Spotify y Yandex Music con lista de deseos y reescaneo automático de Navidrome; se frena solo mientras suena Bluetooth.
- **Películas**: streaming con rangos desde el NVMe, envío DLNA a proyector/TV, búsqueda con **Jackett**, descargas con **Transmission**, **TorrServer** opcional e interfaz **Lampa** autoalojada (`/lampa/`).
- **Modos de pantalla**: salvapantallas Aerials con decodificación por hardware (`rkvdec` + `kmssink`, ~8 % de CPU), Kodi GBM, KDE Plasma o totalmente «headless», elegido automáticamente según haya HDMI.

### Fiabilidad
`hifi_watchdog` (reinicio de servicios, control de temperatura / espacio / RAM, alertas por Telegram), `hifi_backup` (copias diarias rotadas de SQLite y configuración), `check_media_health` (auditoría con ffprobe y cuarentena), prioridad de tiempo real para PipeWire y limitación adaptativa de descargas durante el audio Bluetooth.

## Hardware

| | |
|---|---|
| Placa | **Orange Pi 3B v2.1** (RK3566, 2/4/8 GB); la v1.1 necesita su propio device tree y no está probada |
| Bluetooth / Wi-Fi | Ampak **AP6256** (un overlay DT propio sube la UART Bluetooth a 1,5 Mbit/s) |
| Salida de audio | Jack de 3,5 mm, códec **Analog RK809** (o un DAC USB externo; wireplumber ya lo prioriza) |
| Almacenamiento | microSD/eMMC para el sistema, **M.2 NVMe montado en `/mnt/nvme`** para música, películas, cachés y copias |
| Alimentación | USB-C estable de 5 V / 3 A |

> **Memoria:** el conjunto completo (Navidrome, Jackett, Transmission, grabber, Kodi) va bien con **4 GB**. Con **2 GB** conserva solo fuentes de audio, mando web y hogar inteligente.

## Inicio rápido

1. Instala un **Armbian** reciente (Debian/Ubuntu, Orange Pi 3B v2.1) y arranca la placa con red. Monta el NVMe en `/mnt/nvme` (opcional pero recomendable).
2. Instala:
   ```bash
   git clone https://github.com/vatest021-ctrl/PI-HiFi-Receiver.git
   cd PI-HiFi-Receiver
   sudo ./install.sh <usuario-linux>      # por defecto $SUDO_USER
   ```
   El script es idempotente: instala paquetes, compila `nqptp` y `shairport-sync`, descarga `go-librespot`, Navidrome y Jackett, crea el venv del grabber, despliega configuraciones y unidades systemd, y lo arranca todo.
3. Abre **`http://<ip-de-la-placa>:8091`** en el móvil, o busca **HiFi-Receiver** en Bluetooth / AirPlay / Spotify / tu app DLNA.
4. **Reinicia cortando la alimentación una vez** (desconecta el USB-C 5–10 s): en algunos kernels de Armbian el Wi-Fi AP6256 no vuelve tras un `reboot` por software.

## Configuración

| Archivo | Uso |
|---|---|
| `~/.config/hifi-receiver/receiver.env` | URL de servicios, directorios, `RECEIVER_WEB_TOKEN` (plantilla: [`config/receiver.env.example`](../config/receiver.env.example)) |
| `~/.config/hifi-receiver/smarthome.json` | Enchufe del amplificador, MQTT, HDMI-CEC, escenas (plantilla: [`config/smarthome/config.example.json`](../config/smarthome/config.example.json)) |
| `~/.config/hifi-receiver/watchdog.json` | Umbrales del watchdog y credenciales de Telegram (`telegram_bot_token`, `telegram_chat_id`) |
| `~/.config/pipewire/…`, `~/.config/wireplumber/…` | Frecuencia y búferes de PipeWire, EQ, prioridad de salida |

**Token de acceso.** En una red no fiable define `RECEIVER_WEB_TOKEN=<secreto>` en `receiver.env` y reinicia `receiver-web`. Todas las llamadas `POST /api/*` exigirán `Authorization: Bearer <token>`; la interfaz web lo pide una vez y lo recuerda.

## Servicios y puertos

| Servicio | Puerto | Accesible desde |
|---|---|---|
| Mando web + Reproduciendo ahora (`receiver-web`) | 8091 | LAN |
| API del árbitro de audio (`audio-arbiter`) | 3680 | localhost |
| Puente de hogar inteligente (`smarthome-bridge`) | 3681 | localhost |
| Music Grabber (`music-grabber`) | 8090 | LAN |
| Navidrome | 4533 | LAN |
| Jackett / Transmission RPC | 9117 / 9091 | LAN / localhost |
| TorrServer (opcional, no instalado) | 8095 | configurable con `TORRSERVER_URL` |

Los servicios de aplicación se ejecutan como **unidades de usuario de systemd** (`systemctl --user status audio-arbiter receiver-web …`).

## Estructura del repositorio

```
install.sh                 instalador idempotente
scripts/                   árbitro, servidor web, puente domótico, watchdog, copias, envío DLNA, reproductor Aerials…
music-grabber/             servicio de descargas (YouTube / Spotify / Yandex Music)
web/                       index.html (mando) y now-playing.html
config/                    PipeWire, WirePlumber, BlueZ, shairport-sync, go-librespot, overlay DT, 251 emisoras
systemd/                   unidades de sistema y de usuario
tests/                     28 pruebas unitarias/de integración (sin hardware)
docs/                      traducciones, arquitectura, capturas
```

Consulta [`docs/ARCHITECTURE.md`](ARCHITECTURE.md) (en inglés) para ver cómo encajan las piezas.

## Desarrollo

```bash
python3 -m unittest discover -s tests -v    # funciona en Linux y macOS, sin placa
```
La CI comprueba la sintaxis de shell/Python y ejecuta todas las pruebas en cada push. Ver [`CONTRIBUTING.md`](../CONTRIBUTING.md).

## Seguridad y aspectos legales

- El mando **no tiene autenticación por defecto**: válido para una LAN doméstica de confianza; si no, define `RECEIVER_WEB_TOKEN` y no expongas los puertos a Internet.
- Music Grabber, Jackett, Transmission y TorrServer son herramientas de propósito general. **Eres responsable** de cumplir la ley de derechos de autor y las condiciones de los servicios; úsalos solo con contenido sobre el que tengas derechos.
- Este proyecto no está afiliado a Orange Pi, Apple, Spotify, Google ni Yandex. Las marcas pertenecen a sus propietarios.

## Limitaciones conocidas

- La interfaz del mando web ahora admite **ruso e inglés** (detección automática según el navegador y selector `RU / EN` en la cabecera); se agradecen más idiomas.
- Solo se ha probado la Orange Pi 3B **v2.1**; otras placas requieren ajustar el overlay DT y las llamadas al mezclador ALSA de `install.sh`.
- La decodificación de vídeo por hardware (`rkvdec` / `kmssink`) depende de la compilación del kernel de Armbian.
- Licenciado bajo la [GNU General Public License v3.0](../LICENSE).
