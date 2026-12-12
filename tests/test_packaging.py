"""Метаданные релиза: единая версия, точка входа, лицензия."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from yuna2 import __version__

ROOT = Path(__file__).resolve().parent.parent


def _pyproject() -> dict:
    with (ROOT / "pyproject.toml").open("rb") as handle:
        return tomllib.load(handle)


def test_name_and_entry_point():
    data = _pyproject()
    assert data["project"]["name"] == "yuna2"
    assert data["project"]["scripts"]["yuna"] == "yuna2.cli:main"


def test_version_is_single_sourced():
    data = _pyproject()
    attr = data["tool"]["setuptools"]["dynamic"]["version"]["attr"]
    assert attr == "yuna2.__version__"
    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__)


def test_license_is_mit():
    data = _pyproject()
    assert data["project"]["license"] == "MIT"
    text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert text.startswith("MIT License")
