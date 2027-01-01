<div align="center">

# 🔊 PI-HiFi-Receiver

<img src="hero.png" width="100%" alt="PI-HiFi-Receiver — speakers, Orange Pi, and wireless connections">

**Récepteur audio Hi-Fi réseau « headless » et centre multimédia domestique pour Orange Pi 3B (RK3566) — et autres SBC sous Armbian.**

### 🎧 Des enceintes et un Pi ? Vous êtes à une installation d'un excellent récepteur.

Des enceintes actives ou n'importe quel ampli (les passives en ont besoin) + une carte monocarte = un récepteur sans fil qui lit depuis **n'importe quel téléphone, Mac ou PC** : Bluetooth (LDAC/aptX), AirPlay 2, Spotify, DLNA et radio Internet, avec une télécommande web bien pensée. Installation en trois commandes.

Bluetooth A2DP · AirPlay 2 · Spotify Connect · DLNA/UPnP · plus de 250 radios Internet · Navidrome · télécommande web · Home Assistant

[![Tests](https://github.com/vatest021-ctrl/PI-HiFi-Receiver/actions/workflows/tests.yml/badge.svg)](https://github.com/vatest021-ctrl/PI-HiFi-Receiver/actions/workflows/tests.yml)
[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-blue.svg)](../LICENSE)
![Board](https://img.shields.io/badge/board-Orange%20Pi%203B%20v2.1-orange)
![SoC](https://img.shields.io/badge/SoC-RK3566-blue)

[English](../README.md) · [Русский](README.ru.md) · [中文](README.zh-CN.md) · [Español](README.es.md) · [Deutsch](README.de.md) · **Français**

<img src="screenshots/mobile-dark.png" width="250" alt="Télécommande web, thème sombre"> <img src="screenshots/mobile-light.png" width="250" alt="Télécommande web, thème clair">

</div>

---

## De quoi s'agit-il

Branchez une Orange Pi 3B sur l'entrée ligne de votre ampli stéréo et vous obtenez un récepteur audio sans fil sans configuration : n'importe quel téléphone, tablette ou PC du réseau peut simplement « lire sur **HiFi-Receiver** ». Ni écran ni clavier nécessaires. Une télécommande web adaptée au mobile pilote tout, et de petits services de supervision maintiennent le système en marche sans intervention.

## Fonctionnalités

### Sources audio (nom réseau / Bluetooth : `HiFi-Receiver`)

| Source | Détails |
|---|---|
| **Bluetooth A2DP** | Appairage sans PIN, confiance automatique, codecs LDAC / aptX HD / aptX / SBC-XQ / SBC ; verrou exclusif : tant qu'un appareil est connecté, l'adaptateur se masque et refuse un second appareil |
| **AirPlay 2** | `shairport-sync` + `nqptp`, sans perte depuis iPhone / iPad / macOS, rééchantillonnage `soxr`, sortie via PipeWire |
| **Spotify Connect** | `go-librespot`, 320 kbit/s, découverte zeroconf, mode invité (sans lier de compte) |
| **UPnP / DLNA** | `gmediarender` + GStreamer, FLAC / WAV / MP3 / AAC depuis BubbleUPnP, Symfonium, Hi-Fi Cast, etc. |
| **Radio Internet** | 251 stations sélectionnées en 13 groupes de genres, favoris, artiste/titre ICY et pochette en direct |
| **Bibliothèque locale** | Navidrome (`:4533`), explorateur de fichiers et file d'attente sur le NVMe, lecture dans le navigateur |

### Logique audio intelligente (`audio_arbiter.py`)
- **Protection du canal actif** : une source en lecture n'est pas interrompue par une autre (3 s de marge au changement de piste) ; l'intruse est mise en sourdine et en pause via API / D-Bus / JSON-RPC.
- **Délai d'inactivité de 60 s** : une connexion silencieuse ou en pause est fermée automatiquement.
- **Mode nuit** avec plafond de volume, **atténuation** pour les annonces vocales (`edge-tts`, cache NVMe, repli hors ligne), **égaliseur 3 bandes** (PipeWire filter-chain) et **minuterie de veille** qui peut aussi éteindre l'ampli.

### Télécommande web (`:8091`)
Panneau adapté au mobile avec **thème clair / sombre / automatique**, mini-lecteur fixe avec volume, changement de source, gestion des appareils Bluetooth, égaliseur, radio, explorateur de fichiers, télécommande Kodi, contrôle maison connectée / TV / vidéoprojecteur, télémétrie et journaux, QR codes invités, et page plein écran **« En cours de lecture »** (4 thèmes). Accessible (onglets ARIA, focus visible, zones tactiles de 44 px, zoom autorisé) ; demande confirmation pour les actions risquées, affiche une bannière hors ligne et peut être protégée par un jeton.

<p align="center"><img src="screenshots/desktop-media-dark.png" width="48%" alt="Onglet médias et radio"> <img src="screenshots/desktop-audio-light.png" width="48%" alt="Onglet audio, thème clair"></p>

### Maison connectée (`smarthome_bridge.py`)
Déclencheur d'alimentation de l'ampli avec hystérésis (Tuya / SmartLife LAN et cloud, webhooks), scènes IR du vidéoprojecteur, contrôle de la TV via HDMI-CEC, **MQTT avec découverte automatique Home Assistant**.

### Médias et téléchargements
- **Music Grabber** (`:8090`) : recherche et téléchargement depuis YouTube, Spotify et Yandex Music avec liste de souhaits et réanalyse automatique de Navidrome ; se bride tout seul pendant la lecture Bluetooth.
- **Films** : diffusion par plages depuis le NVMe, envoi DLNA vers vidéoprojecteur/TV, recherche **Jackett**, téléchargements **Transmission**, **TorrServer** optionnel, interface **Lampa** auto-hébergée (`/lampa/`).
- **Modes d'affichage** : économiseur d'écran Aerials décodé en matériel (`rkvdec` + `kmssink`, ~8 % de CPU), Kodi GBM, KDE Plasma ou entièrement headless, choisi automatiquement selon la présence du HDMI.

### Fiabilité
`hifi_watchdog` (redémarrage des services, contrôle température / espace / RAM, alertes Telegram), `hifi_backup` (instantanés quotidiens avec rotation de SQLite et de la configuration), `check_media_health` (audit ffprobe avec quarantaine), ordonnancement temps réel pour PipeWire, limitation adaptative des téléchargements pendant l'audio Bluetooth.

## Matériel

| | |
|---|---|
| Carte | **Orange Pi 3B v2.1** (RK3566, 2/4/8 Go) — la v1.1 nécessite son propre device tree et n'est pas testée |
| Bluetooth / Wi-Fi | Ampak **AP6256** (un overlay DT dédié porte l'UART Bluetooth à 1,5 Mbit/s) |
| Sortie audio | Jack 3,5 mm, codec **Analog RK809** (ou DAC USB externe — wireplumber le privilégie déjà) |
| Stockage | microSD/eMMC pour le système, **M.2 NVMe monté sur `/mnt/nvme`** pour musique, films, caches et sauvegardes |
| Alimentation | USB-C stable 5 V / 3 A |

> **Mémoire :** l'ensemble (Navidrome, Jackett, Transmission, grabber, Kodi) tourne confortablement avec **4 Go**. Avec **2 Go**, gardez seulement les sources audio, la télécommande web et la maison connectée.

## Démarrage rapide

1. Installez un **Armbian** récent (Debian/Ubuntu, Orange Pi 3B v2.1) et démarrez la carte avec un accès réseau. Montez le NVMe sur `/mnt/nvme` (facultatif mais recommandé).
2. Installez :
   ```bash
   git clone https://github.com/vatest021-ctrl/PI-HiFi-Receiver.git
   cd PI-HiFi-Receiver
   sudo ./install.sh <utilisateur-linux>      # par défaut $SUDO_USER
   ```
   Le script est idempotent : il installe les paquets, compile `nqptp` et `shairport-sync`, télécharge `go-librespot`, Navidrome et Jackett, crée le venv du grabber, déploie les configurations et unités systemd, puis démarre tout.
3. Ouvrez **`http://<ip-de-la-carte>:8091`** sur votre téléphone, ou cherchez **HiFi-Receiver** dans Bluetooth / AirPlay / Spotify / votre appli DLNA.
4. **Coupez complètement l'alimentation une fois** (débranchez l'USB-C 5–10 s) : sur certains noyaux Armbian, le Wi-Fi AP6256 ne revient pas après un `reboot` logiciel.

## Configuration

| Fichier | Rôle |
|---|---|
| `~/.config/hifi-receiver/receiver.env` | URL des services, répertoires, `RECEIVER_WEB_TOKEN` (modèle : [`config/receiver.env.example`](../config/receiver.env.example)) |
| `~/.config/hifi-receiver/smarthome.json` | Prise de l'ampli, MQTT, HDMI-CEC, scènes (modèle : [`config/smarthome/config.example.json`](../config/smarthome/config.example.json)) |
| `~/.config/hifi-receiver/watchdog.json` | Seuils du watchdog et identifiants Telegram (`telegram_bot_token`, `telegram_chat_id`) |
| `~/.config/pipewire/…`, `~/.config/wireplumber/…` | Fréquence et tampons PipeWire, EQ, priorité des sorties |

**Jeton d'accès.** Sur un réseau peu sûr, définissez `RECEIVER_WEB_TOKEN=<secret>` dans `receiver.env` et redémarrez `receiver-web`. Tous les `POST /api/*` exigent alors `Authorization: Bearer <jeton>` ; l'interface web le demande une fois et le mémorise.

## Services et ports

| Service | Port | Accessible depuis |
|---|---|---|
| Télécommande web + En cours de lecture (`receiver-web`) | 8091 | LAN |
| API de l'arbitre audio (`audio-arbiter`) | 3680 | localhost |
| Passerelle maison connectée (`smarthome-bridge`) | 3681 | localhost |
| Music Grabber (`music-grabber`) | 8090 | LAN |
| Navidrome | 4533 | LAN |
| Jackett / Transmission RPC | 9117 / 9091 | LAN / localhost |
| TorrServer (facultatif, non installé) | 8095 | réglable via `TORRSERVER_URL` |

Les services applicatifs tournent comme **unités utilisateur systemd** (`systemctl --user status audio-arbiter receiver-web …`).

## Structure du dépôt

```
install.sh                 installateur idempotent
scripts/                   arbitre, serveur web, passerelle domotique, watchdog, sauvegardes, cast DLNA, lecteur Aerials…
music-grabber/             service de téléchargement (YouTube / Spotify / Yandex Music)
web/                       index.html (télécommande) et now-playing.html
config/                    PipeWire, WirePlumber, BlueZ, shairport-sync, go-librespot, overlay DT, 251 stations
systemd/                   unités système et utilisateur
tests/                     28 tests unitaires/d'intégration (sans matériel)
docs/                      traductions, architecture, captures d'écran
```

Voir [`docs/ARCHITECTURE.md`](ARCHITECTURE.md) (en anglais) pour comprendre l'articulation des composants.

## Développement

```bash
python3 -m unittest discover -s tests -v    # fonctionne sous Linux et macOS, sans carte
```
La CI vérifie la syntaxe shell/Python et exécute tous les tests à chaque push. Voir [`CONTRIBUTING.md`](../CONTRIBUTING.md).

## Sécurité et mentions légales

- La télécommande n'a **aucune authentification par défaut** : acceptable sur un réseau domestique de confiance, sinon définissez `RECEIVER_WEB_TOKEN` et n'exposez pas les ports sur Internet.
- Music Grabber, Jackett, Transmission et TorrServer sont des outils généralistes. **Vous êtes responsable** du respect du droit d'auteur et des conditions d'utilisation des services ; n'utilisez-les qu'avec des contenus dont vous avez les droits.
- Ce projet n'est affilié ni à Orange Pi, ni à Apple, Spotify, Google ou Yandex. Les marques appartiennent à leurs propriétaires.

## Limitations connues

- L'interface de la télécommande web prend désormais en charge le **russe et l'anglais** (détection automatique via le navigateur et sélecteur `RU / EN` en haut) ; d'autres langues sont les bienvenues.
- Seule l'Orange Pi 3B **v2.1** est testée ; les autres cartes demandent d'adapter l'overlay DT et les appels au mixeur ALSA dans `install.sh`.
- Le décodage vidéo matériel (`rkvdec` / `kmssink`) dépend de la version du noyau Armbian.
- Distribué sous licence [GNU General Public License v3.0](../LICENSE).
