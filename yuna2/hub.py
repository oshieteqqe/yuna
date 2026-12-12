"""Веб-хаб Юны: локальная панель управления на стандартной библиотеке.

Поднимает `ThreadingHTTPServer` на `127.0.0.1` (порт из `[hub]` в yuna.toml) и
отдаёт одну самодостаточную HTML-страницу. Страница через `fetch` дёргает
эндпоинты `/api/*`: статус, чат, память, сценарии, запуск приложений, редактор
горячих клавиш, логи.

Никаких внешних зависимостей — только `http.server`, `json` и стандартная
библиотека. Логика вынесена в чистые функции (`build_status`, `handle_post`),
чтобы её было легко тестировать без реального сервера.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import webbrowser
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import __version__
from .config import PROGRAM_DIR

log = logging.getLogger("yuna2")

LOG_FILE = PROGRAM_DIR / "logs" / "yuna2.log"

# Максимальный размер тела запроса из панели (защита от «раздувания»).
MAX_BODY = 1 << 20  # 1 МиБ


def _local_hosts(host: str) -> set[str]:
    """Имена хоста, которые считаем «своими» для панели.

    Панель по умолчанию локальная, поэтому доверяем петле. Если в конфиге
    задан конкретный адрес (например, IP в локальной сети), добавляем и его.
    """
    name = (host or "").strip().lower().strip("[]")
    loopback = {"127.0.0.1", "localhost", "::1"}
    if name in {"", "0.0.0.0", "::", "*"}:
        return loopback
    return loopback | {name}


def _request_hostname(host_header: str) -> str:
    """Имя хоста из заголовка Host (без порта), в нижнем регистре."""
    value = (host_header or "").strip().lower()
    if value.startswith("[") and "]" in value:   # [::1]:8765
        return value[1:value.index("]")]
    return value.rsplit(":", 1)[0] if ":" in value else value


def _host_ok(host_header: str, allowed: set[str]) -> bool:
    """True, если Host «свой» (защита от DNS-rebinding)."""
    return _request_hostname(host_header) in allowed


def _origin_ok(origin: str | None, allowed: set[str]) -> bool:
    """True, если Origin пустой (не браузер) или ведёт на наш же адрес."""
    if not origin or origin == "null":
        return True
    return (urlparse(origin).hostname or "").lower() in allowed

# Человекочитаемые названия встроенных навыков (для панели).
SKILL_LABELS = {
    "volume_up": "Громче",
    "volume_down": "Тише",
    "mute": "Выключить звук",
    "unmute": "Вернуть звук",
    "media_play": "Пауза / играть",
    "media_next": "Следующий трек",
    "media_prev": "Предыдущий трек",
    "media_stop": "Стоп медиа",
    "brightness_up": "Ярче",
    "brightness_down": "Темнее",
    "brightness_get": "Узнать яркость",
    "brightness_set": "Задать яркость",
    "screenshot": "Скриншот",
    "lock": "Заблокировать ПК",
    "sys_info": "Сведения о системе",
    "time": "Время",
    "date": "Дата",
    "clipboard_get": "Прочитать буфер",
    "window_minimize": "Свернуть окно",
    "window_maximize": "Развернуть окно",
    "window_close": "Закрыть окно",
    "sleep": "Спящий режим",
    "shutdown": "Выключить ПК",
    "restart": "Перезагрузить ПК",
    "cancel_shutdown": "Отменить выключение",
}

# Особые действия горячих клавиш (кроме обычных навыков).
ACTIONS = [
    ("activate", "Разбудить Юну"),
    ("stop", "Прервать речь"),
    ("quit", "Остановить Юну"),
]


# ----------------------------------------------------------------- данные API

def build_status(yuna, started_at: float, autostart_on: bool) -> dict:
    """Снимок состояния Юны для панели."""
    settings = yuna.settings
    return {
        "name": settings.assistant.name,
        "version": __version__,
        "running": True,
        "state": str(getattr(yuna, "state", "idle")),
        "pid": os.getpid(),
        "uptime": int(max(0, time.time() - started_at)),
        "stt": yuna.stt.describe(),
        "models": {
            "fast": settings.models.fast,
            "expert": settings.models.expert,
            "embed": settings.models.embed,
            "host": settings.models.host,
        },
        "autostart": bool(autostart_on),
        "memory_count": yuna.memory.count(),
        "scenarios": [s.name for s in yuna.box.scenarios],
        "hotkeys": [{"keys": h.keys, "do": h.do, "value": h.value}
                    for h in yuna.box.hotkeys],
        "audio": {
            "chime": bool(getattr(settings.audio, "chime", True)),
            "barge_in": bool(getattr(settings.audio, "barge_in", True)),
            "followup_turns": int(getattr(settings.audio, "followup_turns", 0)),
        },
        "hub": {"host": settings.hub.host, "port": settings.hub.port},
    }


def build_catalog(yuna) -> dict:
    """Список того, что умеет Юна (для панели и справки)."""
    return {
        "apps": [a.name for a in yuna.box.apps],
        "app_details": [{"name": a.name, "launch": a.launch,
                         "aliases": list(a.aliases)} for a in yuna.box.apps],
        "sites": [s.name for s in yuna.box.sites],
        "site_details": [{"name": s.name, "url": s.url,
                          "aliases": list(s.aliases)} for s in yuna.box.sites],
        "binds": [b.triggers[0] for b in yuna.box.binds if b.triggers],
        "scenarios": [{"name": s.name, "triggers": list(s.triggers)}
                      for s in yuna.box.scenarios],
        "hotkeys": [{"keys": h.keys, "do": h.do, "value": h.value}
                    for h in yuna.box.hotkeys],
        "skills": yuna.skills.names(),
        "skill_labels": {name: SKILL_LABELS.get(name, name)
                         for name in yuna.skills.names()},
        "actions": [{"id": key, "label": label} for key, label in ACTIONS],
    }


def memory_list(yuna) -> list[dict]:
    snapshot = yuna.memory.snapshot()
    items = []
    for index, item in enumerate(snapshot, 1):
        items.append({"n": index, "id": item.get("id"),
                      "text": item.get("text", ""),
                      "importance": item.get("importance")})
    return items


def logs_tail(count: int = 200, path: Path | None = None) -> list[str]:
    """Последние `count` строк лога (без падения, если файла ещё нет)."""
    target = Path(path or LOG_FILE)
    try:
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    count = max(0, int(count))
    return lines[-count:] if count else []


# ----------------------------------------------------------------- POST-логика

def handle_post(yuna, path: str, payload: dict) -> tuple[int, dict]:
    """Обработать действие из панели. Возвращает (код, ответ-JSON)."""
    if path == "/api/chat":
        text = str(payload.get("text", "")).strip()
        if not text:
            return 400, {"error": "пустая фраза"}
        return 200, {"reply": yuna.handle(text)}

    if path == "/api/activate":
        yuna.activate()
        return 200, {"ok": True, "message": "Слушаю…"}

    if path == "/api/stop":
        yuna.stop_speech()
        return 200, {"ok": True, "message": "Заткнулась."}

    if path == "/api/quit":
        from . import runtime

        requester = getattr(yuna, "request_quit", None)
        if callable(requester):
            requester()
        else:
            runtime.request_stop()
        return 200, {"ok": True, "message": "Останавливаюсь…"}

    if path == "/api/scenario":
        name = str(payload.get("name", ""))
        return 200, {"reply": yuna.run_scenario(name)}

    if path == "/api/skill":
        name = str(payload.get("name", ""))
        if not yuna.skills.has(name):
            return 404, {"error": f"нет навыка «{name}»"}
        args = {}
        if payload.get("value") is not None:
            args["value"] = int(payload["value"])
        return 200, {"reply": yuna.skills.run(name, args)}

    if path == "/api/app":
        name = str(payload.get("name", ""))
        app = yuna.tools.app_by_name(name)
        if app is None:
            return 404, {"error": f"нет приложения «{name}»"}
        return 200, {"reply": yuna.tools.launch_app(app)}

    if path == "/api/site":
        name = str(payload.get("name", ""))
        site = yuna.tools.site_by_name(name)
        if site is None:
            return 404, {"error": f"нет сайта «{name}»"}
        return 200, {"reply": yuna.tools.open_site(site)}

    if path == "/api/hotkeys":
        from .config import Hotkey, save_hotkeys
        from .hotkeys import parse_combo

        raw = payload.get("hotkeys")
        if not isinstance(raw, list):
            return 400, {"error": "нужен список hotkeys"}
        parsed: list[Hotkey] = []
        seen: set[str] = set()
        for item in raw:
            if not isinstance(item, dict):
                return 400, {"error": "каждая клавиша — объект"}
            keys = str(item.get("keys", "")).strip()
            do = str(item.get("do", "")).strip()
            if not keys and not do:
                continue
            if not keys or not do:
                return 400, {"error": "у клавиши нужны сочетание и действие"}
            try:
                parse_combo(keys)
            except ValueError as exc:
                return 400, {"error": str(exc)}
            if keys.lower() in seen:
                return 400, {"error": f"сочетание «{keys}» повторяется"}
            seen.add(keys.lower())
            value = item.get("value")
            try:
                value = int(value) if value not in (None, "") else None
            except (TypeError, ValueError):
                return 400, {"error": f"у «{keys}» значение должно быть числом"}
            parsed.append(Hotkey(keys=keys, do=do, value=value))
        try:
            save_hotkeys(parsed)
        except OSError as exc:
            return 500, {"error": f"не смогла записать config/tools.toml: {exc}"}
        yuna.apply_hotkeys(parsed)
        failed = [k for k in getattr(yuna.hotkeys, "failed", []) if k]
        return 200, {"ok": True, "count": len(parsed), "failed": failed}

    if path == "/api/memory/add":
        text = str(payload.get("text", "")).strip()
        if not text:
            return 400, {"error": "пустой факт"}
        yuna.memory.add(text, importance=0.7)
        return 200, {"ok": True, "message": "Запомнила."}

    if path == "/api/memory/delete":
        try:
            record_id = int(payload.get("id"))
        except (TypeError, ValueError):
            return 400, {"error": "нужен id"}
        ok = yuna.memory.remove_id(record_id)
        return (200, {"ok": True}) if ok else (404, {"error": "не найдено"})

    if path == "/api/memory/clear":
        return 200, {"removed": yuna.memory.clear()}

    if path == "/api/memory/prune":
        return 200, {"removed": yuna.memory.prune()}

    if path == "/api/autostart":
        from . import autostart

        if bool(payload.get("on")):
            message = autostart.enable()
        else:
            message = autostart.disable()
        return 200, {"message": message, "on": autostart.is_enabled()}

    if path == "/api/setup":
        from .setup_check import _collect

        report, problems = _collect(yuna.settings)
        return 200, {"report": report, "problems": [p.label for p in problems]}

    return 404, {"error": "неизвестный запрос"}


# -------------------------------------------------------------------- сервер

def _make_handler(yuna, started_at: float):
    from http.server import BaseHTTPRequestHandler

    allowed = _local_hosts(str(yuna.settings.hub.host))
    cache = {"autostart": None, "checked": 0.0}

    def autostart_on() -> bool:
        now = time.time()
        if cache["autostart"] is None or now - cache["checked"] > 15:
            try:
                from . import autostart

                cache["autostart"] = autostart.is_enabled()
            except Exception:  # noqa: BLE001
                cache["autostart"] = False
            cache["checked"] = now
        return bool(cache["autostart"])

    class Handler(BaseHTTPRequestHandler):
        server_version = "YunaHub/2.0"

        def log_message(self, *args):  # тишина в консоль
            pass

        # --- отправка ---
        def _send(self, code: int, content_type: str, body: bytes,
                  extra: dict | None = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            # Безопасность: не угадывать тип, не отдавать реферер, не встраивать.
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _json(self, data, code: int = 200) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self._send(code, "application/json; charset=utf-8", body)

        # --- защита ---
        def _guarded(self) -> bool:
            """Проверить Host (DNS-rebinding). False — ответ уже отправлен."""
            if not _host_ok(self.headers.get("Host", ""), allowed):
                self._json({"error": "недопустимый Host"}, 403)
                return False
            return True

        # --- GET ---
        def do_GET(self) -> None:  # noqa: N802
            if not self._guarded():
                return
            parsed = urlparse(self.path)
            path = parsed.path
            if path in ("/", "/index.html"):
                csp = ("default-src 'none'; style-src 'unsafe-inline'; "
                       "script-src 'unsafe-inline'; img-src data:; "
                       "connect-src 'self'; base-uri 'none'; form-action 'self'")
                return self._send(200, "text/html; charset=utf-8",
                                  PAGE.encode("utf-8"),
                                  extra={"Content-Security-Policy": csp})
            if path == "/api/health":
                return self._json({"ok": True, "version": __version__,
                                   "uptime": int(max(0, time.time() - started_at)),
                                   "state": str(getattr(yuna, "state", "idle"))})
            if path == "/api/status":
                return self._json(build_status(yuna, started_at, autostart_on()))
            if path == "/api/catalog":
                return self._json(build_catalog(yuna))
            if path == "/api/memory":
                return self._json({"items": memory_list(yuna)})
            if path == "/api/logs":
                query = parse_qs(parsed.query)
                try:
                    count = int(query.get("tail", ["200"])[0])
                except ValueError:
                    count = 200
                return self._json({"lines": logs_tail(count)})
            return self._json({"error": "не найдено"}, 404)

        # --- POST ---
        def do_POST(self) -> None:  # noqa: N802
            if not self._guarded():
                return
            if not _origin_ok(self.headers.get("Origin"), allowed):
                return self._json({"error": "запрос с чужого сайта отклонён"}, 403)
            path = urlparse(self.path).path
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length < 0 or length > MAX_BODY:
                    return self._json({"error": "слишком большой запрос"}, 413)
                raw = self.rfile.read(length) if length else b""
                payload = json.loads(raw.decode("utf-8")) if raw else {}
                if not isinstance(payload, dict):
                    payload = {}
            except (ValueError, UnicodeDecodeError):
                return self._json({"error": "плохой JSON"}, 400)
            try:
                code, data = handle_post(yuna, path, payload)
            except Exception as exc:  # noqa: BLE001
                log.exception("хаб: %s", path)
                code, data = 500, {"error": str(exc)}
            return self._json(data, code)

    return Handler


class Hub:
    """Локальный веб-сервер с панелью управления Юной."""

    def __init__(self, yuna) -> None:
        self.yuna = yuna
        self.host = str(yuna.settings.hub.host)
        self.port = int(yuna.settings.hub.port)
        self.started_at = time.time()
        self.httpd = None
        self.thread: threading.Thread | None = None

    def url(self) -> str:
        return f"http://{self.host}:{self.port}/"

    def start(self) -> "Hub":
        from http.server import ThreadingHTTPServer

        handler = _make_handler(self.yuna, self.started_at)
        try:
            self.httpd = ThreadingHTTPServer((self.host, self.port), handler)
        except OSError as exc:
            log.warning("хаб не поднялся на %s:%s: %s", self.host, self.port, exc)
            print(f"Хаб не запустился (порт {self.port} занят?): {exc}")
            return self
        # Если порт был 0, узнаём настоящий.
        self.port = int(self.httpd.server_address[1])
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       daemon=True, name="yuna-hub")
        self.thread.start()
        print(f"Хаб Юны: {self.url()}")
        if bool(getattr(self.yuna.settings.hub, "open_browser", False)):
            self.open_browser()
        return self

    def open_browser(self) -> None:
        try:
            webbrowser.open(self.url())
        except Exception:  # noqa: BLE001
            log.warning("не смогла открыть браузер")

    def stop(self) -> None:
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        if self.thread is not None:
            self.thread.join(timeout=2.0)
            self.thread = None


# ---------------------------------------------------------------- HTML-страница
# Вид панели приведён в порядок по методике «unslop» (heydamir/unslop и
# erkamyaman/unslop-anything, CC BY 4.0 / MIT): спокойная графитовая шкала,
# один тёплый акцент, живой статус как единственный яркий элемент, кейкапы,
# никаких эмодзи вместо иконок, фейковых метрик и карточек в карточках.
# Всё рисуется только средствами браузера: ни одной внешней зависимости.

PAGE = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Юна — панель</title>
<style>
  :root {
    color-scheme:dark;
    --bg:#131110; --panel:#1a1714; --raised:#242019; --raised-2:#2c2721;
    --line:rgba(240,233,223,.075); --line2:rgba(240,233,223,.14);
    --txt:#f1ece4; --dim:#aca49a; --mut:#7d756b;
    --acc:#e6a95f; --acc-soft:rgba(230,169,95,.15); --acc-ink:#241a0a;
    --ok:#8bc094; --danger:#e08a77;
    --sans:"Segoe UI Variable Text","Segoe UI",system-ui,-apple-system,sans-serif;
    --mono:"Cascadia Mono","Consolas",ui-monospace,monospace;
    --r:14px; --r-sm:10px;
  }
  * { box-sizing:border-box; }
  html { -webkit-text-size-adjust:100%; }
  body { margin:0; background:var(--bg); color:var(--txt);
         font:15px/1.55 var(--sans); -webkit-font-smoothing:antialiased; }
  ::selection { background:var(--acc-soft); color:var(--txt); }
  ::-webkit-scrollbar { width:10px; height:10px; }
  ::-webkit-scrollbar-thumb { background:var(--raised-2); border-radius:99px;
                              border:2px solid var(--bg); }
  ::-webkit-scrollbar-thumb:hover { background:var(--mut); }
  .app { display:grid; grid-template-columns:264px 1fr; min-height:100vh; }

  /* --- боковая панель --- */
  aside { border-right:1px solid var(--line); padding:18px 14px 16px;
          display:flex; flex-direction:column; gap:22px;
          position:sticky; top:0; height:100vh; }
  .brand { display:flex; align-items:center; gap:11px; padding:3px 8px; }
  .brand .mark { width:32px; height:32px; border-radius:10px; background:var(--raised);
                 border:1px solid var(--line2); display:grid; place-items:center;
                 color:var(--acc); flex:none; }
  .brand b { font-size:17px; font-weight:600; display:block; line-height:1.2; }
  .brand small { color:var(--mut); font-size:12px; }
  nav { display:flex; flex-direction:column; gap:3px; }
  .nav-item { display:flex; align-items:center; gap:11px; height:36px; padding:0 10px;
              border-radius:var(--r-sm); color:var(--dim); cursor:pointer;
              border:1px solid transparent; user-select:none;
              transition:background .12s, color .12s, border-color .12s; }
  .nav-item svg { color:var(--mut); flex:none; transition:color .12s; }
  .nav-item:hover { background:var(--raised); color:var(--txt); }
  .nav-item:hover svg { color:var(--dim); }
  .nav-item.active { background:var(--raised); border-color:var(--line2); color:var(--txt); }
  .nav-item.active svg { color:var(--acc); }
  .side-foot { margin-top:auto; padding:13px 10px 2px; border-top:1px solid var(--line);
               color:var(--mut); font-size:12px; display:flex; flex-direction:column; gap:5px; }
  .side-foot b { color:var(--dim); font-family:var(--mono); }

  /* --- основная часть --- */
  main { display:flex; flex-direction:column; min-width:0; }
  header { height:66px; display:flex; align-items:center; justify-content:space-between;
           gap:16px; padding:0 30px; border-bottom:1px solid var(--line);
           position:sticky; top:0; background:var(--bg); z-index:5; }
  header h1 { font-size:20px; font-weight:600; margin:0; line-height:1.2; }
  header p { margin:2px 0 0; color:var(--mut); font-size:12.5px; }
  .state { display:flex; align-items:center; gap:12px; padding:8px 17px;
           border:1px solid var(--line2); border-radius:var(--r); background:var(--panel); }
  .state .dot { width:9px; height:9px; border-radius:50%; background:var(--mut); flex:none;
                transition:background .2s; }
  .state .label { font-weight:600; display:block; line-height:1.25; }
  .state .up { color:var(--mut); font:11.5px var(--mono); }
  .state.live { border-color:var(--acc); }
  .state.live .dot { background:var(--acc); animation:pulse 1.8s ease-in-out infinite; }
  /* На «Обзоре» статус живёт в карточке-герое — в шапке он был бы повтором. */
  body[data-panel="overview"] .state { display:none; }
  @keyframes pulse { 0%,100%{opacity:1} 50%{opacity:.35} }

  .content { padding:26px 30px 48px; max-width:1200px; width:100%; }
  .panel { display:none; }
  .panel.on { display:flex; flex-direction:column; gap:16px; animation:fade .18s ease-out; }
  @keyframes fade { from{opacity:0; transform:translateY(3px)} to{opacity:1; transform:none} }
  .grid2 { display:grid; gap:16px; grid-template-columns:1fr 1fr; }
  .card { background:var(--panel); border:1px solid var(--line); border-radius:var(--r);
          padding:22px; }
  .card h2 { font-size:13px; font-weight:600; color:var(--dim); margin:0 0 16px;
             letter-spacing:.01em; }
  p.muted { color:var(--mut); font-size:13px; margin:0 0 14px; }

  /* карточка-герой: живой статус и главные кнопки */
  .hero { display:flex; flex-direction:column; gap:20px; }
  .hero-top { display:flex; align-items:center; gap:15px; }
  .hero-dot { width:12px; height:12px; border-radius:50%; background:var(--mut); flex:none;
              box-shadow:0 0 0 0 var(--acc-soft);
              transition:background .25s, box-shadow .25s; }
  .hero.live .hero-dot { background:var(--acc); box-shadow:0 0 0 6px var(--acc-soft);
                         animation:pulse 1.8s ease-in-out infinite; }
  .hero-name { font-size:22px; font-weight:600; line-height:1.15; display:block; }
  .hero-hint { color:var(--mut); font-size:13px; }
  .hero-up { margin-left:auto; color:var(--mut); font:12.5px var(--mono); white-space:nowrap; }
  .hero .btnrow button { height:40px; padding:0 18px; }

  button { font:inherit; background:var(--raised); color:var(--txt);
           border:1px solid var(--line2); border-radius:var(--r-sm); height:38px;
           padding:0 15px; cursor:pointer; display:inline-flex; align-items:center; gap:8px;
           transition:border-color .12s, background-color .12s, color .12s, transform .06s; }
  button:hover { border-color:var(--mut); background:var(--raised-2); }
  button:active { transform:translateY(1px); }
  button:disabled { opacity:.55; cursor:default; }
  button.primary { background:var(--txt); color:var(--acc-ink); border-color:var(--txt); font-weight:600; }
  button.primary:hover { background:#fff; border-color:#fff; }
  button.danger { color:var(--danger); }
  button.danger:hover { border-color:var(--danger); color:var(--danger); background:var(--raised); }
  button.armed { background:var(--danger); color:var(--bg); border-color:var(--danger); }
  button.icon-btn { width:38px; padding:0; justify-content:center; color:var(--dim);
                    font-size:17px; line-height:1; }
  button.icon-btn:hover { color:var(--danger); border-color:var(--danger); background:var(--raised); }
  input, select, textarea { font:inherit; background:var(--bg); color:var(--txt);
           border:1px solid var(--line2); border-radius:var(--r-sm); height:38px; padding:0 12px;
           transition:border-color .12s; }
  input::placeholder, textarea::placeholder { color:var(--mut); }
  input:hover, select:hover, textarea:hover { border-color:var(--mut); }
  textarea { height:auto; padding:10px 12px; resize:vertical; }
  input:focus-visible, select:focus-visible, textarea:focus-visible,
  button:focus-visible { outline:2px solid var(--acc); outline-offset:1px; border-color:var(--acc); }
  .btnrow { display:flex; flex-wrap:wrap; gap:8px; }
  .row { display:flex; gap:8px; flex-wrap:wrap; }
  .row > input { flex:1; min-width:160px; }
  .space-top { margin-top:16px; }
  .msgline { color:var(--dim); font-size:13px; min-height:18px; margin-top:12px; }
  .msgline.ok { color:var(--ok); }
  .msgline.err { color:var(--danger); }

  /* список фактов в «Сейчас» */
  .facts { margin:0; display:flex; flex-direction:column; }
  .facts .fact { display:flex; align-items:baseline; justify-content:space-between;
                 gap:14px; padding:9px 0; border-top:1px solid var(--line); }
  .facts .fact:first-child { border-top:0; padding-top:0; }
  .facts dt { color:var(--mut); font-size:13.5px; }
  .facts dd { margin:0; font-variant-numeric:tabular-nums; }
  .count { color:var(--mut); font:12px var(--mono); }

  #chat { height:340px; overflow:auto; display:flex; flex-direction:column; gap:8px;
          padding:4px; margin-bottom:14px; }
  .msg { max-width:76%; padding:9px 13px; border-radius:12px; white-space:pre-wrap; }
  .me { align-self:flex-end; background:var(--raised); border:1px solid var(--line2); }
  .yu { align-self:flex-start; background:var(--bg); border:1px solid var(--line); }
  .sys { align-self:center; color:var(--mut); font-size:12.5px; }

  #mem { list-style:none; margin:0; padding:0; display:flex; flex-direction:column; gap:2px; }
  #mem li { display:flex; align-items:center; gap:10px; padding:8px 10px; border-radius:9px; }
  #mem li:hover { background:var(--raised); }
  #mem .n { color:var(--mut); font:12px var(--mono); min-width:22px; }
  #mem .txt { flex:1; }

  .hk-row { display:grid; grid-template-columns:184px 1fr 92px 40px; gap:8px;
            align-items:center; padding:7px 0; border-top:1px solid var(--line); }
  .hk-row:first-child { border-top:0; }
  /* Колонки заданы явно: иначе скрытое поле «знач.» сдвигает крестик влево. */
  .hk-row > .keycap { grid-column:1; width:100%; height:34px; padding:0 10px;
                      font-family:var(--mono); font-size:12.5px; text-align:center;
                      cursor:pointer; border-bottom-width:2px; }
  .hk-row > select { grid-column:2; width:100%; }
  .hk-row > .val { grid-column:3; width:100%; }
  .hk-row > .icon-btn { grid-column:4; }

  pre { background:var(--bg); border:1px solid var(--line); border-radius:10px;
        padding:14px; margin:0; overflow:auto; max-height:60vh;
        font:12.5px/1.6 var(--mono); color:var(--dim); }
  .chk { display:inline-flex; align-items:center; gap:8px; color:var(--dim); font-size:13px; }
  .chk input { height:auto; width:auto; }
  a { color:var(--acc); }
  @media (max-width:820px) {
    .app { grid-template-columns:1fr; }
    aside { position:static; height:auto; flex-direction:row; align-items:center;
            gap:12px; padding:12px 14px; overflow:auto; }
    .side-foot { display:none; }
    .grid2 { grid-template-columns:1fr; }
    header { padding:0 16px; }
    .state { display:none; }
    .content { padding:16px; }
    .hk-row { grid-template-columns:1fr; }
    .hk-row > .keycap, .hk-row > select, .hk-row > .val,
    .hk-row > .icon-btn { grid-column:auto; }
  }
  @media (prefers-reduced-motion: reduce) {
    *, *::before, *::after { animation:none !important; transition:none !important; }
  }
</style>
</head>
<body>
<div class="app">
  <aside>
    <div class="brand">
      <span class="mark" id="brand-icon"></span>
      <span><b id="brand-name">Юна</b><small>голосовой помощник</small></span>
    </div>
    <nav id="nav">
      <div class="nav-item active" data-panel="overview"><span data-i="grid"></span><span>Обзор</span></div>
      <div class="nav-item" data-panel="chat"><span data-i="chat"></span><span>Чат</span></div>
      <div class="nav-item" data-panel="scenarios"><span data-i="layers"></span><span>Сценарии</span></div>
      <div class="nav-item" data-panel="launcher"><span data-i="bolt"></span><span>Быстрый запуск</span></div>
      <div class="nav-item" data-panel="memory"><span data-i="db"></span><span>Память</span></div>
      <div class="nav-item" data-panel="hotkeys"><span data-i="kbd"></span><span>Горячие клавиши</span></div>
      <div class="nav-item" data-panel="environment"><span data-i="check"></span><span>Окружение</span></div>
      <div class="nav-item" data-panel="logs"><span data-i="term"></span><span>Журнал</span></div>
    </nav>
    <div class="side-foot">
      <span>панель на <b id="side-host">127.0.0.1</b>:<b id="side-port">—</b></span>
      <span>настройки: config/tools.toml</span>
    </div>
  </aside>

  <main>
    <header>
      <div><h1 id="page-title">Обзор</h1><p id="page-sub">Состояние и управление</p></div>
      <div class="state" id="state">
        <span class="dot"></span>
        <span><b class="label" id="state-label">Жду</b><span class="up" id="state-up">—</span></span>
      </div>
    </header>

    <div class="content">
      <!-- Обзор -->
      <section class="panel on" data-panel="overview">
        <div class="card hero" id="hero">
          <div class="hero-top">
            <span class="hero-dot"></span>
            <span>
              <b class="hero-name" id="hero-name">Жду</b>
              <span class="hero-hint" id="hero-hint">Готова к команде</span>
            </span>
            <span class="hero-up" id="hero-up">—</span>
          </div>
          <div class="btnrow">
            <button class="primary" data-act="activate">Слушаю</button>
            <button data-act="stop">Прервать речь</button>
            <button class="danger" data-act="quit">Остановить Юну</button>
          </div>
          <div class="msgline" id="action-msg"></div>
        </div>
        <div class="grid2">
          <div class="card">
            <h2>Сейчас</h2>
            <dl class="facts">
              <div class="fact"><dt>Состояние</dt><dd id="st-state">—</dd></div>
              <div class="fact"><dt>В работе</dt><dd id="st-uptime">—</dd></div>
              <div class="fact"><dt>PID</dt><dd id="st-pid">—</dd></div>
              <div class="fact"><dt>Модель</dt><dd id="st-model">—</dd></div>
              <div class="fact"><dt>Фактов в памяти</dt><dd id="st-mem">—</dd></div>
            </dl>
            <p class="muted space-top" id="st-stt">—</p>
          </div>
          <div class="card">
            <h2>Автозапуск</h2>
            <p class="muted">Запускать Юну при входе в систему — тихо, без чёрного окна.</p>
            <div class="btnrow"><button id="autostart-btn" data-act="autostart">Включить автозапуск</button></div>
            <div class="msgline" id="autostart-msg"></div>
          </div>
        </div>
      </section>

      <!-- Чат -->
      <section class="panel" data-panel="chat">
        <div class="card">
          <div id="chat"></div>
          <form class="row" id="chat-form">
            <input id="chat-in" placeholder="Написать Юне" autocomplete="off">
            <button class="primary" type="submit">Отправить</button>
          </form>
        </div>
      </section>

      <!-- Сценарии -->
      <section class="panel" data-panel="scenarios">
        <div class="card">
          <p class="muted">Одна кнопка — целый набор действий.</p>
          <div class="btnrow" id="scenarios"></div>
          <div class="msgline" id="scen-msg"></div>
        </div>
      </section>

      <!-- Быстрый запуск -->
      <section class="panel" data-panel="launcher">
        <div class="grid2">
          <div class="card"><h2>Приложения</h2><div class="btnrow" id="apps"></div></div>
          <div class="card"><h2>Сайты</h2><div class="btnrow" id="sites"></div></div>
        </div>
        <div class="card"><h2>Навыки</h2><div class="btnrow" id="skills"></div></div>
        <div class="msgline" id="launch-msg"></div>
      </section>

      <!-- Память -->
      <section class="panel" data-panel="memory">
        <div class="card">
          <h2>Память <span class="count" id="mem-count"></span></h2>
          <ul id="mem"></ul>
          <form class="row space-top" id="mem-form">
            <input id="mem-in" placeholder="Новый факт" autocomplete="off">
            <button type="submit">Добавить</button>
          </form>
          <div class="btnrow space-top">
            <button data-act="mem-prune">Почистить по лимиту</button>
            <button class="danger" data-act="mem-clear">Очистить всё</button>
          </div>
          <div class="msgline" id="mem-msg"></div>
        </div>
      </section>

      <!-- Горячие клавиши -->
      <section class="panel" data-panel="hotkeys">
        <div class="card">
          <p class="muted">Работают в любой программе. Кликни по полю и нажми сочетание,
             затем «Сохранить» — оно уйдёт в config/tools.toml.</p>
          <div id="hk-list"></div>
          <div class="btnrow space-top">
            <button data-act="hk-add">Добавить клавишу</button>
            <button class="primary" data-act="hk-save">Сохранить</button>
          </div>
          <div class="msgline" id="hk-msg"></div>
        </div>
      </section>

      <!-- Окружение -->
      <section class="panel" data-panel="environment">
        <div class="card">
          <p class="muted">Пакеты, модели и Ollama — то же, что и <code>--setup</code>.</p>
          <div class="btnrow"><button data-act="setup">Проверить</button></div>
          <pre class="space-top" id="setup">—</pre>
        </div>
      </section>

      <!-- Журнал -->
      <section class="panel" data-panel="logs">
        <div class="card">
          <div class="btnrow">
            <button data-act="logs-refresh">Обновить</button>
            <label class="chk"><input type="checkbox" id="logs-auto" checked> Автообновление</label>
          </div>
          <pre class="space-top" id="logs">—</pre>
        </div>
      </section>
    </div>
  </main>
</div>

<script>
const $ = (id) => document.getElementById(id);
const PANELS = {
  overview:   ['Обзор', 'Состояние и управление'],
  chat:       ['Чат', 'Текстовые реплики'],
  scenarios:  ['Сценарии', 'Наборы действий одной кнопкой'],
  launcher:   ['Быстрый запуск', 'Приложения, сайты, навыки'],
  memory:     ['Память', 'Факты, которые Юна помнит'],
  hotkeys:    ['Горячие клавиши', 'Глобальные сочетания'],
  environment:['Окружение', 'Пакеты, модели, Ollama'],
  logs:       ['Журнал', 'Последние записи logs/yuna2.log'],
};
const STATE_NAMES = { idle:'Жду', listening:'Слушаю', thinking:'Думаю', speaking:'Говорю' };
const STATE_HINTS = { idle:'Готова к команде', listening:'Слушаю микрофон',
                      thinking:'Обдумываю ответ', speaking:'Отвечаю вслух' };
const ICONS = {
  mic:'<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10a7 7 0 0 0 14 0"/><path d="M12 17v4"/>',
  grid:'<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  chat:'<path d="M21 11.5A7.5 7.5 0 0 1 13.5 19H8l-4 3v-5.5A7.5 7.5 0 0 1 11.5 4h2A7.5 7.5 0 0 1 21 11.5Z"/>',
  layers:'<path d="M12 3 3 8l9 5 9-5-9-5Z"/><path d="M3 13l9 5 9-5"/>',
  bolt:'<path d="M13 2 4 14h6l-1 8 9-12h-6l1-8Z"/>',
  db:'<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5"/><path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
  kbd:'<rect x="2" y="6" width="20" height="12" rx="2"/><path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M8 14h8"/>',
  check:'<circle cx="12" cy="12" r="9"/><path d="m8.5 12.5 2.5 2.5 4.5-5"/>',
  term:'<path d="m5 7 4 5-4 5"/><path d="M12 17h7"/>',
};
const icon = (n, s = 18) =>
  `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" ` +
  `stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${ICONS[n] || ''}</svg>`;

document.querySelectorAll('[data-i]').forEach(el => { el.innerHTML = icon(el.dataset.i); });
$('brand-icon').innerHTML = icon('mic', 18);
const fav = document.createElement('link');
fav.rel = 'icon';
fav.href = 'data:image/svg+xml,' + encodeURIComponent(
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" ' +
  'stroke="%23e0a45c" stroke-width="1.8" stroke-linecap="round"><rect x="9" y="2" ' +
  'width="6" height="12" rx="3"/><path d="M5 10a7 7 0 0 0 14 0"/></svg>');
document.head.appendChild(fav);

const fmt = (v) => {
  v = Math.max(0, v | 0); const h = v / 3600 | 0, m = (v % 3600) / 60 | 0, s = v % 60;
  return h ? `${h} ч ${m} мин` : (m ? `${m} мин ${s} с` : `${s} с`);
};

async function get(path) { const r = await fetch(path, { cache: 'no-store' }); return r.json(); }
async function post(path, body) {
  const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                body: JSON.stringify(body || {}) });
  try { return await r.json(); } catch (e) { return { error: 'нет ответа' }; }
}

function addMsg(who, text) {
  const hint = document.getElementById('chat-hint');
  if (hint) hint.remove();
  const d = document.createElement('div'); d.className = 'msg ' + who; d.textContent = text;
  $('chat').appendChild(d); $('chat').scrollTop = $('chat').scrollHeight;
}
function say(id, data, after) {
  const el = $(id);
  const d = typeof data === 'string' ? { message: data } : (data || {});
  el.classList.toggle('err', !!d.error);
  el.classList.toggle('ok', !d.error && !!(d.message || d.reply));
  el.textContent = d.error ? ('Ошибка: ' + d.error)
                           : (d.message || d.reply || 'Готово.');
  if (d.reply) addMsg('yu', d.reply);
  if (after) after();
}

let catalogCache = null;
async function loadCatalog() { catalogCache = await get('/api/catalog'); return catalogCache; }
function mkBtn(label, iconName) {
  const b = document.createElement('button');
  if (iconName) b.innerHTML = icon(iconName) ;
  b.appendChild(document.createTextNode(label));
  return b;
}
function fill(box, items, msgId) {
  box.innerHTML = '';
  items.forEach(([label, fn]) => {
    const b = mkBtn(label);
    b.onclick = async () => say(msgId, await fn());
    box.appendChild(b);
  });
}

async function loadStatus() {
  let s; try { s = await get('/api/status'); } catch (e) { return; }
  const nm = STATE_NAMES[s.state] || s.state;
  $('st-state').textContent = nm;
  $('st-uptime').textContent = fmt(s.uptime);
  $('st-pid').textContent = s.pid;
  $('st-model').textContent = s.models.fast;
  $('st-mem').textContent = s.memory_count;
  $('st-stt').textContent = s.stt;
  $('state').classList.toggle('live', s.state !== 'idle');
  $('state-label').textContent = nm;
  $('state-up').textContent = 'в работе ' + fmt(s.uptime);
  $('hero-name').textContent = nm;
  $('hero-hint').textContent = STATE_HINTS[s.state] || '';
  $('hero-up').textContent = 'работает ' + fmt(s.uptime);
  $('hero').classList.toggle('live', s.state !== 'idle');
  $('side-host').textContent = s.hub.host;
  $('side-port').textContent = s.hub.port;
  $('mem-count').textContent = s.memory_count ? `(${s.memory_count})` : '';
  $('autostart-btn').textContent = s.autostart ? 'Выключить автозапуск' : 'Включить автозапуск';
}

async function loadMemory() {
  const data = await get('/api/memory'); const list = $('mem'); list.innerHTML = '';
  if (!data.items.length) {
    const li = document.createElement('li');
    li.innerHTML = '<span class="txt" style="color:var(--mut)">Пока ничего не помню</span>';
    list.appendChild(li); return;
  }
  data.items.forEach(it => {
    const li = document.createElement('li');
    const n = document.createElement('span'); n.className = 'n'; n.textContent = it.n;
    const t = document.createElement('span'); t.className = 'txt'; t.textContent = it.text;
    const b = document.createElement('button'); b.className = 'icon-btn'; b.textContent = '×';
    b.title = 'Удалить';
    b.onclick = () => post('/api/memory/delete', { id: it.id }).then(() => { loadMemory(); loadStatus(); });
    li.append(n, t, b); list.appendChild(li);
  });
}

async function loadLogs() {
  const data = await get('/api/logs?tail=250');
  const el = $('logs'); const stick = el.scrollTop + el.clientHeight >= el.scrollHeight - 24;
  el.textContent = data.lines.join('\n') || '—';
  if (stick) el.scrollTop = el.scrollHeight;
}
async function checkSetup() {
  $('setup').textContent = 'проверяю…';
  const data = await post('/api/setup', {});
  $('setup').textContent = (data.report || []).join('\n') +
    ((data.problems && data.problems.length) ? '\n\nПроблемы:\n- ' + data.problems.join('\n- ')
                                             : '\n\nВсё на месте.');
}

/* --- быстрый запуск и сценарии --- */
async function buildLauncher() {
  const c = catalogCache || await loadCatalog();
  fill($('apps'), c.app_details.map(a => [a.name, () => post('/api/app', { name: a.name })]), 'launch-msg');
  fill($('sites'), c.site_details.map(s => [s.name, () => post('/api/site', { name: s.name })]), 'launch-msg');
  fill($('skills'), c.skills.map(s => [c.skill_labels[s] || s, () => post('/api/skill', { name: s })]), 'launch-msg');
}
async function buildScenarios() {
  const c = catalogCache || await loadCatalog();
  fill($('scenarios'), c.scenarios.map(s => [s.name, () => post('/api/scenario', { name: s.name })]), 'scen-msg');
}

/* --- редактор горячих клавиш --- */
let hotkeyDraft = [];
async function loadHotkeys() {
  const c = catalogCache || await loadCatalog();
  hotkeyDraft = (c.hotkeys || []).map(h => ({ keys: h.keys, do: h.do, value: h.value }));
  renderHotkeys(c);
}
function optgroup(label, items) {
  const g = document.createElement('optgroup'); g.label = label;
  items.forEach(([v, t]) => { const o = document.createElement('option'); o.value = v; o.textContent = t; g.appendChild(o); });
  return g;
}
function renderHotkeys(c) {
  const box = $('hk-list'); box.innerHTML = '';
  if (!hotkeyDraft.length) {
    box.innerHTML = '<p class="muted">Пока ничего не задано.</p>'; return;
  }
  hotkeyDraft.forEach((h, i) => box.appendChild(hotkeyRow(h, i, c)));
}
function hotkeyRow(h, i, c) {
  const row = document.createElement('div'); row.className = 'hk-row';

  const key = document.createElement('input');
  key.className = 'keycap'; key.readOnly = true; key.value = h.keys || '';
  key.placeholder = 'нажми сочетание'; key.title = 'Кликни и нажми сочетание';
  key.addEventListener('keydown', ev => captureCombo(ev, key, v => { h.keys = v; }));

  const sel = document.createElement('select');
  sel.appendChild(optgroup('Особые действия', c.actions.map(a => [a.id, a.label])));
  sel.appendChild(optgroup('Навыки', c.skills.map(s => [s, c.skill_labels[s] || s])));
  sel.value = h.do;
  sel.addEventListener('change', () => { h.do = sel.value; val.style.display = c.skills.includes(h.do) ? '' : 'none'; });

  const val = document.createElement('input');
  val.className = 'val';
  val.type = 'number'; val.placeholder = 'знач.'; val.value = h.value ?? '';
  val.style.display = c.skills.includes(h.do) ? '' : 'none';
  val.addEventListener('input', () => { h.value = val.value === '' ? null : Number(val.value); });

  const del = document.createElement('button');
  del.className = 'icon-btn'; del.textContent = '×'; del.title = 'Удалить';
  del.addEventListener('click', () => { hotkeyDraft.splice(i, 1); renderHotkeys(c); });

  row.append(key, sel, val, del);
  return row;
}
function captureCombo(ev, input, set) {
  ev.preventDefault();
  if (['Control', 'Alt', 'Shift', 'Meta'].includes(ev.key)) return;
  if (ev.key === 'Escape') { input.blur(); return; }
  const mods = [];
  if (ev.ctrlKey) mods.push('ctrl');
  if (ev.altKey) mods.push('alt');
  if (ev.shiftKey) mods.push('shift');
  if (ev.metaKey) mods.push('win');
  const named = { ArrowUp:'up', ArrowDown:'down', ArrowLeft:'left', ArrowRight:'right',
                  ' ':'space', Enter:'enter', Backspace:'backspace', Delete:'delete',
                  Tab:'tab', Home:'home', End:'end', PageUp:'pageup', PageDown:'pagedown' };
  let k = ev.key;
  if (named[k]) {
    k = named[k];
  } else {
    // Раскладка не должна влиять на сочетание: берём физическую клавишу
    // (KeyY → y), иначе на русской раскладке «Y» попадёт как «н» и не сохранится.
    const code = ev.code || '';
    let m;
    if ((m = /^Key([A-Z])$/.exec(code))) k = m[1].toLowerCase();
    else if ((m = /^(?:Digit|Numpad)(\d)$/.exec(code))) k = m[1];
    else if (/^F([1-9]|1[0-9]|2[0-4])$/.test(code)) k = code.toLowerCase();
    else k = k.toLowerCase();
  }
  const combo = [...mods, k].join('+');
  input.value = combo; set(combo);
}
async function saveHotkeys() {
  const data = await post('/api/hotkeys', { hotkeys: hotkeyDraft });
  if (data.error) { $('hk-msg').textContent = 'Ошибка: ' + data.error; return; }
  let msg = `Сохранено: ${data.count}.`;
  if (data.failed && data.failed.length) msg += ` Не зарегистрировались: ${data.failed.join(', ')}.`;
  $('hk-msg').textContent = msg;
  catalogCache = null; await loadCatalog(); loadHotkeys();
}

/* --- панели --- */
async function showPanel(id) {
  document.querySelectorAll('.panel').forEach(p => p.classList.toggle('on', p.dataset.panel === id));
  document.querySelectorAll('.nav-item').forEach(n => n.classList.toggle('active', n.dataset.panel === id));
  document.body.dataset.panel = id;
  const [t, s] = PANELS[id] || ['', ''];
  $('page-title').textContent = t; $('page-sub').textContent = s;
  if (id === 'memory') loadMemory();
  if (id === 'hotkeys') loadHotkeys();
  if (id === 'launcher') buildLauncher();
  if (id === 'scenarios') buildScenarios();
  if (id === 'logs') loadLogs();
}
document.querySelectorAll('.nav-item').forEach(el =>
  el.addEventListener('click', () => showPanel(el.dataset.panel)));

/* --- действия --- */
function setLabel(btn, text) {
  const svg = btn.querySelector('svg');
  btn.textContent = '';
  if (svg) btn.appendChild(svg);
  btn.appendChild(document.createTextNode(text));
}
let armTimers = new WeakMap();
function armConfirm(btn, label) {
  // true — второе нажатие (подтверждено); false — только что взвели.
  if (btn.dataset.armed === '1') {
    clearTimeout(armTimers.get(btn));
    btn.dataset.armed = ''; btn.classList.remove('armed');
    return true;
  }
  if (!btn.dataset.restore) btn.dataset.restore = btn.textContent.trim();
  btn.dataset.armed = '1'; btn.classList.add('armed'); setLabel(btn, label);
  armTimers.set(btn, setTimeout(() => {
    btn.dataset.armed = ''; btn.classList.remove('armed');
    setLabel(btn, btn.dataset.restore);
  }, 4000));
  return false;
}
document.addEventListener('click', async (e) => {
  const b = e.target.closest('[data-act]'); if (!b) return;
  const a = b.dataset.act;
  if (a === 'activate') return say('action-msg', await post('/api/activate', {}));
  if (a === 'stop') return say('action-msg', await post('/api/stop', {}));
  if (a === 'quit') {
    // Двухшаговое подтверждение вместо системного confirm(): он не везде
    // доступен (например, во встроенном браузере редактора).
    if (!armConfirm(b, 'Точно остановить?')) return;
    b.disabled = true; setLabel(b, 'Останавливаюсь…');
    say('action-msg', await post('/api/quit', {}));
    return;
  }
  if (a === 'autostart') {
    const s = await get('/api/status');
    return say('autostart-msg', await post('/api/autostart', { on: !s.autostart }), loadStatus);
  }
  if (a === 'mem-prune') return say('mem-msg', await post('/api/memory/prune', {}), () => { loadMemory(); loadStatus(); });
  if (a === 'mem-clear') {
    if (!armConfirm(b, 'Стереть всё?')) return;
    return say('mem-msg', await post('/api/memory/clear', {}), () => { loadMemory(); loadStatus(); });
  }
  if (a === 'hk-add') { hotkeyDraft.push({ keys: '', do: 'activate', value: null }); renderHotkeys(catalogCache); return; }
  if (a === 'hk-save') return saveHotkeys();
  if (a === 'setup') return checkSetup();
  if (a === 'logs-refresh') return loadLogs();
});

$('chat-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const text = $('chat-in').value.trim(); if (!text) return;
  addMsg('me', text); $('chat-in').value = '';
  const data = await post('/api/chat', { text });
  if (data.reply) addMsg('yu', data.reply);
  else if (data.error) addMsg('sys', 'Ошибка: ' + data.error);
  loadStatus();
});
$('mem-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const text = $('mem-in').value.trim(); if (!text) return;
  const data = await post('/api/memory/add', { text });
  if (!data.error) { $('mem-in').value = ''; loadMemory(); loadStatus(); }
  else $('mem-msg').textContent = 'Ошибка: ' + data.error;
});

document.body.dataset.panel = 'overview';
{
  const hint = document.createElement('div');
  hint.id = 'chat-hint'; hint.className = 'sys';
  hint.textContent = 'Напишите Юне — ответ появится здесь.';
  $('chat').appendChild(hint);
}
loadCatalog().then(() => { showPanel('overview'); });
loadStatus(); loadLogs();
setInterval(loadStatus, 3000);
setInterval(() => {
  const panel = document.querySelector('.panel.on');
  if ($('logs-auto').checked && panel && panel.dataset.panel === 'logs') loadLogs();
}, 3000);
</script>
</body>
</html>
"""
