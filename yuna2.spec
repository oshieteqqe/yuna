# -*- mode: python ; coding: utf-8 -*-
"""Сборка yuna2.exe через PyInstaller (экспериментально).

    pip install pyinstaller
    pyinstaller yuna2.spec

Получится папка `dist/yuna2/` с `yuna2.exe` (запуск без консоли).
Важно: модели (models/, ~200+ МБ) в сборку НЕ кладём — положи их рядом с
`dist/yuna2/` или укажи пути в config/yuna.toml. torch и sherpa-onnx тяжёлые,
поэтому сборка идёт «папкой» (onedir), а не одним файлом — это надёжнее.
"""

from pathlib import Path

root = Path(SPECPATH)

a = Analysis(
    ["scripts/run_yuna.py"],
    pathex=[str(root)],
    binaries=[],
    datas=[(str(root / "config"), "config")],
    hiddenimports=[
        "sherpa_onnx", "vosk", "sounddevice", "soundfile",
        "num2words", "ollama",
    ],
    excludes=["tkinter", "matplotlib"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="yuna2",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,          # без чёрного окна
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="yuna2",
)
