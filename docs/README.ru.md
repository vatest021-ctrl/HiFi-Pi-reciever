<div align="center">

# 🔊 PI-HiFi-Receiver

<img src="hero.png" width="100%" alt="PI-HiFi-Receiver — speakers, Orange Pi, and wireless connections">

**Headless Hi-Fi сетевой аудиоресивер и домашний медиацентр на Orange Pi 3B (RK3566) — и других SBC с Armbian.**

### 🎧 Есть акустика и Pi? Значит, вы в одной установке от крутого ресивера.

Активная акустика или любой усилитель (пассивной акустике он нужен) + одноплатный компьютер = беспроводной ресивер, который играет с **любого телефона, Mac или ПК**: Bluetooth (LDAC/aptX), AirPlay 2, Spotify, DLNA и интернет-радио — с удобным веб-пультом. Установка в три команды.

Bluetooth A2DP · AirPlay 2 · Spotify Connect · DLNA/UPnP · 250+ интернет-радиостанций · Navidrome · веб-пульт · Home Assistant

[![Tests](https://github.com/vatest021-ctrl/PI-HiFi-Receiver/actions/workflows/tests.yml/badge.svg)](https://github.com/vatest021-ctrl/PI-HiFi-Receiver/actions/workflows/tests.yml)
[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-blue.svg)](../LICENSE)
![Board](https://img.shields.io/badge/board-Orange%20Pi%203B%20v2.1-orange)
![SoC](https://img.shields.io/badge/SoC-RK3566-blue)

[English](../README.md) · **Русский** · [中文](README.zh-CN.md) · [Español](README.es.md) · [Deutsch](README.de.md) · [Français](README.fr.md)

<img src="screenshots/mobile-dark.png" width="250" alt="Веб-пульт, тёмная тема"> <img src="screenshots/mobile-light.png" width="250" alt="Веб-пульт, светлая тема">

</div>

---

## Что это

Подключите Orange Pi 3B к линейному входу стереоусилителя — и получите беспроводной аудиоприёмник без настройки: с любого телефона, планшета или ПК в сети достаточно выбрать «играть на **HiFi-Receiver**». Экран и клавиатура не нужны. Всем управляет адаптивный веб-пульт, а небольшие сервисы-надзиратели держат систему в рабочем состоянии без вмешательства.

## Возможности

### Источники звука (имя в сети и Bluetooth: `HiFi-Receiver`)

| Источник | Подробности |
|---|---|
| **Bluetooth A2DP** | Сопряжение без PIN, автодоверие, кодеки LDAC / aptX HD / aptX / SBC-XQ / SBC; эксклюзивная блокировка: пока подключено одно устройство, адаптер скрыт и второе не пускается |
| **AirPlay 2** | `shairport-sync` + `nqptp`, lossless с iPhone / iPad / macOS, ресемплер `soxr`, вывод через PipeWire |
| **Spotify Connect** | `go-librespot`, 320 кбит/с, zeroconf, гостевой режим без привязки к аккаунту |
| **UPnP / DLNA** | `gmediarender` + GStreamer, FLAC / WAV / MP3 / AAC из BubbleUPnP, Symfonium, Hi-Fi Cast и др. |
| **Интернет-радио** | 251 проверенная станция в 13 жанровых группах, избранное, live-метаданные ICY и обложки |
| **Локальная медиатека** | Navidrome (`:4533`), файловый браузер и очередь с NVMe, воспроизведение в браузере |

### Умная логика звука (`audio_arbiter.py`)
- **Защита активного канала** — играющий источник не перебивается другим (3 с на смену трека); «нарушитель» глушится и ставится на паузу через API / D-Bus / JSON-RPC.
- **Таймаут простоя 60 с** — молчащее или поставленное на паузу подключение отключается автоматически.
- **Ночной режим** с лимитом громкости, **приглушение** музыки под голосовые оповещения (`edge-tts`, кэш на NVMe, офлайн-резерв), **3-полосный эквалайзер** (PipeWire filter-chain), **таймер сна** с выключением усилителя.

### Веб-пульт (`:8091`)
Адаптивная панель управления со **светлой / тёмной / авто темой**, липким мини-плеером с громкостью, переключением источников, управлением Bluetooth-устройствами, эквалайзером, радио, файловым браузером, пультом Kodi, управлением умным домом / ТВ / проектором, телеметрией и логами, гостевыми QR-кодами и полноэкранной страницей **«Сейчас играет»** (4 темы). Доступность: ARIA-вкладки, видимый фокус, зоны нажатия 44 px, масштабирование включено. Рискованные действия требуют подтверждения, при потере связи показывается баннер, доступна защита токеном.

<p align="center"><img src="screenshots/desktop-media-dark.png" width="48%" alt="Вкладка «Медиа и Радио»"> <img src="screenshots/desktop-audio-light.png" width="48%" alt="Вкладка «Звук», светлая тема"></p>

### Умный дом (`smarthome_bridge.py`)
Триггер питания усилителя с гистерезисом (Tuya / SmartLife LAN и Cloud, вебхуки), ИК-сцены проектора, управление ТВ по HDMI-CEC, **MQTT с автообнаружением Home Assistant**.

### Медиа и загрузки
- **Music Grabber** (`:8090`) — поиск и загрузка с YouTube, Spotify и Яндекс Музыки, вишлист и автоматический рескан Navidrome; сам притормаживает, пока играет Bluetooth.
- **Кино** — потоковая раздача с NVMe, каст на DLNA-проектор/ТВ, поиск **Jackett**, загрузки **Transmission**, опционально **TorrServer**, собственный интерфейс **Lampa** (`/lampa/`).
- **Режимы экрана** — аппаратная заставка Aerials (`rkvdec` + `kmssink`, ~8 % CPU), Kodi GBM, KDE Plasma или полностью headless; выбирается автоматически по наличию HDMI.

### Надёжность
`hifi_watchdog` (перезапуск сервисов, контроль температуры / места / ОЗУ, алерты в Telegram), `hifi_backup` (ежедневные ротируемые снапшоты SQLite и конфигов), `check_media_health` (аудит через ffprobe с карантином), real-time приоритеты PipeWire, адаптивный троттлинг загрузок при Bluetooth-аудио.

## Железо

| | |
|---|---|
| Плата | **Orange Pi 3B v2.1** (RK3566, 2/4/8 ГБ) — v1.1 требует своего device tree и не проверялась |
| Bluetooth / Wi-Fi | Ampak **AP6256** (DT-оверлей разгоняет BT UART до 1,5 Мбит/с) |
| Выход звука | Разъём 3,5 мм, кодек **Analog RK809** (или внешний USB-ЦАП — wireplumber уже настроен отдавать ему приоритет) |
| Накопители | microSD/eMMC под ОС, **M.2 NVMe в `/mnt/nvme`** под музыку, фильмы, кэши и бэкапы |
| Питание | Стабильные 5 В / 3 А по USB-C |

> **Память:** весь стек (Navidrome, Jackett, Transmission, граббер, Kodi) комфортно работает на **4 ГБ**. На **2 ГБ** оставьте источники звука, веб-пульт и умный дом, без медиа-надстроек.

## Быстрый старт

1. Установите свежий **Armbian** (Debian/Ubuntu, Orange Pi 3B v2.1), загрузите плату с доступом в сеть. Примонтируйте NVMe в `/mnt/nvme` (необязательно, но рекомендуется).
2. Установка:
   ```bash
   git clone https://github.com/vatest021-ctrl/PI-HiFi-Receiver.git
   cd PI-HiFi-Receiver
   sudo ./install.sh <пользователь>      # по умолчанию $SUDO_USER
   ```
   Скрипт идемпотентен: ставит пакеты, собирает `nqptp` и `shairport-sync`, скачивает `go-librespot`, Navidrome и Jackett, создаёт venv для граббера, раскладывает конфиги и systemd-юниты и запускает всё.
3. Откройте **`http://<IP-платы>:8091`** на телефоне или найдите **HiFi-Receiver** в Bluetooth / AirPlay / Spotify / DLNA-приложении.
4. **Один раз полностью обесточьте плату** (отключите USB-C на 5–10 с): на некоторых ядрах Armbian Wi-Fi AP6256 не поднимается после мягкой перезагрузки `reboot`.

## Настройка

| Файл | Назначение |
|---|---|
| `~/.config/hifi-receiver/receiver.env` | Адреса сервисов, каталоги, `RECEIVER_WEB_TOKEN` (шаблон: [`config/receiver.env.example`](../config/receiver.env.example)) |
| `~/.config/hifi-receiver/smarthome.json` | Розетка усилителя, MQTT, HDMI-CEC, сцены (шаблон: [`config/smarthome/config.example.json`](../config/smarthome/config.example.json)) |
| `~/.config/hifi-receiver/watchdog.json` | Пороги watchdog и данные Telegram (`telegram_bot_token`, `telegram_chat_id`) |
| `~/.config/pipewire/…`, `~/.config/wireplumber/…` | Частота и буферы PipeWire, эквалайзер, приоритет выходов |

**Токен доступа.** В недоверенной сети задайте `RECEIVER_WEB_TOKEN=<секрет>` в `receiver.env` и перезапустите `receiver-web`. Тогда все `POST /api/*` требуют `Authorization: Bearer <токен>`; веб-пульт запрашивает его один раз и запоминает.

## Сервисы и порты

| Сервис | Порт | Доступ |
|---|---|---|
| Веб-пульт + «Сейчас играет» (`receiver-web`) | 8091 | LAN |
| API арбитра (`audio-arbiter`) | 3680 | localhost |
| Мост умного дома (`smarthome-bridge`) | 3681 | localhost |
| Music Grabber (`music-grabber`) | 8090 | LAN |
| Navidrome | 4533 | LAN |
| Jackett / Transmission RPC | 9117 / 9091 | LAN / localhost |
| TorrServer (опционально, не ставится) | 8095 | задаётся `TORRSERVER_URL` |

Прикладные сервисы работают как **пользовательские юниты systemd** (`systemctl --user status audio-arbiter receiver-web …`).

## Структура репозитория

```
install.sh                 идемпотентный установщик
scripts/                   арбитр, веб-сервер, мост умного дома, watchdog, бэкапы, DLNA-каст, плеер Aerials…
music-grabber/             сервис загрузки (YouTube / Spotify / Яндекс Музыка)
web/                       index.html (пульт) и now-playing.html
config/                    PipeWire, WirePlumber, BlueZ, shairport-sync, go-librespot, DT-оверлей, 251 радиостанция
systemd/                   системные и пользовательские юниты
tests/                     28 модульных/интеграционных тестов (железо не нужно)
docs/                      переводы, архитектура, скриншоты
```

Подробнее о взаимодействии компонентов — в [`docs/ARCHITECTURE.md`](ARCHITECTURE.md) (на английском).

## Разработка

```bash
python3 -m unittest discover -s tests -v    # работает на Linux и macOS, плата не нужна
```
CI на каждый push проверяет синтаксис shell/Python и запускает весь набор тестов. См. [`CONTRIBUTING.md`](../CONTRIBUTING.md).

## Безопасность и правовые замечания

- **По умолчанию пульт без авторизации** — нормально для доверенной домашней сети; иначе задайте `RECEIVER_WEB_TOKEN` и не открывайте порты в интернет.
- Music Grabber, Jackett, Transmission и TorrServer — универсальные инструменты. **Ответственность за соблюдение авторского права и условий сервисов лежит на вас**; используйте их только с контентом, на который у вас есть права.
- Проект не связан с Orange Pi, Apple, Spotify, Google и Яндексом. Товарные знаки принадлежат их владельцам.

## Известные ограничения

- Интерфейс веб-пульта поддерживает **русский и английский** (определяется автоматически по браузеру, переключатель `RU / EN` в шапке); переводы на другие языки приветствуются.
- Проверялась только Orange Pi 3B **v2.1**; для других плат нужно править DT-оверлей и вызовы ALSA-микшера в `install.sh`.
- Аппаратное декодирование видео (`rkvdec` / `kmssink`) зависит от сборки ядра Armbian.
- Проект распространяется под лицензией [GNU General Public License v3.0](../LICENSE).
