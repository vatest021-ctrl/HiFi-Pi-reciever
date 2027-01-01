#!/usr/bin/env bash
set -euo pipefail

# Recover Orange Pi 3B BCM43456 Wi-Fi when SDIO bus mmc2 (fe2c0000.mmc) fails
# to initialize at boot ("mmc2: error -5 whilst initialising SDIO card").

MMC_DEV="${MMC_DEV:-fe2c0000.mmc}"
MMC_DRV_DIR="${MMC_DRV_DIR:-/sys/bus/platform/drivers/dwmmc_rockchip}"
LOG_FILE="/var/log/wifi-sdio-guard.log"
STATE_DIR="/var/lib/hifi-receiver"
REBOOT_COUNT_FILE="${STATE_DIR}/wifi-sdio-reboot-count"
MAX_AUTO_REBOOTS=2

mkdir -p "$STATE_DIR"

log() {
  local line
  line="$(date '+%Y-%m-%d %H:%M:%S') [wifi-sdio-guard] $*"
  echo "$line" >> "$LOG_FILE" 2>/dev/null || true
  logger -t wifi-sdio-guard "$*" 2>/dev/null || true
}

eth_has_carrier() {
  local c="/sys/class/net/end0/carrier"
  [[ -r "$c" && "$(cat "$c" 2>/dev/null || echo 0)" == "1" ]]
}

wlan_exists() {
  [[ -d /sys/class/net/wlan0 ]]
}

# Healthy path: reset reboot counter if wlan0 is present
if wlan_exists; then
  if [[ -f "$REBOOT_COUNT_FILE" ]]; then
    rm -f "$REBOOT_COUNT_FILE"
  fi
  exit 0
fi

# Ethernet is connected: do not force a reboot
if eth_has_carrier; then
  log "wlan0 missing, but Ethernet end0 has link; skipping reboot"
  exit 0
fi

log "wlan0 is missing (likely mmc2 SDIO error -5); attempting controller rebind..."

# Try up to 2 soft recoveries: reload brcmfmac + rebind dwmmc_rockchip
for attempt in 1 2; do
  modprobe -r brcmfmac_wcc brcmfmac 2>/dev/null || true
  if [[ -e "${MMC_DRV_DIR}/${MMC_DEV}" ]]; then
    echo "$MMC_DEV" > "${MMC_DRV_DIR}/unbind" 2>/dev/null || true
    sleep 1
    echo "$MMC_DEV" > "${MMC_DRV_DIR}/bind" 2>/dev/null || true
  elif [[ -w "${MMC_DRV_DIR}/bind" ]]; then
    echo "$MMC_DEV" > "${MMC_DRV_DIR}/bind" 2>/dev/null || true
  fi
  sleep 2
  modprobe brcmfmac 2>/dev/null || true
  sleep 4
  if wlan_exists; then
    log "wlan0 recovered on attempt ${attempt}!"
    rm -f "$REBOOT_COUNT_FILE"
    systemctl restart NetworkManager 2>/dev/null || true
    exit 0
  fi
  log "attempt ${attempt} failed: wlan0 still missing"
done

# Still no wlan0 and no Ethernet: perform bounded auto-reboot
count=0
if [[ -f "$REBOOT_COUNT_FILE" ]]; then
  count="$(cat "$REBOOT_COUNT_FILE" 2>/dev/null || echo 0)"
fi
if ! [[ "$count" =~ ^[0-9]+$ ]]; then
  count=0
fi

if (( count < MAX_AUTO_REBOOTS )); then
  next=$((count + 1))
  echo "$next" > "$REBOOT_COUNT_FILE"
  log "soft recovery failed; triggering auto-reboot ${next}/${MAX_AUTO_REBOOTS}"
  sync
  systemctl reboot
else
  log "max auto-reboots (${MAX_AUTO_REBOOTS}) reached; leaving system up for manual inspection"
fi
