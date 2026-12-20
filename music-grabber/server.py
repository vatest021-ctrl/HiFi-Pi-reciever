import json
import os
import shutil
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from downloader import (
    COOKIES_FILE,
    MUSIC_ROOT,
    DownloadManager,
    YandexAuthManager,
    load_config,
    query_throttle_state,
    save_config,
    trigger_kodi_scan,
    trigger_library_scans,
)

MANAGER = DownloadManager()
YM_AUTH = YandexAuthManager()


class NetSpeedMonitor:
    def __init__(self, iface: str = "wlan0") -> None:
        self._rx_path = Path(f"/sys/class/net/{iface}/statistics/rx_bytes")
        self._lock = threading.Lock()
        self._last_bytes = self._read_bytes()
        self._last_ts = time.monotonic()
        self._speed_bps = 0.0

    def _read_bytes(self) -> int:
        try:
            return int(self._rx_path.read_text().strip())
        except Exception:
            return 0

    def get_speed_bps(self) -> float:
        now = time.monotonic()
        cur = self._read_bytes()
        with self._lock:
            dt = now - self._last_ts
            if dt >= 0.8:
                delta = max(0, cur - self._last_bytes)
                self._speed_bps = delta / dt
                self._last_bytes = cur
                self._last_ts = now
            return self._speed_bps


NET_MON = NetSpeedMonitor("wlan0")

HTML_PAGE = r"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<title>HiFi Music Grabber</title>
<style>
  :root { --bg:#0f1117; --card:#181c26; --bd:#272d3d; --tx:#eef1f7; --mut:#94a0b8; --acc:#4f8cff; --ok:#2ec27e; --err:#e05260; }
  * { box-sizing:border-box; }
  body { margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; background:var(--bg); color:var(--tx); padding:16px; }
  .wrap { max-width:760px; margin:0 auto; display:flex; flex-direction:column; gap:14px; }
  .card { background:var(--card); border:1px solid var(--bd); border-radius:14px; padding:16px; }
  h1 { margin:0 0 4px; font-size:20px; }
  .sub { color:var(--mut); font-size:13px; }
  label { display:block; font-size:13px; color:var(--mut); margin-bottom:6px; }
  input, select, textarea { width:100%; background:#0c0e14; color:var(--tx); border:1px solid var(--bd); border-radius:10px; padding:11px 12px; font-size:15px; }
  textarea { min-height:90px; font-family:monospace; font-size:12px; }
  .row { display:flex; gap:10px; flex-wrap:wrap; margin-top:10px; }
  .row > * { flex:1 1 140px; }
  button { width:100%; border:0; border-radius:10px; padding:12px 14px; font-size:15px; font-weight:600; cursor:pointer; background:var(--acc); color:#fff; }
  button.sec { background:#252b3b; color:var(--tx); }
  .pills { display:flex; gap:8px; flex-wrap:wrap; margin-top:8px; }
  .pill { font-size:12px; padding:4px 10px; border-radius:999px; background:#222838; color:var(--mut); }
  .speed { font-size:13px; font-weight:700; color:var(--ok); background:#132a22; border:1px solid #1f4f3d; padding:4px 10px; border-radius:999px; }
  .pbar-wrap { width:100%; height:14px; background:#0c0e14; border:1px solid var(--bd); border-radius:999px; overflow:hidden; margin:10px 0 6px; }
  .pbar-fill { height:100%; width:0%; background:linear-gradient(90deg, var(--acc), var(--ok)); transition:width .4s ease; }
  .active-list { list-style:none; margin:8px 0 0; padding:0; display:flex; flex-direction:column; gap:5px; }
  .active-list li { font-size:13px; background:#0c0e14; border:1px solid var(--bd); border-radius:8px; padding:7px 10px; display:flex; align-items:center; gap:8px; }
  .dot { width:8px; height:8px; border-radius:50%; background:var(--acc); flex:0 0 8px; animation:pulse 1.1s infinite; }
  @keyframes pulse { 0%,100%{opacity:1} 50%{opacity:.25} }
  .job { border-top:1px solid var(--bd); padding-top:10px; margin-top:10px; }
  .job:first-child { border-top:0; padding-top:0; margin-top:0; }
  .st { font-size:12px; font-weight:700; text-transform:uppercase; }
  .st.running { color:var(--acc); }
  .st.done { color:var(--ok); }
  .st.error { color:var(--err); }
  .st.queued { color:var(--mut); }
  pre { background:#0c0e14; border:1px solid var(--bd); border-radius:8px; padding:8px; font-size:11px; overflow:auto; max-height:190px; margin:8px 0 0; white-space:pre-wrap; word-break:break-word; color:#cbd5e1; }
  details summary { cursor:pointer; font-weight:600; }
  .msg { font-size:13px; margin-top:8px; color:var(--ok); }
  ul.files { margin:8px 0 0; padding-left:18px; font-size:13px; color:#cbd5e1; max-height:220px; overflow:auto; }
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
      <h1>HiFi-Receiver · Загрузчик музыки</h1>
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
        <a id="receiverNavBtn" href="#" class="pill" style="text-decoration:none;background:#1a2b44;color:#bae6fd;border:1px solid #38bdf8;">Пульт ресивера (:8091)</a>
        <a id="npNavBtn" href="#" class="pill" style="text-decoration:none;background:#1f2738;color:#eef1f7;">Сейчас играет</a>
        <span class="pill" id="btThrottlePill" style="display:none;background:#3a270c;color:#fcd34d;border:1px solid #f59e0b;">BT: скорость снижена</span>
        <span class="speed" id="speedBadge">Скорость: 0.00 МБ/с</span>
      </div>
    </div>
    <div class="sub" id="diskInfo">Загрузка статуса NVMe...</div>
    <div class="pills">
      <span class="pill">YouTube / YT Music</span>
      <span class="pill">Spotify</span>
      <span class="pill">Яндекс Музыка</span>
      <span class="pill">→ /mnt/nvme/Music + Kodi</span>
    </div>
  </div>

  <div class="card">
    <label for="url">Ссылка на трек, альбом или плейлист (или <code>ym:likes</code> для лайков Яндекса)</label>
    <input id="url" type="text" placeholder="Ссылка (YouTube/Spotify/Яндекс) или Название трека">
    <div class="row">
      <div>
        <label for="fmt">Формат</label>
        <select id="fmt">
          <option value="original">Оригинал (без перекодирования — макс. скорость)</option>
          <option value="mp3">MP3 (320 kbps)</option>
          <option value="m4a">M4A / AAC</option>
          <option value="opus">Opus</option>
          <option value="flac">FLAC</option>
        </select>
      </div>
      <div>
        <label for="src">Источник</label>
        <select id="src">
          <option value="auto">Автоопределение</option>
          <option value="youtube">YouTube / YT Music</option>
          <option value="spotify">Spotify</option>
          <option value="yandex">Яндекс Музыка</option>
          <option value="search">Поиск трека (Яндекс → YouTube)</option>
        </select>
      </div>
    </div>
    <div class="row">
      <button onclick="enqueue()">Скачать на NVMe</button>
      <button class="sec" onclick="scanKodi()">Обновить Kodi + Navidrome</button>
    </div>
    <div class="msg" id="actionMsg"></div>
  </div>

  <div class="card" id="activeCard" style="display:none;">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
      <span style="font-weight:600;" id="activeTitle">Активная загрузка</span>
      <span class="sub" id="activeStats" style="font-weight:700;color:var(--tx);"></span>
    </div>
    <div class="pbar-wrap"><div class="pbar-fill" id="pbarFill"></div></div>
    <div class="sub" id="pbarText"></div>
    <div style="font-size:12px;color:var(--mut);margin-top:10px;">Сейчас качается:</div>
    <ul class="active-list" id="activeTracks"></ul>
  </div>

  <div class="card">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px;">
      <span style="font-weight:600;">Автопоиск и скачивание (<span id="wlCount">0</span>)</span>
      <div style="display:flex;gap:8px;">
        <button class="sec" style="width:auto;padding:6px 10px;font-size:12px;" onclick="retryWishlist()">Повторить ошибки</button>
        <button class="sec" style="width:auto;padding:6px 10px;font-size:12px;" onclick="clearDoneWishlist()">Очистить готовые</button>
      </div>
    </div>
    <div id="wlList" class="sub">Пока пусто</div>
  </div>

  <div class="card">
    <div style="font-weight:600;margin-bottom:8px;">Очередь и журнал загрузок (новые сверху)</div>
    <div id="jobs" class="sub">Пока пусто</div>
  </div>

  <div class="card">
    <div style="display:flex;justify-content:space-between;align-items:center;">
      <span style="font-weight:600;">Последние файлы на NVMe</span>
      <button class="sec" style="width:auto;padding:6px 12px;font-size:13px;" onclick="loadFiles()">Обновить</button>
    </div>
    <ul class="files" id="filesList"><li>Загрузка...</li></ul>
  </div>

  <div class="card">
    <details>
      <summary>Настройки (токен Яндекс Музыки / YouTube cookies.txt)</summary>
      <div style="margin-top:12px;">
        <div class="row" style="margin-bottom:10px;">
          <button class="sec" type="button" onclick="startYmAuth()">Войти в Яндекс по коду (автоматически)</button>
        </div>
        <div id="ymAuthBox" class="sub" style="margin-bottom:10px;"></div>
        <label for="ymToken">Или вставьте OAuth-токен Яндекс Музыки вручную</label>
        <input id="ymToken" type="password" placeholder="Вставьте токен (y0_...) для скачивания треков Яндекс Музыки">
        <label for="ytCookies" style="margin-top:10px;">YouTube cookies.txt (опционально, для возрастных/закрытых треков)</label>
        <textarea id="ytCookies" placeholder="# Netscape HTTP Cookie File"></textarea>
        <div class="row">
          <button onclick="saveSettings()">Сохранить настройки</button>
        </div>
        <div class="msg" id="cfgMsg"></div>
      </div>
    </details>
  </div>
</div>

<script>
async function api(path, body) {
  const opts = body !== undefined
    ? { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify(body) }
    : {};
  const r = await fetch(path, opts);
  const data = await r.json().catch(() => ({ ok: false, error: "HTTP " + r.status }));
  if (!r.ok && data.ok !== false) data.ok = false;
  return data;
}
function esc(s) {
  return String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
}
function fmtSpeed(bps) {
  const mb = bps / (1024 * 1024);
  const mbit = (bps * 8) / 1e6;
  return `${mb.toFixed(2)} МБ/с (${mbit.toFixed(1)} Мбит/с)`;
}
document.getElementById("receiverNavBtn").href = `${location.protocol}//${location.hostname}:8091/`;
document.getElementById("npNavBtn").href = `${location.protocol}//${location.hostname}:8091/now-playing`;
let lastDoneCount = -1;
let lastTrackCount = -1;
async function refresh() {
  try {
    const data = await api("/api/status");
    renderYmAuth(data.yandex_auth);
    document.getElementById("btThrottlePill").style.display = data.bt_throttled ? "" : "none";
    document.getElementById("speedBadge").textContent = "Скорость: " + fmtSpeed(data.speed_bps || 0);
    document.getElementById("diskInfo").textContent =
      `NVMe свободно: ${data.disk_free_gb} ГБ · Треков в /mnt/nvme/Music: ${data.track_count} · Токен Яндекс: ${data.has_yandex_token ? "задан" : "не задан"}`;
    const jobs = data.jobs || [];
    const doneCount = jobs.filter(j => j.status === "done").length;
    if ((lastDoneCount !== -1 && doneCount !== lastDoneCount) || (lastTrackCount !== -1 && data.track_count !== lastTrackCount)) loadFiles();
    lastDoneCount = doneCount;
    lastTrackCount = data.track_count;

    const running = jobs.find(j => j.status === "running");
    const activeCard = document.getElementById("activeCard");
    if (running) {
      activeCard.style.display = "";
      document.getElementById("activeTitle").textContent = `Качается: ${running.source.toUpperCase()} (${running.url})`;
      document.getElementById("activeStats").textContent = `${running.percent || 0}%`;
      document.getElementById("pbarFill").style.width = `${running.percent || 0}%`;
      document.getElementById("pbarText").textContent = running.total > 0
        ? `Осталось: ${Math.max(0, running.total - running.done)} · Обработано ${running.done} из ${running.total} (новых: ${running.downloaded}, пропущено: ${running.skipped}, ошибок: ${running.errors})`
        : `Выполняется загрузка...`;
      const at = running.active_tracks || [];
      document.getElementById("activeTracks").innerHTML = at.length
        ? at.map(t => `<li><span class="dot"></span><span>${esc(t)}</span></li>`).join("")
        : `<li><span class="dot"></span><span>Подготовка списка / завершение...</span></li>`;
    } else {
      activeCard.style.display = "none";
    }

    const box = document.getElementById("jobs");
    if (!jobs.length) {
      box.innerHTML = "<span class=sub>Очередь пуста</span>";
    } else {
      box.innerHTML = jobs.map(j => `
        <div class="job">
          <div><span class="st ${esc(j.status)}">${esc(j.status)}</span> · <b>${esc(j.source)}</b> (${esc(j.fmt)})${j.total ? ` · ${j.done}/${j.total} (${j.percent}%)` : ""}</div>
          <div class="sub" style="word-break:break-all;">${esc(j.url)}</div>
          ${j.logs && j.logs.length ? `<pre>${esc([...j.logs].reverse().join("\n"))}</pre>` : ""}
        </div>`).join("");
    }

    const wl = data.wishlist || [];
    document.getElementById("wlCount").textContent = String(wl.length);
    const wlBox = document.getElementById("wlList");
    if (!wl.length) {
      wlBox.innerHTML = "<span class=sub>Список автопоиска пуст</span>";
    } else {
      const wlMap = { queued: "В очереди", downloading: "Скачивается", downloaded: "Скачан", error: "Ошибка" };
      const stCls = { queued: "queued", downloading: "running", downloaded: "done", error: "error" };
      wlBox.innerHTML = wl.map(w => `
        <div class="job" style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
          <div style="min-width:0;flex:1;">
            <div><span class="st ${esc(stCls[w.status] || 'queued')}">${esc(wlMap[w.status] || w.status)}</span> · <b>${esc(w.query)}</b></div>
            <div class="sub">${esc([w.station ? "Радио: " + w.station : "", w.resolved_via ? "через " + w.resolved_via : "", w.error || ""].filter(Boolean).join(" · "))}</div>
          </div>
          <button class="sec" style="width:auto;padding:4px 10px;font-size:12px;" onclick="delWishlist('${esc(w.id)}')">✕</button>
        </div>`).join("");
    }
  } catch (e) {
    document.getElementById("diskInfo").textContent = "Ошибка связи с сервером: " + e.message;
  }
}
async function retryWishlist() {
  await api("/api/wishlist/retry", "POST", {});
  refresh();
}
async function clearDoneWishlist() {
  await api("/api/wishlist/delete", "POST", { clear_done: true });
  refresh();
}
async function delWishlist(id) {
  await api("/api/wishlist/delete", "POST", { id });
  refresh();
}
async function enqueue() {
  const msg = document.getElementById("actionMsg");
  const url = document.getElementById("url").value.trim();
  const fmt = document.getElementById("fmt").value;
  const source = document.getElementById("src").value;
  if (!url) {
    msg.style.color = "var(--err)";
    msg.textContent = "Вставьте ссылку на трек, альбом или плейлист.";
    return;
  }
  try {
    const res = await api("/api/enqueue", { url, fmt, source: source === "auto" ? null : source });
    msg.style.color = res.ok ? "var(--ok)" : "var(--err)";
    msg.textContent = res.ok ? "Добавлено в очередь!" : ("Ошибка: " + (res.error || "неизвестная"));
    if (res.ok) document.getElementById("url").value = "";
    refresh();
  } catch (e) {
    msg.style.color = "var(--err)";
    msg.textContent = "Ошибка запроса: " + e.message;
  }
}
async function startYmAuth() {
  const box = document.getElementById("ymAuthBox");
  box.textContent = "Запрашиваю код у Яндекса...";
  try {
    const res = await api("/api/yandex-auth-start", {});
    if (!res.ok) {
      box.innerHTML = `<span style="color:#e05260;">Ошибка: ${esc(res.error || "не удалось")}</span>`;
      return;
    }
    renderYmAuth(res.auth);
  } catch (e) {
    box.innerHTML = `<span style="color:#e05260;">Ошибка запроса: ${esc(e.message)}</span>`;
  }
}
function renderYmAuth(a) {
  const el = document.getElementById("ymAuthBox");
  if (!a || a.status === "idle") { el.innerHTML = ""; return; }
  if (a.status === "waiting") {
    el.innerHTML = `Откройте <a href="${esc(a.verification_url)}" target="_blank" style="color:#4f8cff;">${esc(a.verification_url)}</a> и введите код: <b style="font-size:16px;color:#fff;">${esc(a.user_code)}</b>`;
  } else if (a.status === "done") {
    el.innerHTML = `<span style="color:#2ec27e;">Токен Яндекс Музыки успешно получен и сохранён!</span>`;
  } else if (a.status === "error") {
    el.innerHTML = `<span style="color:#e05260;">Ошибка входа: ${esc(a.error)}</span>`;
  }
}
async function scanKodi() {
  const msg = document.getElementById("actionMsg");
  try {
    const res = await api("/api/kodi-scan", {});
    msg.style.color = res.ok ? "var(--ok)" : "var(--err)";
    msg.textContent = res.ok ? "Команда сканирования отправлена в Kodi." : "Kodi не отвечает (возможно, не запущен).";
  } catch (e) {
    msg.style.color = "var(--err)";
    msg.textContent = "Ошибка: " + e.message;
  }
}
async function loadFiles() {
  const ul = document.getElementById("filesList");
  try {
    const res = await api("/api/files");
    ul.innerHTML = res.files && res.files.length ? res.files.map(f => `<li>${esc(f)}</li>`).join("") : "<li>Пока нет аудиофайлов</li>";
  } catch (e) {
    ul.innerHTML = `<li>Ошибка загрузки списка: ${esc(e.message)}</li>`;
  }
}
async function saveSettings() {
  const msg = document.getElementById("cfgMsg");
  const yandex_token = document.getElementById("ymToken").value.trim();
  const youtube_cookies = document.getElementById("ytCookies").value.trim();
  const payload = {};
  if (yandex_token) payload.yandex_token = yandex_token;
  if (youtube_cookies) payload.youtube_cookies = youtube_cookies;
  if (!Object.keys(payload).length) {
    msg.style.color = "var(--err)";
    msg.textContent = "Введите токен или cookies перед сохранением.";
    return;
  }
  try {
    const res = await api("/api/settings", payload);
    msg.style.color = res.ok ? "var(--ok)" : "var(--err)";
    msg.textContent = res.ok ? "Сохранено!" : ("Ошибка: " + (res.error || "не удалось"));
    document.getElementById("ymToken").value = "";
    refresh();
  } catch (e) {
    msg.style.color = "var(--err)";
    msg.textContent = "Ошибка сохранения: " + e.message;
  }
}
refresh();
loadFiles();
setInterval(refresh, 1500);
</script>
</body>
</html>
"""


def get_disk_stats() -> dict:
    free_gb = 0.0
    if Path("/mnt/nvme").exists():
        usage = shutil.disk_usage("/mnt/nvme")
        free_gb = round(usage.free / (1024 ** 3), 1)
    exts = {".mp3", ".m4a", ".opus", ".flac", ".ogg", ".wav"}
    count = 0
    if MUSIC_ROOT.exists():
        for p in MUSIC_ROOT.rglob("*"):
            if p.is_file() and p.suffix.lower() in exts:
                count += 1
    return {"disk_free_gb": free_gb, "track_count": count}


def list_recent_files(limit: int = 40):
    exts = {".mp3", ".m4a", ".opus", ".flac", ".ogg", ".wav"}
    if not MUSIC_ROOT.exists():
        return []
    items = [p for p in MUSIC_ROOT.rglob("*") if p.is_file() and p.suffix.lower() in exts]
    items.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return [str(p.relative_to(MUSIC_ROOT)) for p in items[:limit]]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _send_json(self, obj: dict, status: int = 200) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > 1_000_000:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_GET(self) -> None:
        if self.path == "/" or self.path.startswith("/?"):
            raw = HTML_PAGE.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if self.path == "/api/status":
            cfg = load_config()
            stats = get_disk_stats()
            bt_th = query_throttle_state()
            self._send_json({
                "ok": True,
                "jobs": MANAGER.list_jobs(),
                "wishlist": MANAGER.list_wishlist(),
                "has_yandex_token": bool(cfg.get("yandex_token")),
                "yandex_auth": YM_AUTH.get_state(),
                "has_cookies": COOKIES_FILE.exists() and COOKIES_FILE.stat().st_size > 0,
                "speed_bps": round(NET_MON.get_speed_bps(), 1),
                "bt_throttled": bool(bt_th.throttled),
                "bt_max_workers": int(bt_th.max_workers),
                **stats,
            })
            return

        if self.path == "/api/wishlist":
            self._send_json({"ok": True, "items": MANAGER.list_wishlist()})
            return

        if self.path == "/api/files":
            self._send_json({"ok": True, "files": list_recent_files()})
            return

        self._send_json({"ok": False, "error": "Not found"}, 404)

    def do_POST(self) -> None:
        try:
            body = self._read_json()
        except Exception as exc:
            self._send_json({"ok": False, "error": str(exc)}, 400)
            return

        if self.path == "/api/enqueue":
            url = str(body.get("url", "")).strip()
            if not url:
                self._send_json({"ok": False, "error": "Пустая ссылка"}, 400)
                return
            job = MANAGER.enqueue(url=url, fmt=body.get("fmt", "original"), source=body.get("source"))
            self._send_json({"ok": True, "job": job.to_dict()})
            return

        if self.path == "/api/wishlist/add":
            try:
                item, created = MANAGER.add_wishlist_item(
                    query=str(body.get("query", "")),
                    artist=str(body.get("artist", "")),
                    title=str(body.get("title", "")),
                    station=str(body.get("station", "")),
                    source_name=str(body.get("source_name", "")),
                    fmt=str(body.get("fmt", "original")),
                )
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
                return
            self._send_json({"ok": True, "item": item, "created": created, "items": MANAGER.list_wishlist()})
            return

        if self.path == "/api/wishlist/retry":
            count = MANAGER.retry_wishlist_errors()
            self._send_json({"ok": True, "retried": count, "items": MANAGER.list_wishlist()})
            return

        if self.path == "/api/wishlist/delete":
            if body.get("clear_done"):
                removed = MANAGER.clear_done_wishlist()
                self._send_json({"ok": True, "removed": removed, "items": MANAGER.list_wishlist()})
                return
            item_id = str(body.get("id", "")).strip()
            removed = MANAGER.remove_wishlist_item(item_id)
            self._send_json({"ok": True, "removed": 1 if removed else 0, "items": MANAGER.list_wishlist()})
            return

        if self.path == "/api/settings":
            save_config(
                yandex_token=body.get("yandex_token"),
                youtube_cookies=body.get("youtube_cookies"),
                default_format=body.get("default_format"),
            )
            self._send_json({"ok": True})
            return

        if self.path == "/api/yandex-auth-start":
            self._send_json({"ok": True, "auth": YM_AUTH.start()})
            return

        if self.path == "/api/kodi-scan":
            res = trigger_library_scans()
            self._send_json({"ok": bool(res.get("kodi") or res.get("navidrome")), **res})
            return

        self._send_json({"ok": False, "error": "Not found"}, 404)


if __name__ == "__main__":
    port = int(os.environ.get("MUSIC_GRABBER_PORT", "8090"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    server.serve_forever()
