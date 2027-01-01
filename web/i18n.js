/* Lightweight lossless RU <-> EN runtime i18n for PI-HiFi-Receiver web UI.
 * Keeps original Russian HTML untouched (so server markup and existing tests stay intact).
 * Stores each node/attribute's original Russian text in a WeakMap so switching back to RU is exact.
 */
(function () {
  "use strict";

  const LANG_KEY = "hifi_lang";
  const SUPPORTED = ["ru", "en"];
  const ATTRS = ["title", "placeholder", "aria-label", "alt"];

  const EN = {
    // Document titles & header
    "HiFi-Receiver — Центр управления": "HiFi-Receiver — Control Center",
    "HiFi-Receiver — Сейчас играет": "HiFi-Receiver — Now Playing",
    "Orange Pi 3B · 3.5mm Analog RK809 · Центр управления": "Orange Pi 3B · 3.5mm Analog RK809 · Control Center",
    "Экран «Сейчас играет»": "Now Playing",
    "Загрузчик музыки": "Music Grabber",
    "Медиатека Navidrome": "Navidrome Library",
    "BT: загрузки ограничены": "BT: downloads throttled",
    "Подключение...": "Connecting...",
    "Онлайн": "Online",
    "Оффлайн": "Offline",
    "Нет связи с платой. Показаны последние полученные данные.": "Connection lost. Showing last received data.",
    "Повторить сейчас": "Retry now",
    "Тема оформления: авто": "Theme: auto",
    "Тема оформления: светлая": "Theme: light",
    "Тема оформления: тёмная": "Theme: dark",
    "Тема оформления: авто. Нажмите, чтобы переключить": "Theme: auto. Click to switch",
    "Тема оформления: светлая. Нажмите, чтобы переключить": "Theme: light. Click to switch",
    "Тема оформления: тёмная. Нажмите, чтобы переключить": "Theme: dark. Click to switch",
    "авто": "auto",
    "светлая": "light",
    "тёмная": "dark",

    // Tabs
    "Разделы пульта": "Control sections",
    "Пульт и Звук": "Remote & Audio",
    "Медиа и Радио": "Media & Radio",
    "Умный дом и ТВ": "Smart Home & TV",
    "Система и Логи": "System & Logs",

    // Mini player & browser player
    "▶ Играет": "▶ Playing",
    "Ничего не играет": "Nothing playing",
    "Канал свободен": "Channel idle",
    "⬇ В поиск": "⬇ Queue search",
    "Добавить играющий трек в автопоиск и скачивание": "Add playing track to auto-search and download",
    "Добавить трек с радио в автопоиск и скачивание": "Add radio track to auto-search and download",
    "🎧 Эфир с платы": "🎧 Live stream",
    "🎧 Эфир ВКЛ": "🎧 Live ON",
    "Слушать то, что сейчас играет на плате": "Listen to what is currently playing on the board",
    "Предыдущий": "Previous",
    "Предыдущий трек": "Previous track",
    "Предыдущий трек в браузере": "Previous track in browser",
    "Пауза / Плей": "Play / Pause",
    "Пауза или воспроизведение": "Play or pause",
    "Следующий": "Next",
    "Следующий трек": "Next track",
    "Следующий трек в браузере": "Next track in browser",
    "Громкость": "Volume",
    "В браузере": "In browser",
    "Готово": "Ready",
    "⏹ Стоп": "⏹ Stop",
    "Остановить воспроизведение в браузере": "Stop playback in browser",
    "Прямой эфир с платы": "Live stream from board",
    "Прямой эфир с платы (ожидание звука)": "Live stream from board (waiting for audio)",
    "Радио в браузере": "Radio in browser",
    "Воспроизведение в браузере остановлено": "Browser playback stopped",
    "Плейлист в браузере завершён": "Browser playlist finished",
    "Не удалось открыть аудиопоток в браузере": "Failed to open audio stream in browser",
    "Нажмите ▶ на плеере ниже для запуска звука": "Press ▶ on the player below to start audio",

    // Audio tab
    "Активный канал": "Active channel",
    "Освободить канал": "Release channel",
    "Освободить канал?": "Release channel?",
    "Освободить": "Release",
    "Текущее воспроизведение будет остановлено, источник отключится.": "Current playback will stop and the active source will disconnect.",
    "Любой включённый источник может начать воспроизведение": "Any enabled source can start playing",
    "Удерживает аудиоканал (конкурирующие потоки глушатся)": "Holds the audio channel (competing streams are muted)",
    "Ожидание": "Idle",
    "Активен": "Active",
    "Выход звука: 3.5mm Jack (Analog RK809)": "Audio Output: 3.5mm Jack (Analog RK809)",
    "Включён": "Enabled",
    "Отключён": "Disabled",
    "Отключён (Mute)": "Muted",
    "Линейный / наушниковый выход (3.5 мм)": "Line / headphone output (3.5 mm)",
    "Единственный активный аудиовыход платы": "Primary active audio output on the board",
    "Включить или отключить 3.5mm выход": "Enable or disable the 3.5mm output",
    "15% Тихо": "15% Quiet",
    "40% Фон": "40% Ambient",
    "70% Музыка": "70% Music",
    "90% Макс": "90% Max",
    "Выход 3.5 мм включён": "3.5mm output enabled",
    "Выход 3.5 мм отключён": "3.5mm output muted",
    "Эквалайзер и тембрблок (PipeWire)": "Equalizer & Tone Control (PipeWire)",
    "Включить или отключить эквалайзер": "Enable or disable equalizer",
    "Нейтральный": "Flat",
    "Тонкомпенсация": "Loudness",
    "Бас / Улица": "Bass / Outdoor",
    "Ночь / Диалоги": "Night / Voice",
    "Бас (105 Гц)": "Bass (105 Hz)",
    "Середина (1 кГц)": "Mid (1 kHz)",
    "Верх (8 кГц)": "Treble (8 kHz)",
    "Эквалайзер применён в реальном времени": "Equalizer applied live",
    "Эквалайзер сохранён": "Equalizer saved",
    "Источники звука (откуда принимаем)": "Audio Sources",
    "Выбирайте источник или отключайте лишние": "Select a source or disable unused ones",
    "Играет (лидер)": "Playing (leader)",
    "Играет (ожидает)": "Playing (waiting)",
    "Выбрать": "Select",
    "Bluetooth-устройства": "Bluetooth Devices",
    "0 подключено": "0 connected",
    "Сопряжённых Bluetooth-устройств пока нет": "No paired Bluetooth devices yet",
    "Подключить": "Connect",
    "Отключить": "Disconnect",
    "Подключён": "Connected",
    "Подключено": "Connected",
    "Сопряжено": "Paired",
    "Гостевая карточка (QR-код подключения)": "Guest Card (QR Codes)",
    "Ищите": "Look for",
    "в Bluetooth / AirPlay / Spotify / DLNA": "in Bluetooth / AirPlay / Spotify / DLNA",
    "Открыть пульт / экран": "Open remote / display",
    "QR пульта": "Remote QR",
    "Пульт": "Remote",
    "Сейчас играет": "Now Playing",
    "Гостевой Wi-Fi": "Guest Wi-Fi",
    "Укажите SSID и пароль для QR": "Enter SSID and password for QR",
    "Имя Wi-Fi (SSID)": "Wi-Fi name (SSID)",
    "Пароль Wi-Fi": "Wi-Fi password",
    "Сформировать QR Wi-Fi": "Generate Wi-Fi QR",
    "QR для Wi-Fi обновлён": "Wi-Fi QR updated",

    // Media & Radio tab
    "Пульт Kodi": "Kodi Remote",
    "Обновить медиатеку": "Scan library",
    "Домой": "Home",
    "Назад": "Back",
    "Меню": "Menu",
    "⏯ Плей/Пауза": "⏯ Play/Pause",
    "Загрузка музыки": "Music Download",
    "Автопоиск и скачивание": "Auto-search & Download",
    "Повторить ошибки": "Retry failed",
    "Очистить готовые": "Clear completed",
    "Обновить": "Refresh",
    "Ищет в Яндекс Музыке (в лучшем качестве), при отсутствии — на YouTube, и сохраняет в /mnt/nvme/Music/AutoSearch": "Searches Yandex Music (best quality), falls back to YouTube, and saves to /mnt/nvme/Music/AutoSearch",
    "Исполнитель - Название трека...": "Artist - Track title...",
    "⬇ Найти и скачать": "⬇ Search & download",
    "Список автопоиска пуст — нажмите «⬇ В поиск» на играющем треке или введите запрос выше": "Wishlist is empty — click \"⬇ Queue search\" on a playing track or enter a query above",
    "Кино и DLNA-проектор": "Movies & DLNA Projector",
    "🍿 Каталог Lampa": "🍿 Lampa Catalog",
    "Найти проектор": "Find projector",
    "Нажмите «Найти проектор»…": "Click \"Find projector\"…",
    "DLNA-устройства не найдены": "No DLNA devices found",
    "Поиск фильма по каталогу (трекеры из Jackett → скачивание на /mnt/nvme/Movies)": "Search movies (Jackett indexers → download to /mnt/nvme/Movies)",
    "Название фильма (например, Дюна 2021)...": "Movie title (e.g. Dune 2021)...",
    "🔎 Найти": "🔎 Search",
    "Поиск по трекерам Jackett…": "Searching Jackett indexers…",
    "Ничего не найдено (проверьте подключённые трекеры в Jackett :9117)": "Nothing found (check configured indexers in Jackett :9117)",
    "Или вставьте magnet-ссылку / .torrent URL вручную": "Or paste a magnet link / .torrent URL manually",
    "magnet:?xt=urn:btih:... или https://.../film.torrent": "magnet:?xt=urn:btih:... or https://.../movie.torrent",
    "⬇ Скачать": "⬇ Download",
    "▶ ТоррСервер": "▶ TorrServer",
    "Запустить сразу на проектор через TorrServer": "Stream directly to projector via TorrServer",
    "Сразу на проектор через TorrServer (без скачивания на диск)": "Stream directly to projector via TorrServer (no disk download)",
    "Запущено на проектор через TorrServer": "Streaming to projector via TorrServer",
    "Загрузка фильма добавлена": "Movie download added",
    "Вставьте magnet-ссылку или URL .torrent": "Paste a magnet link or .torrent URL",
    "Введите название фильма": "Enter a movie title",
    "Сначала выберите DLNA-проектор": "Select a DLNA projector first",
    "Сначала выберите DLNA-проектор в списке выше": "Select a DLNA projector from the list above",
    "Папка /mnt/nvme/Movies пока не создана": "/mnt/nvme/Movies folder does not exist yet",
    "Фильмов пока нет — добавьте magnet-ссылку выше": "No movies yet — add a magnet link above",
    "📺 На проектор": "📺 Cast",
    "Раздача": "Seeding",
    "Скачивается": "Downloading",
    "Скачан": "Downloaded",
    "✓ Скачан": "✓ Downloaded",
    "⏳ В поиске": "⏳ Searching",
    "В очереди": "Queued",
    "Пауза": "Paused",
    "Торрент-демон transmission-daemon недоступен": "transmission-daemon is unavailable",
    "Удалить задачу (файл останется)": "Remove task (keep file)",
    "Удалить из списка": "Remove from list",
    "↻ Повторить": "↻ Retry",
    "Музыка на диске (/mnt/nvme)": "Music on Drive (/mnt/nvme)",
    "Обновить список": "Refresh list",
    "🎧 Здесь": "🎧 Here",
    "▶ На плату": "▶ To board",
    "🔊 3.5 мм": "🔊 3.5 mm",
    "+ Очередь": "+ Queue",
    "Слушать всю папку прямо в браузере": "Play whole folder in browser",
    "Слушать трек в браузере (с автопереходом по папке)": "Play track in browser (auto-advance in folder)",
    "Слушать эту станцию прямо в браузере": "Play this station in browser",
    "Запустить станцию на плате (Kodi)": "Play station on board (Kodi)",
    "Нет поддерживаемых аудиофайлов": "No supported audio files",
    "Папка пуста": "Folder is empty",
    "Интернет-радио (/mnt/nvme/Radio)": "Internet Radio (/mnt/nvme/Radio)",
    "Интернет-радио": "Internet Radio",
    "Радио": "Radio",
    "Поиск станции или жанра...": "Search station or genre...",
    "Загрузка...": "Loading...",
    "Плейлисты в /mnt/nvme/Radio не найдены (будут видны после подключения платы)": "No playlists found in /mnt/nvme/Radio",
    "Ничего не найдено по фильтру": "No matches for this filter",
    "Пока нет частых станций — запустите любую станцию кнопкой ▶ На плату или 🎧 Здесь, и самые популярные появятся здесь автоматически": "No favourites yet — play any station with ▶ To board or 🎧 Here and your top stations will appear here automatically",
    "Общее": "General",
    "Яндекс Музыка": "Yandex Music",

    // Smart home & TV tab
    "Усилитель, ТВ и Проектор": "Amplifier, TV & Projector",
    "Усилитель: —": "Amp: —",
    "Усилитель: ВКЛ": "Amp: ON",
    "Усилитель: ВЫКЛ": "Amp: OFF",
    "Питание усилителя (SmartLife / MQTT)": "Amplifier power (SmartLife / MQTT)",
    "Авто по звуку": "Auto by audio",
    "Ручной ВКЛ": "Force ON",
    "Ручной ВЫКЛ": "Force OFF",
    "Авто": "Auto",
    "Вручную": "Manual",
    "Мост: оффлайн": "Bridge: offline",
    "ТВ (HDMI-CEC)": "TV (HDMI-CEC)",
    "ТВ Вкл (CEC)": "TV On (CEC)",
    "Включить ТВ": "Turn TV on",
    "ТВ Вход Pi (CEC)": "TV Input Pi (CEC)",
    "Вход Pi": "Pi Input",
    "ТВ Выкл (CEC)": "TV Off (CEC)",
    "Проектор (IR)": "Projector (IR)",
    "Проектор Вкл (IR)": "Projector On (IR)",
    "Проектор Выкл (IR)": "Projector Off (IR)",
    "Сцена SmartLife": "SmartLife scene",
    "Принудительно: ВКЛ": "Forced: ON",
    "Таймер сна": "Sleep Timer",
    "Выключен": "Off",
    "15 мин": "15 min",
    "30 мин": "30 min",
    "60 мин": "60 min",
    "90 мин": "90 min",
    "Отменить": "Cancel",
    "Выключать усилитель по истечении таймера": "Turn off amplifier when timer expires",
    "Остановит музыку, освободит канал и при включённой опции выключит усилитель через SmartLife/MQTT": "Stops playback, releases the channel, and powers off the amp via SmartLife/MQTT if enabled",
    "Таймер сна отменён": "Sleep timer cancelled",
    "Ночной лимит громкости": "Night Volume Limit",
    "Ограничение по расписанию": "Scheduled limit",
    "Окно времени:": "Time window:",
    "Потолок ночью:": "Night cap:",
    "Сохранить время": "Save schedule",
    "Потолок 45% (23:00 – 08:00)": "Cap 45% (23:00 – 08:00)",
    "Ночное расписание сохранено": "Night schedule saved",
    "Ночной лимит": "Night limit",
    "Звонок в домофон": "Doorbell / Announcements",
    "Приглушит музыку": "Ducks music",
    "Фраза для озвучки поверх музыки...": "Phrase to speak over music...",
    "Озвучить": "Speak",
    "Только звонок": "Chime only",
    "Тест звонка / TTS": "Test chime / TTS",
    "+ В пресеты": "+ Save preset",
    "Пора ужинать": "Dinner is ready",
    "Калитка открыта": "Gate is open",
    "Внимание, проверьте датчики воды": "Warning: check water sensors",
    "Проверка голосового оповещения": "Voice announcement test",
    "Звонок воспроизведён": "Chime played",
    "Оповещение озвучено": "Announcement spoken",
    "Добавлено в быстрые кнопки": "Added to quick presets",
    "Введите текст оповещения": "Enter announcement text",
    "Введите фразу": "Enter a phrase",
    "Экран (HDMI)": "Display (HDMI)",
    "HDMI: н/д": "HDMI: n/a",
    "HDMI подключён": "HDMI connected",
    "HDMI отключён": "HDMI disconnected",
    "Авто (по HDMI)": "Auto (by HDMI)",
    "Заставки Aerials": "Aerials screensaver",
    "Рабочий стол KDE Plasma": "KDE Plasma desktop",
    "Без графики (headless)": "Headless (no display)",
    "Без экрана": "Headless",
    "Сейчас: Авто": "Current: Auto",
    "Сменить режим экрана?": "Switch display mode?",
    "Переключить": "Switch",

    // System & Logs tab
    "Состояние Orange Pi 3B": "Orange Pi 3B Status",
    "Температура CPU": "CPU Temperature",
    "Нагрузка CPU": "CPU Load",
    "RAM (из 2 ГБ)": "RAM",
    "Свободно /": "Free /",
    "Кэш TTS / Aerials": "TTS / Aerials Cache",
    "Количество включений": "Boot Count",
    "Надёжность и Бэкапы": "Reliability & Backups",
    "Ожидание проверки": "Waiting for check",
    "Создать бэкап сейчас": "Create backup now",
    "Watchdog проверяет сервисы, NVMe, температуру и RAM каждые 2 минуты": "Watchdog checks services, NVMe, temperature, and RAM every 2 minutes",
    "Отчёт watchdog появится после первого запуска hifi-watchdog.timer": "Watchdog report will appear after the first run of hifi-watchdog.timer",
    "Бэкапов пока нет (/mnt/nvme/.backups)": "No backups yet (/mnt/nvme/.backups)",
    "Всё в норме": "All healthy",
    "Внимание": "Warning",
    "Критично": "Critical",
    "Нет отчёта": "No report",
    "Не примонтирован": "Not mounted",
    "Сервисы и журналы": "Services & Logs",
    "Перезапуск и логи без SSH": "Restart & view logs without SSH",
    "Лог сервиса": "Service log",
    "Скрыть": "Hide",
    "Логи": "Logs",
    "Рестарт": "Restart",
    "Проверка": "Check",
    "Вкл": "On",
    "Выкл": "Off",
    "н/д": "n/a",
    "(пусто)": "(empty)",
    "Без названия": "Untitled",

    // Dialogs & navigation
    "Подтвердите действие": "Confirm action",
    "Подтвердить": "Confirm",
    "Отмена": "Cancel",
    "Нужен PIN-код доступа": "Access PIN required",
    "Нужен токен доступа": "Access token required",
    "Управление защищено токеном (": "Control is protected by token (",
    "). Введите его один раз — он сохранится в этом браузере.": "). Enter it once — it will be saved in this browser.",
    "Токен доступа": "Access token",
    "Токен сохранён": "Token saved",
    "Позже": "Later",
    "Войти": "Sign in",
    "← Наверх": "← Top",
    "Наверх страницы": "Scroll to top",
    "← Пульт": "← Remote",
    "Канал освобождён": "Channel released",
    "Введите исполнителя и название трека": "Enter artist and track title",
    "Нет названия трека для поиска": "No track title to search",
    "Нет скачанных треков для очистки": "No completed tracks to clear",
    "Нет треков с ошибкой": "No failed tracks",
    "Уже на диске": "Already on disk",
    "Воспроизведение": "Playback",
    "Обложка": "Cover art",

    // Now Playing page
    "1. Стекло": "1. Glass",
    "2. Винил": "2. Vinyl",
    "3. Студия Hi-Fi": "3. Hi-Fi Studio",
    "4. Хаб дома": "4. Home Hub",
    "Демо-трек": "Demo track",
    "Выкл демо": "Stop demo",
    "Spotify Connect (Демо)": "Spotify Connect (Demo)",
    "Подключите телефон, AirPlay, Spotify или DLNA": "Connect via phone, AirPlay, Spotify, or DLNA",
    "Подключите AirPlay, Spotify, Bluetooth или DLNA": "Connect via AirPlay, Spotify, Bluetooth, or DLNA",
    "Выберите источник с телефона или в пульте": "Choose a source from your phone or remote",
    "Активный источник": "Active source",
    "Быстрое управление домом": "Quick home controls",
    "Ожидание сигнала": "Waiting for signal",
    "Нажать для выбора": "Click to select",
  };

  // Dynamic pattern translations (regex -> replacer)
  const PATTERNS = [
    [/^(\d+) подключено$/, "$1 connected"],
    [/^Все \((\d+)\)$/, "All ($1)"],
    [/^⭐ Любимые \((\d+)\)$/, "⭐ Favourites ($1)"],
    [/^Внимание \((\d+)\)$/, "Warning ($1)"],
    [/^Ошибка \((\d+)\)$/, "Error ($1)"],
    [/^Активен \(до (\d+)%\)$/, "Active (max $1%)"],
    [/^АКТИВЕН: потолок (\d+)% \((.+)\)$/, "ACTIVE: cap $1% ($2)"],
    [/^Расписание (.+), потолок (\d+)%$/, "Schedule $1, cap $2%"],
    [/^Выкл \((.+)\)$/, "Off ($1)"],
    [/^Осталось (.+)$/, "Remaining $1"],
    [/^Таймер сна: (\d+) мин$/, "Sleep timer: $1 min"],
    [/^Авто \(выкл через (\d+)с\)$/, "Auto (off in $1s)"],
    [/^Усилитель: (.+)$/, "Amp: $1"],
    [/^Журнал (.+)$/, "Log: $1"],
    [/^Перезапущен: (.+)$/, "Restarted: $1"],
    [/^Выбран источник: (.+)$/, "Selected source: $1"],
    [/^Режим экрана: (.+)$/, "Display mode: $1"],
    [/^Тема: (.+)$/, (_, v) => `Theme: ${EN[v] || v}`],
    [/^Тема оформления: (.+?)\. Нажмите, чтобы переключить$/, (_, v) => `Theme: ${EN[v] || v}. Click to switch`],
    [/^Тема оформления: (.+)$/, (_, v) => `Theme: ${EN[v] || v}`],
    [/^Плата: (.+)$/, "Board: $1"],
    [/^Радио · (.+)$/, "Radio · $1"],
    [/^Радио: (.+)$/, "Radio: $1"],
    [/^Радио на плате: (.+)$/, "Radio on board: $1"],
    [/^Слушаем в браузере: (.+)$/, "Playing in browser: $1"],
    [/^Папка в браузере: (.+) \((\d+) трек\.\)$/, "Folder in browser: $1 ($2 tracks)"],
    [/^В папке «(.+)» нет аудиофайлов$/, 'No audio files in "$1"'],
    [/^На плате: (.+)$/, "On board: $1"],
    [/^На плате играет папка: (.+)$/, "Playing folder on board: $1"],
    [/^В очередь на плате: (.+)$/, "Queued on board: $1"],
    [/^Отправлено на проектор: (.+)$/, "Cast to projector: $1"],
    [/^Через TorrServer на проектор: (.+)$/, "Streaming via TorrServer: $1"],
    [/^В TorrServer \((.+)\):$/, "To TorrServer ($1):"],
    [/^Добавлено в загрузку: (.+)$/, "Added to download: $1"],
    [/^Очищено готовых: (\d+)$/, "Cleared completed: $1"],
    [/^Повторно запущено: (\d+)$/, "Retried: $1"],
    [/^сиды: (\d+)$/, "seeders: $1"],
    [/^([\d.]+) ГБ своб\.$/, "$1 GB free"],
    [/^([\d.]+) ГБ$/, "$1 GB"],
    [/^([\d.]+)\/([\d.]+) МБ$/, "$1/$2 MB"],
    [/^([\d.]+) МБ \/ ([\d.]+) МБ$/, "$1 MB / $2 MB"],
    [/^([\d.]+) МБ\/с$/, "$1 MB/s"],
    [/^([\d.]+) МБ$/, "$1 MB"],
    [/^([\d.]+) \/ ([\d.]+) МБ \((\d+)%\)$/, "$1 / $2 MB ($3%)"],
    [/^Последняя проверка: (.+?) · Telegram: (настроен|выкл)$/, (_, t, tg) => `Last check: ${t} · Telegram: ${tg === "настроен" ? "configured" : "off"}`],
    [/^Бэкап создан: (.+?) \(([\d.]+) МБ\)$/, "Backup created: $1 ($2 MB)"],
    [/^Озвучено: (.+)$/, "Spoken: $1"],
    [/^Трек уже скачан: (.+)$/, "Track already downloaded: $1"],
    [/^Уже в библиотеке: (.+)$/, "Already in library: $1"],
    [/^Уже в списке поиска: (.+)$/, "Already in wishlist: $1"],
    [/^Идёт поиск\/скачивание: (.+)$/, "Searching/downloading: $1"],
    [/^Добавлено в автопоиск: (.+)$/, "Added to auto-search: $1"],
    [/^Ошибка поиска \((.+)\) — нажми для повтора$/, "Search error ($1) — click to retry"],
    [/^Ошибка: (.+)$/, "Error: $1"],
    [/^Ошибка BT: (.+)$/, "BT error: $1"],
    [/^Бэкап: (.+)$/, "Backup: $1"],
    [/^Логи: (.+)$/, "Logs: $1"],
    [/^Рестарт: (.+)$/, "Restart: $1"],
    [/^Система: (.+)$/, "System: $1"],
    [/^Радио: (.+)$/, "Radio: $1"],
    [/^Файлы: (.+)$/, "Files: $1"],
    [/^Фильмы: (.+)$/, "Movies: $1"],
    [/^Торрент: (.+)$/, "Torrent: $1"],
    [/^Торренты: (.+)$/, "Torrents: $1"],
    [/^Поиск: (.+)$/, "Search: $1"],
    [/^Очистка: (.+)$/, "Clear: $1"],
    [/^Повтор: (.+)$/, "Retry: $1"],
    [/^Удаление: (.+)$/, "Delete: $1"],
    [/^Автопоиск: (.+)$/, "Auto-search: $1"],
    [/^Таймер сна: (.+)$/, "Sleep timer: $1"],
    [/^Ночной режим: (.+)$/, "Night mode: $1"],
    [/^Расписание: (.+)$/, "Schedule: $1"],
    [/^Звонок: (.+)$/, "Chime: $1"],
    [/^Оповещение: (.+)$/, "Announcement: $1"],
    [/^Экран: (.+)$/, "Display: $1"],
    [/^ТВ: (.+)$/, "TV: $1"],
    [/^Проектор: (.+)$/, "Projector: $1"],
    [/^(.+?): (включён|отключён|подключено|отключено)$/, (_, name, st) => {
      const m = { "включён": "enabled", "отключён": "disabled", "подключено": "connected", "отключено": "disconnected" };
      return `${name}: ${m[st] || st}`;
    }],
    [/^Экран переключится на режим «(.+?)»\. Картинка на HDMI может ненадолго пропасть\.$/, (_, m) => `Display will switch to "${EN[m] || m}". HDMI output may blink briefly.`],
  ];

  const origText = new WeakMap();
  const origAttrs = new WeakMap();
  let origTitle = null;
  let currentLang = detectLang();
  let applying = false;

  function detectLang() {
    try {
      const saved = localStorage.getItem(LANG_KEY);
      if (SUPPORTED.includes(saved)) return saved;
    } catch (_e) {}
    const nav = (navigator.language || "ru").toLowerCase();
    return nav.startsWith("ru") ? "ru" : "en";
  }

  function translateString(raw, lang) {
    if (lang !== "en" || !raw) return raw;
    const lead = raw.match(/^\s*/)[0];
    const trail = raw.match(/\s*$/)[0];
    const core = raw.slice(lead.length, raw.length - trail.length);
    if (!core) return raw;
    if (Object.prototype.hasOwnProperty.call(EN, core)) return lead + EN[core] + trail;
    for (let i = 0; i < PATTERNS.length; i += 1) {
      const [re, rep] = PATTERNS[i];
      if (re.test(core)) return lead + core.replace(re, rep) + trail;
    }
    return raw;
  }

  function shouldSkip(node) {
    let el = node.nodeType === 1 ? node : node.parentElement;
    if (!el) return true;
    const tag = el.tagName;
    if (tag === "SCRIPT" || tag === "STYLE" || tag === "CODE" || tag === "PRE" || tag === "TEXTAREA") return true;
    if (el.id === "logBox" || el.classList?.contains("log-box")) return true;
    return false;
  }

  function applyTextNode(node, lang, prevLang) {
    if (shouldSkip(node)) return;
    const val = node.nodeValue;
    if (!val || !val.trim()) return;
    const cmpLang = prevLang || currentLang;
    if (!origText.has(node)) {
      origText.set(node, val);
    } else if (val !== translateString(origText.get(node), cmpLang) && val !== origText.get(node)) {
      // App JS updated this text node to a new value (assumed Russian source).
      origText.set(node, val);
    }
    const base = origText.get(node);
    const next = translateString(base, lang);
    if (node.nodeValue !== next) node.nodeValue = next;
  }

  function applyElementAttrs(el, lang, prevLang) {
    if (el.tagName === "SCRIPT" || el.tagName === "STYLE") return;
    const cmpLang = prevLang || currentLang;
    let map = origAttrs.get(el);
    for (const attr of ATTRS) {
      if (!el.hasAttribute(attr)) continue;
      const val = el.getAttribute(attr);
      if (!val) continue;
      if (!map) {
        map = {};
        origAttrs.set(el, map);
      }
      if (!(attr in map) || (val !== translateString(map[attr], cmpLang) && val !== map[attr])) {
        map[attr] = val;
      }
      const next = translateString(map[attr], lang);
      if (val !== next) el.setAttribute(attr, next);
    }
  }

  function walk(root, lang, prevLang) {
    if (!root) return;
    if (root.nodeType === 3) {
      applyTextNode(root, lang, prevLang);
      return;
    }
    if (root.nodeType !== 1 && root.nodeType !== 9) return;
    if (root.nodeType === 1) {
      if (root.tagName === "SCRIPT" || root.tagName === "STYLE") return;
      applyElementAttrs(root, lang, prevLang);
    }
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    let n = walker.nextNode();
    while (n) {
      if (n.nodeType === 3) applyTextNode(n, lang, prevLang);
      else applyElementAttrs(n, lang, prevLang);
      n = walker.nextNode();
    }
  }

  function updateSwitcherUI(lang) {
    const sel = document.getElementById("langSelect");
    if (sel && sel.value !== lang) sel.value = lang;
  }

  function applyAll(lang, prevLang) {
    if (applying) return;
    applying = true;
    try {
      document.documentElement.lang = lang;
      if (origTitle === null) origTitle = document.title;
      document.title = translateString(origTitle, lang);
      walk(document.body, lang, prevLang);
      currentLang = lang;
      updateSwitcherUI(lang);
    } finally {
      applying = false;
    }
  }

  function setLang(lang) {
    const next = SUPPORTED.includes(lang) ? lang : "ru";
    const prev = currentLang;
    try { localStorage.setItem(LANG_KEY, next); } catch (_e) {}
    applyAll(next, prev);
  }

  function init() {
    const sel = document.getElementById("langSelect");
    if (sel) {
      sel.value = currentLang;
      sel.addEventListener("change", () => setLang(sel.value));
    }
    applyAll(currentLang);
    const mo = new MutationObserver((mutations) => {
      if (applying) return;
      applying = true;
      try {
        for (const m of mutations) {
          if (m.type === "characterData") {
            applyTextNode(m.target, currentLang);
          } else if (m.type === "attributes" && m.target) {
            applyElementAttrs(m.target, currentLang);
          } else if (m.type === "childList") {
            for (const added of m.addedNodes) walk(added, currentLang);
          }
        }
      } finally {
        applying = false;
      }
    });
    mo.observe(document.body, {
      subtree: true,
      childList: true,
      characterData: true,
      attributes: true,
      attributeFilter: ATTRS,
    });
  }

  window.hifiI18n = {
    getLang: () => currentLang,
    setLang,
    t: (s) => translateString(s, currentLang),
    supported: SUPPORTED.slice(),
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
