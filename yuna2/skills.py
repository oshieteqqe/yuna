"""Встроенные навыки ЮНЫ: звук, яркость, скриншот, питание, окна, система.

Плюс реестр навыков, которым пользуются `router` (по фразе) и `tools`
(через `do = "..."` в tools.toml). Управление компьютером — на стандартной
библиотеке и PowerShell; тяжёлые пакеты необязательны.
"""

from __future__ import annotations

import ctypes
import logging
import re
from datetime import datetime
from typing import Callable

from . import sysops
from .config import Settings
from .domain import Danger

log = logging.getLogger("yuna2")


class SkillRegistry:
    """Навыки по имени. Каждый знает свой уровень риска."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.workdir = settings.work_path
        self.workdir.mkdir(parents=True, exist_ok=True)
        self._skills: dict[str, tuple[Callable[[dict], str], Danger]] = {}
        self._register()

    def _register(self) -> None:
        add = self._skills
        add["volume_up"] = (self.volume_up, Danger.SAFE)
        add["volume_down"] = (self.volume_down, Danger.SAFE)
        add["mute"] = (self.mute, Danger.SAFE)
        add["unmute"] = (self.unmute, Danger.SAFE)
        add["media_play"] = (self.media_play, Danger.SAFE)
        add["media_next"] = (self.media_next, Danger.SAFE)
        add["media_prev"] = (self.media_prev, Danger.SAFE)
        add["media_stop"] = (self.media_stop, Danger.SAFE)
        add["brightness_up"] = (self.brightness_up, Danger.SAFE)
        add["brightness_down"] = (self.brightness_down, Danger.SAFE)
        add["brightness_get"] = (self.brightness_get, Danger.SAFE)
        add["brightness_set"] = (self.brightness_set, Danger.SAFE)
        add["screenshot"] = (self.screenshot, Danger.SAFE)
        add["lock"] = (self.lock, Danger.SAFE)
        add["sys_info"] = (self.sys_info, Danger.SAFE)
        add["time"] = (self.time, Danger.SAFE)
        add["date"] = (self.date, Danger.SAFE)
        add["clipboard_get"] = (self.clipboard_get, Danger.SAFE)
        add["window_minimize"] = (self.window_minimize, Danger.SAFE)
        add["window_maximize"] = (self.window_maximize, Danger.SAFE)
        add["window_close"] = (self.window_close, Danger.CONFIRM)
        add["sleep"] = (self.sleep, Danger.CONFIRM)
        add["shutdown"] = (self.shutdown, Danger.CONFIRM)
        add["restart"] = (self.restart, Danger.CONFIRM)
        add["cancel_shutdown"] = (self.cancel_shutdown, Danger.SAFE)

    # ---------------------------------------------------------- реестр

    def has(self, name: str) -> bool:
        return name in self._skills

    def names(self) -> list[str]:
        return sorted(self._skills)

    def danger_of(self, name: str) -> Danger:
        entry = self._skills.get(name)
        return entry[1] if entry else Danger.SAFE

    def run(self, name: str, args: dict | None = None) -> str:
        entry = self._skills.get(name)
        if entry is None:
            return f"Неизвестный навык: {name}"
        func, _danger = entry
        try:
            return str(func(dict(args or {})))
        except Exception as exc:  # noqa: BLE001
            log.exception("навык %s", name)
            return f"Не получилось ({name}): {exc}"

    # ---------------------------------------------------------- звук

    def volume_up(self, args: dict) -> str:
        step = max(1, min(50, int(args.get("value", 5))))
        sysops.send_key(sysops.VK_VOLUME_UP, step)
        return f"Сделала громче (на {step})."

    def volume_down(self, args: dict) -> str:
        step = max(1, min(50, int(args.get("value", 5))))
        sysops.send_key(sysops.VK_VOLUME_DOWN, step)
        return f"Сделала тише (на {step})."

    def mute(self, args: dict) -> str:
        if not self._set_mute(True):
            sysops.send_key(sysops.VK_VOLUME_MUTE)
        return "Выключила звук."

    def unmute(self, args: dict) -> str:
        if not self._set_mute(False):
            sysops.send_key(sysops.VK_VOLUME_MUTE)
        return "Включила звук."

    @staticmethod
    def _set_mute(muted: bool) -> bool:
        try:
            from ctypes import POINTER, cast

            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

            devices = AudioUtilities.GetSpeakers()
            interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            volume = cast(interface, POINTER(IAudioEndpointVolume))
            volume.SetMute(1 if muted else 0, None)
            return True
        except Exception:  # noqa: BLE001
            return False

    def media_play(self, args: dict) -> str:
        sysops.send_key(sysops.VK_MEDIA_PLAY)
        return "Переключила воспроизведение."

    def media_next(self, args: dict) -> str:
        sysops.send_key(sysops.VK_MEDIA_NEXT)
        return "Следующий трек."

    def media_prev(self, args: dict) -> str:
        sysops.send_key(sysops.VK_MEDIA_PREV)
        return "Предыдущий трек."

    def media_stop(self, args: dict) -> str:
        sysops.send_key(sysops.VK_MEDIA_STOP)
        return "Остановила."

    # -------------------------------------------------------- яркость

    @staticmethod
    def _brightness_get() -> int | None:
        out = sysops.run_powershell(
            "(Get-CimInstance -Namespace root/WMI -ClassName "
            "WmiMonitorBrightness).CurrentBrightness")
        match = re.search(r"\d+", out or "")
        return int(match.group()) if match else None

    @staticmethod
    def _brightness_set(target: int) -> None:
        # ВАЖНО: на современном PowerShell у CimInstance НЕТ метода
        # `.WmiSetBrightness(...)` — такой вызов молча ничего не делает
        # (ошибка уходит в stderr и теряется). Работает только Invoke-CimMethod.
        # Ставим яркость сразу у всех мониторов.
        command = (
            "Get-CimInstance -Namespace root/WMI -ClassName "
            "WmiMonitorBrightnessMethods | ForEach-Object { Invoke-CimMethod "
            "-InputObject $_ -MethodName 'WmiSetBrightness' -Arguments "
            "@{ Timeout = [uint32]1; Brightness = [byte]" + str(int(target)) +
            " } | Out-Null }")
        sysops.run_powershell(command)

    def brightness_get(self, args: dict) -> str:
        current = self._brightness_get()
        return (f"Яркость экрана {current}%." if current is not None
                else "Не вижу управляемую яркость (часто так на внешних мониторах).")

    def brightness_up(self, args: dict) -> str:
        current = self._brightness_get()
        if current is None:
            return "Не вижу управляемую яркость."
        target = min(100, current + int(args.get("value", 10)))
        self._brightness_set(target)
        return f"Яркость {target}%."

    def brightness_down(self, args: dict) -> str:
        current = self._brightness_get()
        if current is None:
            return "Не вижу управляемую яркость."
        target = max(0, current - int(args.get("value", 10)))
        self._brightness_set(target)
        return f"Яркость {target}%."

    def brightness_set(self, args: dict) -> str:
        target = max(0, min(100, int(args.get("value", 50))))
        self._brightness_set(target)
        return f"Яркость {target}%."

    # --------------------------------------------------- экран и окна

    def screenshot(self, args: dict) -> str:
        path = self.workdir / f"screen_{datetime.now():%Y%m%d_%H%M%S}.png"
        try:
            from PIL import ImageGrab

            ImageGrab.grab(all_screens=True).save(path)
            return f"Скриншот сохранён: {path}"
        except Exception:  # noqa: BLE001
            pass
        safe = str(path).replace("'", "''")
        script = (
            "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
            "$b=[System.Windows.Forms.SystemInformation]::VirtualScreen;"
            "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
            "$g=[System.Drawing.Graphics]::FromImage($bmp);"
            "$g.CopyFromScreen($b.X,$b.Y,0,0,$bmp.Size);"
            f"$bmp.Save('{safe}',[System.Drawing.Imaging.ImageFormat]::Png);"
            "$g.Dispose();$bmp.Dispose()")
        sysops.run_powershell(script, timeout=30)
        return (f"Скриншот сохранён: {path}" if path.exists()
                else "Не получилось сделать скриншот.")

    @staticmethod
    def _window(action: str) -> str:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return "Не вижу активного окна."
        if action == "minimize":
            user32.ShowWindow(hwnd, 6)
            return "Свернула окно."
        if action == "maximize":
            user32.ShowWindow(hwnd, 3)
            return "Развернула окно."
        user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
        return "Закрываю активное окно."

    def window_minimize(self, args: dict) -> str:
        return self._window("minimize")

    def window_maximize(self, args: dict) -> str:
        return self._window("maximize")

    def window_close(self, args: dict) -> str:
        return self._window("close")

    # --------------------------------------------------------- питание

    @staticmethod
    def lock(args: dict) -> str:
        ctypes.windll.user32.LockWorkStation()
        return "Блокирую компьютер."

    @staticmethod
    def sleep(args: dict) -> str:
        try:
            ok = ctypes.windll.powrprof.SetSuspendState(0, 1, 0)
            return "Ухожу в сон." if ok else "Windows не разрешила уснуть."
        except Exception as exc:  # noqa: BLE001
            return f"Не смогла уснуть: {exc}"

    def _delay(self, args: dict) -> int:
        default = int(self.settings.behavior.confirm_ttl_sec // 8 or 8)
        return max(0, int(args.get("delay", default)))

    def shutdown(self, args: dict) -> str:
        delay = self._delay(args)
        sysops.run(["shutdown", "/s", "/t", str(delay)])
        return (f"Выключаю через {delay} секунд. Скажи «отмени выключение», "
                "чтобы передумать.") if delay else "Выключаю компьютер."

    def restart(self, args: dict) -> str:
        delay = self._delay(args)
        sysops.run(["shutdown", "/r", "/t", str(delay)])
        return (f"Перезагружаю через {delay} секунд. Скажи «отмени выключение», "
                "чтобы передумать.") if delay else "Перезагружаю компьютер."

    @staticmethod
    def cancel_shutdown(args: dict) -> str:
        sysops.run(["shutdown", "/a"])
        return "Отменила завершение работы."

    # ----------------------------------------------------------- прочее

    @staticmethod
    def clipboard_get(args: dict) -> str:
        data = sysops.run_powershell("Get-Clipboard -Raw")
        return "Буфер обмена пуст." if not data else "В буфере: " + data[:1500]

    def sys_info(self, args: dict) -> str:
        parts = []
        memory = sysops.memory_status()
        if memory:
            parts.append(f"ОЗУ {memory[0]:.1f} из {memory[1]:.1f} ГБ")
        battery = sysops.battery_status()
        if battery:
            parts.append(battery)
        return "Система: " + ", ".join(parts) + "." if parts else "Не смогла собрать данные."

    @staticmethod
    def time(args: dict) -> str:
        return sysops.time_text()

    @staticmethod
    def date(args: dict) -> str:
        return sysops.date_text()
