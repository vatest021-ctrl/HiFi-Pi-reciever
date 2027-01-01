<div align="center">

# 🔊 PI-HiFi-Receiver

<img src="hero.png" width="100%" alt="PI-HiFi-Receiver — speakers, Orange Pi, and wireless connections">

**基于 Orange Pi 3B (RK3566) 的无头 Hi-Fi 网络音频接收器与家庭媒体中心，也适用于其他运行 Armbian 的单板机。**

### 🎧 有音箱，又有 Pi？一次安装，就能拥有一台出色的接收器。

有源音箱或任意功放（无源音箱需要搭配功放）+ 一块单板机 = 一台无线接收器，可从**任何手机、Mac 或电脑**播放：Bluetooth（LDAC/aptX）、AirPlay 2、Spotify、DLNA 和网络电台，并配有好用的网页遥控。三条命令即可安装。

Bluetooth A2DP · AirPlay 2 · Spotify Connect · DLNA/UPnP · 250+ 网络电台 · Navidrome · 网页遥控 · Home Assistant

[![Tests](https://github.com/vatest021-ctrl/PI-HiFi-Receiver/actions/workflows/tests.yml/badge.svg)](https://github.com/vatest021-ctrl/PI-HiFi-Receiver/actions/workflows/tests.yml)
[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-blue.svg)](../LICENSE)
![Board](https://img.shields.io/badge/board-Orange%20Pi%203B%20v2.1-orange)
![SoC](https://img.shields.io/badge/SoC-RK3566-blue)

[English](../README.md) · [Русский](README.ru.md) · **中文** · [Español](README.es.md) · [Deutsch](README.de.md) · [Français](README.fr.md)

<img src="screenshots/mobile-dark.png" width="250" alt="网页遥控，深色主题"> <img src="screenshots/mobile-light.png" width="250" alt="网页遥控，浅色主题">

</div>

---

## 简介

把 Orange Pi 3B 接到立体声功放的线路输入，它就成为一台零配置的无线音频接收器：局域网内任何手机、平板或电脑都可以直接“播放到 **HiFi-Receiver**”。无需屏幕和键盘。一个适配手机的网页遥控负责全部操作，若干小型守护服务保证系统无人值守也能稳定运行。

## 功能

### 音源（网络名 / 蓝牙名：`HiFi-Receiver`）

| 音源 | 说明 |
|---|---|
| **Bluetooth A2DP** | 无 PIN 配对、自动信任；编码 LDAC / aptX HD / aptX / SBC-XQ / SBC；独占锁：已有设备连接时适配器隐藏并拒绝第二台设备 |
| **AirPlay 2** | `shairport-sync` + `nqptp`，iPhone / iPad / macOS 无损接收，`soxr` 重采样，经 PipeWire 输出 |
| **Spotify Connect** | `go-librespot`，320 kbps，zeroconf 发现，访客模式（无需绑定账号） |
| **UPnP / DLNA** | `gmediarender` + GStreamer，支持 BubbleUPnP、Symfonium、Hi-Fi Cast 等推送 FLAC / WAV / MP3 / AAC |
| **网络电台** | 13 个流派分组共 251 个精选电台，收藏夹，实时 ICY 歌手/曲名与封面 |
| **本地曲库** | Navidrome（`:4533`），NVMe 文件浏览器与播放队列，浏览器内播放 |

### 智能音频逻辑（`audio_arbiter.py`）
- **活动通道保护**——正在播放的音源不会被其他音源打断（换曲预留 3 秒）；闯入者会通过 API / D-Bus / JSON-RPC 被静音并暂停。
- **60 秒空闲超时**——静音或暂停的连接会自动断开。
- **夜间模式**（音量上限）、语音播报时的**自动降音**（`edge-tts`，NVMe 缓存，离线备用）、基于 PipeWire filter-chain 的**三段均衡器**、可同时关闭功放的**睡眠定时器**。

### 网页遥控（`:8091`）
适配手机的控制面板：**浅色 / 深色 / 自动主题**、带音量的悬浮迷你播放器、音源切换、蓝牙设备管理、均衡器、电台、文件浏览器、Kodi 遥控、智能家居 / 电视 / 投影仪控制、遥测与日志、访客二维码，以及全屏“正在播放”页面（4 种主题）。支持无障碍（ARIA 标签页、可见焦点、44 px 触控区域、允许缩放）；高风险操作需确认，断线时显示横幅，可选令牌保护。

<p align="center"><img src="screenshots/desktop-media-dark.png" width="48%" alt="媒体与电台"> <img src="screenshots/desktop-audio-light.png" width="48%" alt="音频页，浅色主题"></p>

### 智能家居（`smarthome_bridge.py`）
带迟滞的功放电源触发（Tuya / SmartLife 局域网与云端、Webhook）、投影仪红外场景、HDMI-CEC 电视控制、**MQTT 与 Home Assistant 自动发现**。

### 媒体与下载
- **Music Grabber**（`:8090`）——从 YouTube、Spotify、Yandex Music 搜索下载，带愿望清单并自动刷新 Navidrome；蓝牙播放时自动限速。
- **影视**——NVMe 范围流式播放、DLNA 投屏到投影仪/电视、**Jackett** 搜索、**Transmission** 下载、可选 **TorrServer**、自托管 **Lampa** 界面（`/lampa/`）。
- **显示模式**——硬件解码的 Aerials 屏保（`rkvdec` + `kmssink`，约 8 % CPU）、Kodi GBM、KDE Plasma 或完全无头；根据是否接入 HDMI 自动选择。

### 可靠性
`hifi_watchdog`（服务重启、温度/空间/内存检查、Telegram 告警）、`hifi_backup`（每日轮转的 SQLite 与配置快照）、`check_media_health`（ffprobe 审计并隔离坏文件）、PipeWire 实时调度、蓝牙感知的下载自适应限速。

## 硬件

| | |
|---|---|
| 开发板 | **Orange Pi 3B v2.1**（RK3566，2/4/8 GB）——v1.1 需要单独的设备树，未测试 |
| 蓝牙 / Wi-Fi | Ampak **AP6256**（自定义 DT overlay 将蓝牙 UART 提升到 1.5 Mbit/s） |
| 音频输出 | 3.5 mm 接口，**Analog RK809** 编解码器（或外接 USB DAC——wireplumber 已预设优先使用） |
| 存储 | microSD/eMMC 放系统，**M.2 NVMe 挂载到 `/mnt/nvme`** 存放音乐、影片、缓存与备份 |
| 供电 | 稳定的 5 V / 3 A USB-C |

> **内存：** 完整套件（Navidrome、Jackett、Transmission、下载器、Kodi）在 **4 GB** 上运行流畅。**2 GB** 建议只保留音源、网页遥控和智能家居。

## 快速开始

1. 刷入最新 **Armbian**（Debian/Ubuntu，Orange Pi 3B v2.1）并联网启动。建议把 NVMe 挂载到 `/mnt/nvme`。
2. 安装：
   ```bash
   git clone https://github.com/vatest021-ctrl/PI-HiFi-Receiver.git
   cd PI-HiFi-Receiver
   sudo ./install.sh <linux用户名>      # 默认为 $SUDO_USER
   ```
   脚本是幂等的：安装软件包、编译 `nqptp` 与 `shairport-sync`、下载 `go-librespot`、Navidrome 与 Jackett、为下载器创建 venv、部署配置与 systemd 单元并启动全部服务。
3. 在手机上打开 **`http://<开发板IP>:8091`**，或在蓝牙 / AirPlay / Spotify / DLNA 应用中查找 **HiFi-Receiver**。
4. **完整断电重启一次**（拔掉 USB-C 5–10 秒）：部分 Armbian 内核在软重启 `reboot` 后 AP6256 的 Wi-Fi 不会恢复。

## 配置

| 文件 | 用途 |
|---|---|
| `~/.config/hifi-receiver/receiver.env` | 服务地址、目录、`RECEIVER_WEB_TOKEN`（模板：[`config/receiver.env.example`](../config/receiver.env.example)） |
| `~/.config/hifi-receiver/smarthome.json` | 功放插座、MQTT、HDMI-CEC、场景（模板：[`config/smarthome/config.example.json`](../config/smarthome/config.example.json)） |
| `~/.config/hifi-receiver/watchdog.json` | 看门狗阈值与 Telegram 凭据（`telegram_bot_token`、`telegram_chat_id`） |
| `~/.config/pipewire/…`、`~/.config/wireplumber/…` | PipeWire 采样率/缓冲、均衡器、输出优先级 |

**访问令牌。** 在不可信网络中，请在 `receiver.env` 设置 `RECEIVER_WEB_TOKEN=<密钥>` 并重启 `receiver-web`。此后所有 `POST /api/*` 都需要 `Authorization: Bearer <令牌>`；网页界面只会询问一次并记住。

## 服务与端口

| 服务 | 端口 | 监听范围 |
|---|---|---|
| 网页遥控 + 正在播放（`receiver-web`） | 8091 | 局域网 |
| 音频仲裁器 API（`audio-arbiter`） | 3680 | 仅本机 |
| 智能家居桥（`smarthome-bridge`） | 3681 | 仅本机 |
| Music Grabber（`music-grabber`） | 8090 | 局域网 |
| Navidrome | 4533 | 局域网 |
| Jackett / Transmission RPC | 9117 / 9091 | 局域网 / 仅本机 |
| TorrServer（可选，不随安装脚本安装） | 8095 | 由 `TORRSERVER_URL` 配置 |

应用服务以 **systemd 用户单元**运行（`systemctl --user status audio-arbiter receiver-web …`）。

## 仓库结构

```
install.sh                 幂等安装脚本
scripts/                   仲裁器、Web 服务、智能家居桥、看门狗、备份、DLNA 投屏、Aerials 播放器…
music-grabber/             下载服务（YouTube / Spotify / Yandex Music）
web/                       index.html（遥控）与 now-playing.html
config/                    PipeWire、WirePlumber、BlueZ、shairport-sync、go-librespot、DT overlay、251 个电台
systemd/                   系统与用户单元
tests/                     28 个单元/集成测试（无需硬件）
docs/                      翻译、架构文档、截图
```

组件协作方式见 [`docs/ARCHITECTURE.md`](ARCHITECTURE.md)（英文）。

## 开发

```bash
python3 -m unittest discover -s tests -v    # Linux 与 macOS 均可运行，无需开发板
```
每次 push，CI 会检查 shell/Python 语法并运行全部测试。参见 [`CONTRIBUTING.md`](../CONTRIBUTING.md)。

## 安全与法律说明

- 遥控页面**默认没有认证**——适合可信的家庭局域网；否则请设置 `RECEIVER_WEB_TOKEN`，并且不要把端口暴露到互联网。
- Music Grabber、Jackett、Transmission 与 TorrServer 是通用工具。**遵守版权法及所用服务的条款是您自己的责任**；请仅用于您有权使用的内容。
- 本项目与 Orange Pi、Apple、Spotify、Google、Yandex 无关联，商标归各自所有者。

## 已知限制

- 网页遥控界面现已支持**俄语和英语**（根据浏览器自动检测，顶部栏提供 `RU / EN` 切换）；欢迎贡献更多界面语言。
- 仅测试了 Orange Pi 3B **v2.1**；其他开发板需调整 DT overlay 与 `install.sh` 中的 ALSA 混音器命令。
- 硬件视频解码（`rkvdec` / `kmssink`）取决于 Armbian 内核构建。
- 本项目采用 [GNU General Public License v3.0](../LICENSE) 许可证。
