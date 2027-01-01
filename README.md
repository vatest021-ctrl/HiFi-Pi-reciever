# PI-HiFi-Receiver — Orange Pi 3B v2.1 Hi-Fi audio receiver / streamer

> **Keywords:** Orange Pi 3B, Raspberry Pi alternative, RK3566, Armbian, Hi-Fi network audio streamer, Bluetooth A2DP sink (LDAC, aptX), AirPlay 2 receiver, Spotify Connect, DLNA/UPnP renderer, internet radio, Navidrome, PipeWire, Home Assistant, MQTT, Kodi, web remote control.
>
> Works on other Rockchip/ARM SBCs with Armbian too (Raspberry Pi, Orange Pi 5, Radxa) after adjusting the device tree overlay and ALSA mixer.

Безакцептный беспроводной аудиоприёмник (без экрана и клавиатуры) для стереоусилителя на базе **Orange Pi 3B v2.1** (RK3566, Ampak AP6256, аудиокодек Analog RK809).

## Поддерживаемые протоколы (имя в сети и Bluetooth: `HiFi-Receiver`)

- **Bluetooth A2DP Sink** (`BlueZ` + `PipeWire` + `bluez_auto_agent.py`):
  - Сопряжение без PIN-кода (`NoInputNoOutput` + автоматический `Trusted=True`).
  - Кодеки: `LDAC`, `aptX HD`, `aptX`, `SBC-XQ`, `SBC`.
  - **Эксклюзивная блокировка:** при подключении устройства адаптер скрывается (`Discoverable=no`, `Pairable=no`), а попытки подключения второго устройства отклоняются, пока первое не отключится.
- **AirPlay 2** (`shairport-sync` 5.6.3 + `nqptp`):
  - Lossless приём с iPhone / iPad / macOS в 1 тап, ресемплер `soxr`, вывод через PipeWire.
- **Spotify Connect** (`go-librespot` v0.10.7):
  - Zeroconf-обнаружение в локальной Wi-Fi сети, 320 kbps, гостевой режим без привязки к одному аккаунту.
- **UPnP / DLNA** (`gmediarender` 0.3 + GStreamer PipeWire):
  - Стриминг FLAC / WAV / MP3 / AAC с Android и ПК (BubbleUPnP, Hi-Fi Cast, Symfonium и др.).
- **Арбитр аудиоканалов** (`audio_arbiter.py`):
  - **Защита активного канала:** пока текущий источник играет (плюс 3 секунды паузы на смену трека), второй источник не перебивает его — автоматически глушится в PipeWire и ставится на паузу по API/D-Bus/JSON-RPC.
  - **Таймаут простоя 60 секунд:** молчащее/поставленное на паузу подключение (Bluetooth, AirPlay, Spotify, DLNA) автоматически отключается через 60 секунд, освобождая приёмник.

## Структура проекта

- `install.sh` — идемпотентный скрипт развёртывания на целевой плате.
- `config/dts/orangepi-3b-bt-speed.dts` — Device Tree Overlay для скорости `1.5 Мбит/с` на Bluetooth UART (`serial@fe650000`, PIO-режим с аппаратным `RTS/CTS` без DMA RX).
- `config/pipewire/10-hifi-receiver.conf` — базовая частота PipeWire `44100 Гц` и увеличенные буферы (`quantum = 2048`, `min-quantum = 1024`).
- `scripts/bluez_auto_agent.py` — D-Bus агент безакцептного сопряжения и эксклюзивной блокировки второго BT-клиента.
- `scripts/audio_arbiter.py` — арбитр активного аудиоканала, таймаут 60 секунд, сбор метаданных «Сейчас играет», ночной лимит громкости, приглушение музыки для TTS/оповещений (PipeWire Ducking, голос `edge-tts` `ru-RU-SvetlanaNeural` с кэшем на NVMe и оффлайн-резервом) и локальное HTTP API (`127.0.0.1:3680`).
- `scripts/receiver_web.py`, `scripts/qr_svg.py`, `web/index.html` и `web/now-playing.html` — веб-пульт управления (`:8091`) и экран «Сейчас играет» (`/now-playing` с 4 переключаемыми темами оформления): управление выходом 3.5 мм, 3-полосный эквалайзер (`config/pipewire/20-hifi-eq.conf`), выбор/включение/отключение всех источников (Bluetooth, AirPlay, Spotify, DLNA, Kodi, Linux TCP), файловый браузер и очередь с `/mnt/nvme`, пульт Kodi/радио, ночной режим, TTS/звонок, управление ТВ/проектором, телеметрия/логи и гостевые QR-коды.
- `scripts/smarthome_bridge.py` и `config/smarthome/config.example.json` — мост Умного дома: триггер питания усилителя (SmartLife/Tuya LAN и Cloud + вебхуки), IR-сцены проектора, управление ТВ по HDMI-CEC и полная поддержка MQTT / Home Assistant Auto-Discovery (`127.0.0.1:3681`).
- `scripts/dlna_cast.py` — потоковая раздача фильмов с NVMe (HTTP Range), поиск по торрент-трекерам через **Jackett** (`:9117`), управление загрузками **Transmission** (`:9091`), LAN-стриминг через **TorrServer** и каст на DLNA-проекторы/ТВ, а также раздача self-hosted интерфейса **Lampa** (`/lampa/`).
- `music-grabber/` (`server.py`, `downloader.py`, `requirements.txt`) — веб-граббер музыки (YouTube, Spotify, Яндекс Музыка) с вишлистом, автосканированием **Navidrome** (`:4533`) и адаптивным троттлингом при активном Bluetooth.
- `scripts/hifi_watchdog.py`, `scripts/hifi_backup.py`, `scripts/check_media_health.py` — надёжность и обслуживание: watchdog-мониторинг с авторестартом и Telegram-алертами, ежедневные ротируемые бэкапы SQLite/конфигов на NVMe, аудит битых медиафайлов через `ffprobe` с карантином.
- `config/radio/` — каталог из 250+ проверенных интернет-радиостанций по жанрам + динамическое «Избранное» и live-метаданные ICY/Radio Record.
- `config/receiver.env.example` — единый шаблон переменных окружения (`~/.config/hifi-receiver/receiver.env`): адреса TorrServer/Jackett/Transmission, пути к NVMe и опциональный токен авторизации `RECEIVER_WEB_TOKEN` для защиты `POST /api/*` в гостевых сетях.
- `scripts/bt_throttle.py` — адаптивный троттлинг фоновых загрузок (до 1 потока и `500K` при активном Bluetooth-аудио).
- `config/bluetooth/main.conf` — конфигурация BlueZ (`Class = 0x20041C`, `ControllerMode = bredr`).
- `config/wireplumber/50-hifi-receiver.conf` — отключение `seat-monitoring` для headless, приоритет кодеков, отключение suspend (`session.suspend-timeout-seconds = 0`), приоритет 3.5 мм RK809 над HDMI и будущий приоритет для внешнего USB-ЦАП.
- `config/shairport-sync/shairport-sync.conf` — конфигурация AirPlay 2 с выводом в PipeWire.
- `config/go-librespot/config.yml` — конфигурация Spotify Connect (`320` kbps, `avahi`, `pulseaudio`).
- `systemd/bluez-auto-agent.service` и `systemd/user/*.service` — юниты автозапуска и автовосстановления.

## Проверка и диагностика на плате

```bash
# Статус Bluetooth и видимости
bluetoothctl show
journalctl -u bluez-auto-agent -f

# Статус PipeWire и активного аудиовыхода (должен быть Analog RK809)
sudo -u v XDG_RUNTIME_DIR=/run/user/1000 wpctl status

# Статус Wi-Fi приёмников и веб-пульта
sudo -u v XDG_RUNTIME_DIR=/run/user/1000 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus \
  systemctl --user status pipewire wireplumber shairport-sync go-librespot gmediarender audio-arbiter receiver-web
```

Веб-пульт управления доступен по адресу `http://<IP_платы>:8091`, экран «Сейчас играет» (4 темы) — `http://<IP_платы>:8091/now-playing`, медиатека Navidrome — `http://<IP_платы>:4533`, каталог Lampa — `http://<IP_платы>:8091/lampa/`.

## Конфигурация и тестирование

Переопределение адресов (TorrServer, Jackett, Transmission), путей хранилища и включение опционального токена `RECEIVER_WEB_TOKEN` задаются в `~/.config/hifi-receiver/receiver.env` (шаблон: `config/receiver.env.example`).

Запуск локального набора автотестов (работает на Linux и macOS без привязки к железу):

```bash
python3 -m unittest discover -s tests -v
```

## Переключение экрана (Auto HDMI / Hardware Aerials / Kodi / KDE Plasma)

По умолчанию при старте платы активен режим **автовыбора по HDMI** (`display-auto.service` → `display-mode auto`):
- **если HDMI-дисплей подключён** — запускается лёгкий аппаратный плеер заставок Aerials (`aerials-player.service`), который декодирует видео `1080p H.264` аппаратным блоком **VPU `rkvdec`** (`/dev/video1`, `v4l2slh264dec`), выводит zero-copy `NV12` прямо на экран (`kmssink`) и кэширует ролики на NVMe (`/mnt/nvme/aerials-cache`, без лагов по Wi‑Fi и при ~8% CPU);
- **если дисплей не подключён** — графика (`aerials-player`, `kodi-gbm`, `sddm`) не запускается вовсе, плата работает как headless-аудиоресивер.

Все аудиосервисы продолжают работать в фоне независимо от режима экрана.

```bash
# Авторежим по наличию HDMI-дисплея сейчас
sudo display-mode auto

# Включить аппаратный Aerials (rkvdec + NVMe кэш)
sudo display-mode aerials

# Временно переключиться на рабочий стол KDE Plasma
sudo display-mode plasma

# Включить полный Kodi GBM
sudo display-mode kodi

# Отключить графику (чистый headless)
sudo display-mode headless

# Изменить режим автозагрузки по умолчанию
sudo display-mode boot-auto     # Hardware Aerials при подключённом HDMI, иначе headless (по умолчанию)
sudo display-mode boot-aerials  # всегда запускать Hardware Aerials
sudo display-mode boot-plasma   # всегда запускать KDE Plasma при старте
sudo display-mode boot-kodi     # всегда запускать Kodi GBM при старте
sudo display-mode boot-headless # всегда без графики
sudo display-mode status        # проверить HDMI, текущий режим и автозагрузку
```

> **Примечание по железу Orange Pi 3B v2.1 (AP6256):** на некоторых ядрах Armbian при мягкой перезагрузке (`sudo reboot`) Wi-Fi модуль AP6256 на шине SDIO может не сброситься; полное снятие и подача питания (USB-C на 5–10 секунд) гарантированно поднимает `wlan0` и все сервисы автоматически.

