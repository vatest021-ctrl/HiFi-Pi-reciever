#!/usr/bin/env bash
set -euo pipefail

# Idempotent deployment script for Orange Pi 3B v2.1 Headless HiFi Receiver
# Run on target Orange Pi 3B (Armbian Ubuntu/Debian) as root.

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root: sudo $0 [username]"
  exit 1
fi

AUDIO_USER="${1:-${SUDO_USER:-v}}"
if ! id "${AUDIO_USER}" >/dev/null 2>&1; then
  echo "User '${AUDIO_USER}' does not exist."
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AUDIO_UID="$(id -u "${AUDIO_USER}")"
AUDIO_HOME="$(getent passwd "${AUDIO_USER}" | cut -d: -f6)"

export DEBIAN_FRONTEND=noninteractive

echo "[1/7] Switching to headless boot & configuring user linger..."
systemctl set-default multi-user.target
systemctl stop sddm 2>/dev/null || true
loginctl enable-linger "${AUDIO_USER}"
usermod -aG audio,bluetooth "${AUDIO_USER}"

mkdir -p "${AUDIO_HOME}/.config"
cat <<'EOF' > "${AUDIO_HOME}/.config/kded6rc"
[Module-bluedevil]
autoload=false
EOF

cat <<'EOF' > /etc/security/limits.d/99-audio.conf
@audio   -  rtprio     95
@audio   -  memlock    unlimited
EOF

echo "[2/7] Installing system packages and build dependencies..."
apt-get update
apt-mark manual bluez >/dev/null 2>&1 || true
apt-get remove -y bluedevil >/dev/null 2>&1 || true
apt-get install -y --no-install-recommends \
  git build-essential autoconf automake libtool pkg-config ca-certificates curl \
  libssl-dev libavahi-client-dev libasound2-dev libpopt-dev libconfig-dev \
  libsoxr-dev libpipewire-0.3-dev libpulse-dev avahi-daemon libsndfile1-dev libglib2.0-dev \
  libplist-utils libplist-dev xxd libsodium-dev libgcrypt20-dev \
  libavutil-dev libavcodec-dev libavformat-dev uuid-dev systemd-dev \
  alsa-utils python3-dbus python3-gi libfdk-aac2 rtkit \
  pipewire pipewire-audio pipewire-alsa pipewire-pulse wireplumber libspa-0.2-bluetooth \
  gmediarender gstreamer1.0-pipewire gstreamer1.0-plugins-base gstreamer1.0-plugins-good \
  gstreamer1.0-plugins-ugly gstreamer1.0-libav gstreamer1.0-alsa \
  v4l-utils cec-utils espeak-ng ffmpeg python3-paho-mqtt python3-pip python3-venv \
  vlc-bin transmission-daemon

pip3 install --break-system-packages --quiet tinytuya edge-tts >/dev/null 2>&1 || true

systemctl disable --now gmediarender.service 2>/dev/null || true

echo "[3/7] Building nqptp and shairport-sync (AirPlay 2 + PipeWire)..."
mkdir -p /opt/src
if [[ ! -d /opt/src/nqptp ]]; then
  git clone --depth 1 https://github.com/mikebrady/nqptp.git /opt/src/nqptp
fi
(
  cd /opt/src/nqptp
  autoreconf -fi
  ./configure --with-systemd-startup
  make -j"$(nproc)"
  make install
)
systemctl daemon-reload
systemctl enable --now nqptp

if [[ ! -d /opt/src/shairport-sync ]]; then
  git clone --depth 1 https://github.com/mikebrady/shairport-sync.git /opt/src/shairport-sync
fi
(
  cd /opt/src/shairport-sync
  autoreconf -fi
  ./configure --sysconfdir=/etc --with-alsa --with-pipewire --with-airplay-2 \
    --with-avahi --with-ssl=openssl --with-soxr --with-metadata \
    --with-dbus-interface --with-mpris-interface --with-systemd-startup
  make -j"$(nproc)"
  make install
)
systemctl disable --now shairport-sync 2>/dev/null || true

echo "[4/7] Installing go-librespot (Spotify Connect), Navidrome, and Jackett..."
ARCH="$(dpkg --print-architecture)"
if [[ "${ARCH}" == "arm64" ]]; then
  curl -fSL -o /tmp/go-librespot.tar.gz \
    https://github.com/devgianlu/go-librespot/releases/download/v0.10.7/go-librespot_linux_arm64.tar.gz
  tar -xzf /tmp/go-librespot.tar.gz -C /usr/local/bin go-librespot
  chmod +x /usr/local/bin/go-librespot
  rm -f /tmp/go-librespot.tar.gz

  if [[ ! -x /usr/local/bin/navidrome ]]; then
    curl -fSL -o /tmp/navidrome.tar.gz \
      https://github.com/navidrome/navidrome/releases/download/v0.65.0/navidrome_0.65.0_linux_arm64.tar.gz
    tar -xzf /tmp/navidrome.tar.gz -C /usr/local/bin navidrome
    chmod +x /usr/local/bin/navidrome
    rm -f /tmp/navidrome.tar.gz
  fi

  if [[ ! -x /opt/Jackett/jackett ]]; then
    curl -fSL -o /tmp/jackett.tar.gz \
      https://github.com/Jackett/Jackett/releases/latest/download/Jackett.Binaries.LinuxARM64.tar.gz || true
    if [[ -s /tmp/jackett.tar.gz ]]; then
      tar -xzf /tmp/jackett.tar.gz -C /opt
      chown -R "${AUDIO_USER}:${AUDIO_USER}" /opt/Jackett
    fi
    rm -f /tmp/jackett.tar.gz
  fi
fi

echo "[5/7] Deploying configs and Bluetooth exclusive auto-agent..."
if command -v armbian-add-overlay >/dev/null 2>&1 && [[ -f "${SCRIPT_DIR}/config/dts/orangepi-3b-bt-speed.dts" ]]; then
  armbian-add-overlay "${SCRIPT_DIR}/config/dts/orangepi-3b-bt-speed.dts" || true
fi
hostnamectl set-hostname --pretty "HiFi-Receiver"
mkdir -p /etc/NetworkManager/conf.d
cp "${SCRIPT_DIR}/config/network/90-wifi-always-on.conf" /etc/NetworkManager/conf.d/90-wifi-always-on.conf
cp "${SCRIPT_DIR}/config/bluetooth/main.conf" /etc/bluetooth/main.conf
install -m 0755 "${SCRIPT_DIR}/scripts/bluez_auto_agent.py" /usr/local/bin/bluez_auto_agent.py
install -m 0755 "${SCRIPT_DIR}/scripts/audio_arbiter.py" /usr/local/bin/audio_arbiter.py
install -m 0755 "${SCRIPT_DIR}/scripts/bt_throttle.py" /usr/local/bin/bt_throttle.py
install -m 0644 "${SCRIPT_DIR}/scripts/qr_svg.py" /usr/local/bin/qr_svg.py
install -m 0755 "${SCRIPT_DIR}/scripts/receiver_web.py" /usr/local/bin/receiver_web.py
install -m 0755 "${SCRIPT_DIR}/scripts/smarthome_bridge.py" /usr/local/bin/smarthome_bridge.py
install -m 0755 "${SCRIPT_DIR}/scripts/aerials_player.py" /usr/local/bin/aerials_player.py
install -m 0755 "${SCRIPT_DIR}/scripts/hifi_backup.py" /usr/local/bin/hifi_backup.py
install -m 0755 "${SCRIPT_DIR}/scripts/hifi_watchdog.py" /usr/local/bin/hifi_watchdog.py
install -m 0755 "${SCRIPT_DIR}/scripts/wifi_sdio_guard.sh" /usr/local/bin/wifi_sdio_guard.sh
install -m 0755 "${SCRIPT_DIR}/scripts/check_media_health.py" /usr/local/bin/check_media_health.py
install -m 0644 "${SCRIPT_DIR}/scripts/dlna_cast.py" /usr/local/bin/dlna_cast.py
install -m 0755 "${SCRIPT_DIR}/scripts/display-mode" /usr/local/bin/display-mode
mkdir -p /usr/local/share/hifi-receiver/web /etc/hifi-receiver "${AUDIO_HOME}/.config/hifi-receiver" "${AUDIO_HOME}/.cache/hifi-receiver/tts"
if [[ -d /mnt/nvme ]]; then
  mkdir -p /mnt/nvme/tts-cache /mnt/nvme/Music /mnt/nvme/Movies /mnt/nvme/Radio /mnt/nvme/.navidrome/cache /mnt/nvme/.backups
  cp -rn "${SCRIPT_DIR}/config/radio/." /mnt/nvme/Radio/ 2>/dev/null || true
  chown -R "${AUDIO_USER}:${AUDIO_USER}" /mnt/nvme/tts-cache /mnt/nvme/Movies /mnt/nvme/Radio /mnt/nvme/.navidrome /mnt/nvme/.backups
fi
mkdir -p "${AUDIO_HOME}/.local/share/music-grabber"
cp "${SCRIPT_DIR}/music-grabber/server.py" "${AUDIO_HOME}/.local/share/music-grabber/server.py"
cp "${SCRIPT_DIR}/music-grabber/downloader.py" "${AUDIO_HOME}/.local/share/music-grabber/downloader.py"
cp "${SCRIPT_DIR}/music-grabber/requirements.txt" "${AUDIO_HOME}/.local/share/music-grabber/requirements.txt"
chown -R "${AUDIO_USER}:${AUDIO_USER}" "${AUDIO_HOME}/.local/share/music-grabber"
if [[ ! -x "${AUDIO_HOME}/.local/share/music-grabber/venv/bin/python" ]]; then
  sudo -u "${AUDIO_USER}" python3 -m venv "${AUDIO_HOME}/.local/share/music-grabber/venv"
fi
sudo -u "${AUDIO_USER}" "${AUDIO_HOME}/.local/share/music-grabber/venv/bin/pip" install --quiet --upgrade \
  -r "${AUDIO_HOME}/.local/share/music-grabber/requirements.txt" || true
install -m 0644 "${SCRIPT_DIR}/web/index.html" /usr/local/share/hifi-receiver/web/index.html
install -m 0644 "${SCRIPT_DIR}/web/now-playing.html" /usr/local/share/hifi-receiver/web/now-playing.html
install -m 0644 "${SCRIPT_DIR}/web/i18n.js" /usr/local/share/hifi-receiver/web/i18n.js
install -m 0644 "${SCRIPT_DIR}/config/smarthome/config.example.json" /etc/hifi-receiver/smarthome.example.json
install -m 0644 "${SCRIPT_DIR}/config/receiver.env.example" /etc/hifi-receiver/receiver.env.example
if [[ ! -f "${AUDIO_HOME}/.config/hifi-receiver/smarthome.json" ]]; then
  cp "${SCRIPT_DIR}/config/smarthome/config.example.json" "${AUDIO_HOME}/.config/hifi-receiver/smarthome.json"
fi
if [[ ! -f "${AUDIO_HOME}/.config/hifi-receiver/receiver.env" ]]; then
  cp "${SCRIPT_DIR}/config/receiver.env.example" "${AUDIO_HOME}/.config/hifi-receiver/receiver.env"
fi
cat <<EOF > /etc/sudoers.d/hifi-receiver
${AUDIO_USER} ALL=(root) NOPASSWD: /usr/local/bin/display-mode
EOF
chmod 0440 /etc/sudoers.d/hifi-receiver
install -m 0644 "${SCRIPT_DIR}/systemd/bluez-auto-agent.service" /etc/systemd/system/bluez-auto-agent.service
sed -e "s|^User=v$|User=${AUDIO_USER}|" \
    -e "s|^Group=v$|Group=${AUDIO_USER}|" \
    "${SCRIPT_DIR}/systemd/aerials-player.service" > /etc/systemd/system/aerials-player.service
chmod 0644 /etc/systemd/system/aerials-player.service
sed -e "s|^User=v$|User=${AUDIO_USER}|" \
    -e "s|^Group=v$|Group=${AUDIO_USER}|" \
    -e "s|/home/v|${AUDIO_HOME}|g" \
    -e "s|user@1000\\.service|user@${AUDIO_UID}.service|g" \
    -e "s|/run/user/1000|/run/user/${AUDIO_UID}|g" \
    "${SCRIPT_DIR}/systemd/kodi-gbm.service" > /etc/systemd/system/kodi-gbm.service
chmod 0644 /etc/systemd/system/kodi-gbm.service
install -m 0644 "${SCRIPT_DIR}/systemd/display-auto.service" /etc/systemd/system/display-auto.service
install -m 0644 "${SCRIPT_DIR}/systemd/wifi-sdio-guard.service" /etc/systemd/system/wifi-sdio-guard.service
install -m 0644 "${SCRIPT_DIR}/systemd/wifi-sdio-guard.timer" /etc/systemd/system/wifi-sdio-guard.timer
cp "${SCRIPT_DIR}/config/shairport-sync/shairport-sync.conf" /etc/shairport-sync.conf

mkdir -p "${AUDIO_HOME}/.config/pipewire/pipewire.conf.d"
cp "${SCRIPT_DIR}/config/pipewire/10-hifi-receiver.conf" \
  "${AUDIO_HOME}/.config/pipewire/pipewire.conf.d/10-hifi-receiver.conf"
if [[ ! -f "${AUDIO_HOME}/.config/pipewire/pipewire.conf.d/20-hifi-eq.conf" ]]; then
  cp "${SCRIPT_DIR}/config/pipewire/20-hifi-eq.conf" \
    "${AUDIO_HOME}/.config/pipewire/pipewire.conf.d/20-hifi-eq.conf"
fi

mkdir -p "${AUDIO_HOME}/.config/pipewire/pipewire-pulse.conf.d"
cp "${SCRIPT_DIR}/config/pipewire/pipewire-pulse.conf.d/10-network-publish.conf" \
  "${AUDIO_HOME}/.config/pipewire/pipewire-pulse.conf.d/10-network-publish.conf"

mkdir -p "${AUDIO_HOME}/.config/wireplumber/wireplumber.conf.d"
cp "${SCRIPT_DIR}/config/wireplumber/50-hifi-receiver.conf" \
  "${AUDIO_HOME}/.config/wireplumber/wireplumber.conf.d/50-hifi-receiver.conf"

mkdir -p "${AUDIO_HOME}/.config/go-librespot"
cp "${SCRIPT_DIR}/config/go-librespot/config.yml" "${AUDIO_HOME}/.config/go-librespot/config.yml"

mkdir -p "${AUDIO_HOME}/.config/systemd/user/music-grabber.service.d" \
  "${AUDIO_HOME}/.config/systemd/user/pipewire.service.d" \
  "${AUDIO_HOME}/.config/systemd/user/wireplumber.service.d"
cp "${SCRIPT_DIR}/systemd/user/"*.service "${SCRIPT_DIR}/systemd/user/"*.timer "${AUDIO_HOME}/.config/systemd/user/"
cp "${SCRIPT_DIR}/systemd/user/music-grabber.service.d/low-priority.conf" \
  "${AUDIO_HOME}/.config/systemd/user/music-grabber.service.d/low-priority.conf"
cp "${SCRIPT_DIR}/systemd/user/pipewire.service.d/rtprio.conf" \
  "${AUDIO_HOME}/.config/systemd/user/pipewire.service.d/rtprio.conf"
cp "${SCRIPT_DIR}/systemd/user/wireplumber.service.d/rtprio.conf" \
  "${AUDIO_HOME}/.config/systemd/user/wireplumber.service.d/rtprio.conf"
chown -R "${AUDIO_USER}:${AUDIO_USER}" "${AUDIO_HOME}/.config"

echo "[6/7] Calibrating Analog RK809 ALSA mixer..."
if amixer -c 1 scontrols >/dev/null 2>&1; then
  amixer -c 1 set "Playback Mux" "HP" || true
  amixer -c 1 set "Master" 247 || true
  alsactl store || true
fi

echo "[7/7] Starting services..."
systemctl daemon-reload
systemctl restart avahi-daemon bluetooth rtkit-daemon
bluetoothctl system-alias "HiFi-Receiver" || true
systemctl enable --now bluez-auto-agent.service wifi-sdio-guard.timer
systemctl restart bluez-auto-agent.service
/usr/local/bin/display-mode boot-auto || true

sudo -u "${AUDIO_USER}" \
  XDG_RUNTIME_DIR="/run/user/${AUDIO_UID}" \
  DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/${AUDIO_UID}/bus" \
  bash -c '
    systemctl --user daemon-reload
    systemctl --user restart pipewire pipewire-pulse wireplumber
    sleep 2
    systemctl --user enable --now shairport-sync.service go-librespot.service gmediarender.service audio-arbiter.service receiver-web.service smarthome-bridge.service music-grabber.service navidrome.service hifi-backup.timer hifi-watchdog.timer
    systemctl --user restart shairport-sync.service go-librespot.service gmediarender.service audio-arbiter.service receiver-web.service smarthome-bridge.service music-grabber.service navidrome.service
    if [[ -x /opt/Jackett/jackett ]]; then
      systemctl --user enable --now jackett.service
      systemctl --user restart jackett.service
    fi
  '

echo "Installation complete."
