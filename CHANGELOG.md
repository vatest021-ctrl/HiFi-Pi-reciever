# Changelog

All notable changes to this project. Dates are ISO 8601.

## [Unreleased]

### Added
- GPL-3.0 `LICENSE` file and license badges across all READMEs.
- Hero banner image (`docs/hero.png`) on the main README and all translations.
- Web UI language switcher (`RU` / `EN`) in `web/index.html` and `web/now-playing.html` via lightweight lossless runtime `web/i18n.js` (auto-detected from browser language).
- Light / dark / auto theme for the web remote with a one-tap toggle.
- Accessibility: ARIA tabs with keyboard navigation, visible focus ring, 44 px touch targets on touch screens, zoom no longer disabled.
- Volume slider inside the sticky mini-player, confirmation dialogs for risky actions, offline banner with exponential back-off, polling paused in background tabs.
- Optional `RECEIVER_WEB_TOKEN` access token for `POST /api/*` and a PIN dialog in the web UI.
- `config/receiver.env.example`, GitHub Actions CI, architecture document, screenshots and translations (ru, zh-CN, es, de, fr) of the README.

### Changed
- `install.sh` is now reproducible: creates the music-grabber virtualenv from `requirements.txt`, installs Jackett and Transmission, and templates per-user systemd units.
- Removed hard-coded `/home/v` and LAN IP addresses; systemd units use `%h`, services read `receiver.env`.
- Default `TORRSERVER_URL` is `http://127.0.0.1:8095` (8090 belongs to music-grabber).

### Fixed
- Web remote crashed on load when the last opened tab was not "Audio" (saved tab was restored before state was initialised).
- Mini-player controls overflowed on narrow (≤ 390 px) screens.

## Earlier history
See `git log` — Navidrome, Music Grabber with wishlist, radio catalogue (251 stations), sleep timer, backups and watchdog, Jackett / Transmission / TorrServer / Lampa / DLNA casting, Aerials hardware player, smart-home bridge, audio arbiter and Bluetooth agent.
