"""Тесты веб-хаба: данные API, POST-логика и живой сервер на stdlib."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

import pytest

from yuna2 import hub
from yuna2.config import (AppSpec, BindSpec, Hotkey, Scenario, Settings,
                          SiteSpec, ToolBox)


class FakeStt:
    def describe(self) -> str:
        return "fake-stt"


class FakeSkills:
    def __init__(self) -> None:
        self.ran: list[tuple] = []

    def names(self) -> list[str]:
        return ["mute", "screenshot"]

    def has(self, name: str) -> bool:
        return name in {"mute", "screenshot"}

    def run(self, name: str, args: dict | None = None) -> str:
        self.ran.append((name, args))
        return f"skill:{name}"


class FakeMemory:
    def __init__(self) -> None:
        self.items: list[dict] = []

    def add(self, text: str, importance: float = 0.6) -> None:
        self.items.append({"id": len(self.items) + 1, "text": text,
                           "importance": importance})

    def snapshot(self) -> list[dict]:
        return list(self.items)

    def remove_id(self, record_id: int) -> bool:
        before = len(self.items)
        self.items = [i for i in self.items if i["id"] != int(record_id)]
        return len(self.items) != before

    def clear(self) -> int:
        count = len(self.items)
        self.items = []
        return count

    def prune(self, max_items: int | None = None) -> int:
        return 0

    def count(self) -> int:
        return len(self.items)


class FakeTools:
    def app_by_name(self, name: str):
        return {"name": "code"} if name == "code" else None

    def launch_app(self, app) -> str:
        return f"launch:{app['name']}"

    def site_by_name(self, name: str):
        return {"name": "youtube"} if name == "youtube" else None

    def open_site(self, site) -> str:
        return f"open:{site['name']}"


class FakeHotkeys:
    def __init__(self) -> None:
        self.failed: list[str] = []
        self.active = False


class FakeYuna:
    def __init__(self) -> None:
        self.settings = Settings()
        self.settings.hub.host = "127.0.0.1"
        self.settings.hub.port = 0
        self.memory = FakeMemory()
        self.box = ToolBox(
            apps=[AppSpec(name="code")],
            sites=[SiteSpec(name="youtube")],
            binds=[BindSpec(triggers=["скриншот"])],
            scenarios=[Scenario(name="Работа", triggers=["работай"])],
            hotkeys=[Hotkey(keys="ctrl+alt+y", do="activate")],
        )
        self.skills = FakeSkills()
        self.stt = FakeStt()
        self.tools = FakeTools()
        self.hotkeys = FakeHotkeys()
        self.calls: list[tuple] = []

    def handle(self, text: str) -> str:
        self.calls.append(("chat", text))
        return f"echo:{text}"

    def activate(self) -> None:
        self.calls.append(("activate",))

    def stop_speech(self) -> None:
        self.calls.append(("stop",))

    def request_quit(self) -> None:
        self.calls.append(("quit",))

    def run_scenario(self, name: str) -> str:
        self.calls.append(("scenario", name))
        return f"scenario:{name}"

    def apply_hotkeys(self, hotkeys) -> None:
        self.box.hotkeys = list(hotkeys)
        self.calls.append(("hotkeys", len(hotkeys)))


@pytest.fixture()
def fake_yuna():
    return FakeYuna()


# --------------------------------------------------------------- чистые данные

def test_build_status(fake_yuna):
    status = hub.build_status(fake_yuna, 0.0, autostart_on=True)
    assert status["name"] == "Юна"
    assert status["running"] is True
    assert status["state"] == "idle"
    assert status["autostart"] is True
    assert status["memory_count"] == 0
    assert status["scenarios"] == ["Работа"]
    assert status["hotkeys"] == [{"keys": "ctrl+alt+y", "do": "activate",
                                  "value": None}]
    assert status["models"]["fast"]
    assert "stt" in status and "audio" in status


def test_build_catalog(fake_yuna):
    catalog = hub.build_catalog(fake_yuna)
    assert catalog["apps"] == ["code"]
    assert catalog["sites"] == ["youtube"]
    assert catalog["binds"] == ["скриншот"]
    assert catalog["scenarios"][0]["name"] == "Работа"
    assert catalog["skills"] == ["mute", "screenshot"]


def test_memory_list(fake_yuna):
    fake_yuna.memory.add("люблю кофе")
    items = hub.memory_list(fake_yuna)
    assert items[0]["text"] == "люблю кофе"
    assert items[0]["n"] == 1


def test_logs_tail(tmp_path):
    log = tmp_path / "log.txt"
    log.write_text("\n".join(f"строка {i}" for i in range(10)), encoding="utf-8")
    assert hub.logs_tail(3, path=log) == ["строка 7", "строка 8", "строка 9"]


def test_logs_tail_zero_or_negative_is_empty(tmp_path):
    # tail=0 и отрицательный хвост не должны возвращать весь файл.
    log = tmp_path / "log.txt"
    log.write_text("\n".join(f"строка {i}" for i in range(10)), encoding="utf-8")
    assert hub.logs_tail(0, path=log) == []
    assert hub.logs_tail(-5, path=log) == []


def test_logs_tail_missing_file(tmp_path):
    assert hub.logs_tail(5, path=tmp_path / "нет.txt") == []


# ----------------------------------------------------------------- POST-логика

def test_post_chat(fake_yuna):
    code, data = hub.handle_post(fake_yuna, "/api/chat", {"text": "привет"})
    assert code == 200 and data["reply"] == "echo:привет"


def test_post_chat_empty(fake_yuna):
    code, _ = hub.handle_post(fake_yuna, "/api/chat", {"text": "  "})
    assert code == 400


def test_post_activate_and_stop(fake_yuna):
    hub.handle_post(fake_yuna, "/api/activate", {})
    hub.handle_post(fake_yuna, "/api/stop", {})
    assert ("activate",) in fake_yuna.calls
    assert ("stop",) in fake_yuna.calls


def test_post_quit(fake_yuna):
    code, data = hub.handle_post(fake_yuna, "/api/quit", {})
    assert code == 200 and ("quit",) in fake_yuna.calls
    assert data["message"]


def test_post_quit_falls_back_to_runtime(monkeypatch):
    from yuna2 import runtime

    called = []
    monkeypatch.setattr(runtime, "request_stop", lambda: called.append(1))

    class Bare:  # без request_quit — старый контракт
        pass

    code, _ = hub.handle_post(Bare(), "/api/quit", {})
    assert code == 200 and called == [1]


def test_post_scenario(fake_yuna):
    code, data = hub.handle_post(fake_yuna, "/api/scenario", {"name": "Работа"})
    assert data["reply"] == "scenario:Работа"


def test_post_skill(fake_yuna):
    code, data = hub.handle_post(fake_yuna, "/api/skill", {"name": "mute"})
    assert code == 200 and data["reply"] == "skill:mute"
    assert fake_yuna.skills.ran == [("mute", {})]


def test_post_skill_with_value(fake_yuna):
    hub.handle_post(fake_yuna, "/api/skill", {"name": "mute", "value": 5})
    assert fake_yuna.skills.ran == [("mute", {"value": 5})]


def test_post_skill_unknown(fake_yuna):
    code, _ = hub.handle_post(fake_yuna, "/api/skill", {"name": "нет"})
    assert code == 404


def test_post_app_and_site(fake_yuna):
    code, data = hub.handle_post(fake_yuna, "/api/app", {"name": "code"})
    assert code == 200 and data["reply"] == "launch:code"
    code, data = hub.handle_post(fake_yuna, "/api/site", {"name": "youtube"})
    assert code == 200 and data["reply"] == "open:youtube"
    assert hub.handle_post(fake_yuna, "/api/app", {"name": "нет"})[0] == 404
    assert hub.handle_post(fake_yuna, "/api/site", {"name": "нет"})[0] == 404


def test_post_hotkeys_saves(fake_yuna, monkeypatch):
    from yuna2 import config

    saved: list = []
    monkeypatch.setattr(config, "save_hotkeys",
                        lambda hotkeys, path=None: saved.append(list(hotkeys)))
    code, data = hub.handle_post(fake_yuna, "/api/hotkeys", {"hotkeys": [
        {"keys": "ctrl+alt+t", "do": "activate"},
        {"keys": "ctrl+alt+m", "do": "volume_up", "value": 10},
    ]})
    assert code == 200 and data["count"] == 2
    assert [h.keys for h in fake_yuna.box.hotkeys] == ["ctrl+alt+t", "ctrl+alt+m"]
    assert fake_yuna.box.hotkeys[1].value == 10
    assert len(saved) == 1 and ("hotkeys", 2) in fake_yuna.calls


def test_post_hotkeys_drops_empty_rows(fake_yuna, monkeypatch):
    from yuna2 import config

    monkeypatch.setattr(config, "save_hotkeys", lambda hotkeys, path=None: None)
    code, data = hub.handle_post(fake_yuna, "/api/hotkeys", {"hotkeys": [
        {"keys": "", "do": ""},
        {"keys": "ctrl+alt+t", "do": "activate"},
    ]})
    assert code == 200 and data["count"] == 1


def test_post_hotkeys_rejects_invalid_combo(fake_yuna, monkeypatch):
    from yuna2 import config

    monkeypatch.setattr(config, "save_hotkeys", lambda hotkeys, path=None: None)
    code, data = hub.handle_post(fake_yuna, "/api/hotkeys",
                                 {"hotkeys": [{"keys": "y", "do": "activate"}]})
    assert code == 400 and "модификатор" in data["error"]


def test_post_hotkeys_rejects_duplicate(fake_yuna, monkeypatch):
    from yuna2 import config

    monkeypatch.setattr(config, "save_hotkeys", lambda hotkeys, path=None: None)
    code, _ = hub.handle_post(fake_yuna, "/api/hotkeys", {"hotkeys": [
        {"keys": "ctrl+alt+t", "do": "activate"},
        {"keys": "Ctrl+Alt+T", "do": "stop"},
    ]})
    assert code == 400


def test_post_hotkeys_requires_list(fake_yuna):
    code, _ = hub.handle_post(fake_yuna, "/api/hotkeys", {})
    assert code == 400


def test_post_hotkeys_rejects_non_object_item(fake_yuna):
    code, _ = hub.handle_post(fake_yuna, "/api/hotkeys", {"hotkeys": ["нет"]})
    assert code == 400


def test_post_hotkeys_needs_keys_and_action(fake_yuna):
    code, _ = hub.handle_post(fake_yuna, "/api/hotkeys",
                              {"hotkeys": [{"keys": "ctrl+alt+t"}]})
    assert code == 400


def test_post_hotkeys_rejects_bad_value(fake_yuna, monkeypatch):
    from yuna2 import config

    monkeypatch.setattr(config, "save_hotkeys", lambda hotkeys, path=None: None)
    code, _ = hub.handle_post(fake_yuna, "/api/hotkeys", {"hotkeys": [
        {"keys": "ctrl+alt+t", "do": "volume_up", "value": "громко"}]})
    assert code == 400


def test_post_hotkeys_reports_save_error(fake_yuna, monkeypatch):
    from yuna2 import config

    def boom(hotkeys, path=None):
        raise OSError("диск занят")

    monkeypatch.setattr(config, "save_hotkeys", boom)
    code, data = hub.handle_post(fake_yuna, "/api/hotkeys",
                                 {"hotkeys": [{"keys": "ctrl+alt+t",
                                               "do": "activate"}]})
    assert code == 500 and "диск занят" in data["error"]


def test_post_memory_lifecycle(fake_yuna):
    hub.handle_post(fake_yuna, "/api/memory/add", {"text": "факт"})
    assert fake_yuna.memory.count() == 1
    record_id = fake_yuna.memory.snapshot()[0]["id"]
    code, _ = hub.handle_post(fake_yuna, "/api/memory/delete", {"id": record_id})
    assert code == 200 and fake_yuna.memory.count() == 0


def test_post_memory_add_empty(fake_yuna):
    code, _ = hub.handle_post(fake_yuna, "/api/memory/add", {"text": ""})
    assert code == 400


def test_post_memory_delete_bad_id(fake_yuna):
    code, _ = hub.handle_post(fake_yuna, "/api/memory/delete", {"id": "нет"})
    assert code == 400


def test_post_memory_delete_missing(fake_yuna):
    code, _ = hub.handle_post(fake_yuna, "/api/memory/delete", {"id": 999})
    assert code == 404


def test_post_memory_clear_and_prune(fake_yuna):
    fake_yuna.memory.add("a")
    code, data = hub.handle_post(fake_yuna, "/api/memory/clear", {})
    assert code == 200 and data["removed"] == 1
    code, data = hub.handle_post(fake_yuna, "/api/memory/prune", {})
    assert code == 200 and "removed" in data


def test_post_autostart(fake_yuna, monkeypatch):
    from yuna2 import autostart

    monkeypatch.setattr(autostart, "enable", lambda: "включено")
    monkeypatch.setattr(autostart, "disable", lambda: "выключено")
    monkeypatch.setattr(autostart, "is_enabled", lambda: False)
    _, data = hub.handle_post(fake_yuna, "/api/autostart", {"on": True})
    assert data["message"] == "включено"
    _, data = hub.handle_post(fake_yuna, "/api/autostart", {"on": False})
    assert data["message"] == "выключено"


def test_post_setup(fake_yuna, monkeypatch):
    from yuna2 import setup_check

    monkeypatch.setattr(setup_check, "_collect",
                        lambda settings: (["отчёт"], []))
    code, data = hub.handle_post(fake_yuna, "/api/setup", {})
    assert code == 200 and data["report"] == ["отчёт"]


def test_post_unknown(fake_yuna):
    code, _ = hub.handle_post(fake_yuna, "/api/нет", {})
    assert code == 404


# -------------------------------------------------------------------- сервер

def test_live_server(fake_yuna, monkeypatch):
    from yuna2 import autostart

    monkeypatch.setattr(autostart, "is_enabled", lambda: False)
    server = hub.Hub(fake_yuna).start()
    try:
        assert server.port > 0
        base = f"http://127.0.0.1:{server.port}"

        html = urllib.request.urlopen(base + "/", timeout=5).read().decode("utf-8")
        assert "Юна" in html and "/api/status" in html

        status = json.loads(urllib.request.urlopen(base + "/api/status",
                                                   timeout=5).read())
        assert status["running"] is True

        request = urllib.request.Request(
            base + "/api/chat",
            data=json.dumps({"text": "привет"}).encode("utf-8"),
            headers={"Content-Type": "application/json"})
        reply = json.loads(urllib.request.urlopen(request, timeout=5).read())
        assert reply["reply"] == "echo:привет"

        with pytest.raises(urllib.error.HTTPError) as info:
            urllib.request.urlopen(base + "/api/nope", timeout=5)
        assert info.value.code == 404
    finally:
        server.stop()


def test_live_server_catalog_logs_and_bad_json(fake_yuna, monkeypatch):
    from yuna2 import autostart

    monkeypatch.setattr(autostart, "is_enabled", lambda: False)
    server = hub.Hub(fake_yuna).start()
    try:
        base = f"http://127.0.0.1:{server.port}"

        catalog = json.loads(urllib.request.urlopen(
            base + "/api/catalog", timeout=5).read())
        assert catalog["apps"] == ["code"]

        # Хвост журнала и защита от мусора в параметре tail.
        for query in ("tail=5", "tail=abc"):
            data = json.loads(urllib.request.urlopen(
                base + "/api/logs?" + query, timeout=5).read())
            assert "lines" in data

        bad = urllib.request.Request(base + "/api/chat",
                                     data="не json".encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as info:
            urllib.request.urlopen(bad, timeout=5)
        assert info.value.code == 400
    finally:
        server.stop()


def test_hub_start_handles_bind_error(fake_yuna, monkeypatch, capsys):
    import http.server

    def boom(*args, **kwargs):
        raise OSError("занят")

    monkeypatch.setattr(http.server, "ThreadingHTTPServer", boom)
    server = hub.Hub(fake_yuna).start()
    assert server.httpd is None
    assert "не запустился" in capsys.readouterr().out.lower()


# ------------------------------------------------------------- сама страница

def test_page_has_hero_and_panels():
    assert 'id="hero"' in hub.PAGE
    assert 'id="hero-name"' in hub.PAGE
    for pid in ("overview", "chat", "scenarios", "launcher",
                "memory", "hotkeys", "environment", "logs"):
        assert f'data-panel="{pid}"' in hub.PAGE


def test_nav_items_match_panels():
    nav = re.findall(r'class="nav-item[^"]*"\s+data-panel="([^"]+)"', hub.PAGE)
    panels = re.findall(r'class="panel[^"]*"\s+data-panel="([^"]+)"', hub.PAGE)
    assert nav == panels and len(nav) == 8


# ---------------------------------------------------- защита панели (1.1.0)

def test_local_hosts_include_loopback_and_configured():
    assert hub._local_hosts("127.0.0.1") == {"127.0.0.1", "localhost", "::1"}
    assert "192.168.1.10" in hub._local_hosts("192.168.1.10")
    assert hub._local_hosts("0.0.0.0") == {"127.0.0.1", "localhost", "::1"}


def test_host_and_origin_guards():
    allowed = hub._local_hosts("127.0.0.1")
    assert hub._host_ok("127.0.0.1:8765", allowed)
    assert hub._host_ok("localhost:8765", allowed)
    assert hub._host_ok("[::1]:8765", allowed)
    assert not hub._host_ok("evil.example:8765", allowed)
    assert not hub._host_ok("", allowed)
    assert hub._origin_ok(None, allowed)
    assert hub._origin_ok("http://127.0.0.1:8765", allowed)
    assert not hub._origin_ok("http://evil.example", allowed)


def test_build_status_has_version(fake_yuna):
    status = hub.build_status(fake_yuna, 0.0, autostart_on=False)
    assert status["version"]


def test_live_server_health_and_security_headers(fake_yuna, monkeypatch):
    from yuna2 import autostart

    monkeypatch.setattr(autostart, "is_enabled", lambda: False)
    server = hub.Hub(fake_yuna).start()
    try:
        base = f"http://127.0.0.1:{server.port}"
        resp = urllib.request.urlopen(base + "/api/health", timeout=5)
        assert resp.headers.get("X-Content-Type-Options") == "nosniff"
        data = json.loads(resp.read())
        assert data["ok"] is True and data["version"]
        page = urllib.request.urlopen(base + "/", timeout=5)
        assert "Content-Security-Policy" in page.headers
    finally:
        server.stop()


def test_live_server_rejects_foreign_origin(fake_yuna, monkeypatch):
    from yuna2 import autostart

    monkeypatch.setattr(autostart, "is_enabled", lambda: False)
    server = hub.Hub(fake_yuna).start()
    try:
        base = f"http://127.0.0.1:{server.port}"
        request = urllib.request.Request(
            base + "/api/chat",
            data=json.dumps({"text": "привет"}).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "Origin": "http://evil.example"})
        with pytest.raises(urllib.error.HTTPError) as info:
            urllib.request.urlopen(request, timeout=5)
        assert info.value.code == 403
    finally:
        server.stop()


def test_live_server_rejects_foreign_host(fake_yuna, monkeypatch):
    from yuna2 import autostart

    monkeypatch.setattr(autostart, "is_enabled", lambda: False)
    server = hub.Hub(fake_yuna).start()
    try:
        base = f"http://127.0.0.1:{server.port}"
        request = urllib.request.Request(base + "/api/status",
                                         headers={"Host": "evil.example"})
        with pytest.raises(urllib.error.HTTPError) as info:
            urllib.request.urlopen(request, timeout=5)
        assert info.value.code == 403
    finally:
        server.stop()


def test_page_action_buttons_have_no_icons():
    # Кнопки должны быть текстовыми: иконки mic/stop/power убраны.
    for icon in ("mic", "stop", "power"):
        assert f'data-i="{icon}"' not in hub.PAGE


def test_page_has_keycaps_and_polling():
    assert "keycap" in hub.PAGE  # кейкапы сочетаний клавиш
    assert "/api/status" in hub.PAGE
    assert 'body[data-panel="overview"]' in hub.PAGE  # статус не дублируется в шапке
    assert 'class="facts"' in hub.PAGE


def test_page_captures_physical_key():
    # На русской раскладке ev.key — кириллица; сочетание берём из ev.code.
    assert "ev.code" in hub.PAGE
    assert "Key([A-Z])" in hub.PAGE


def test_page_is_self_contained():
    # Ни одного внешнего ресурса: только <style>/<script> внутри документа.
    # (xmlns SVG — это пространство имён, а не загрузка.)
    assert 'src="http' not in hub.PAGE and 'href="http' not in hub.PAGE
    assert 'lang="ru"' in hub.PAGE


def test_catalog_has_actions(fake_yuna):
    catalog = hub.build_catalog(fake_yuna)
    assert [a["id"] for a in catalog["actions"]] == ["activate", "stop", "quit"]
    assert catalog["skill_labels"]["mute"] == "Выключить звук"
