"""打包入口的默认启动参数测试。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import app.cli as cli


def _load_entrypoint():
    path = Path(__file__).resolve().parents[1] / "packaging" / "entrypoint.py"
    spec = importlib.util.spec_from_file_location("packaging_entrypoint", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_no_args_starts_ui_with_browser(monkeypatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(cli, "main", lambda argv: calls.append(list(argv)) or 0)
    monkeypatch.setattr(sys, "argv", ["dnf-helper.exe"])

    entrypoint = _load_entrypoint()

    assert entrypoint.run() == 0
    assert calls == [["ui", "--show"]]


def test_explicit_args_are_preserved(monkeypatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(cli, "main", lambda argv: calls.append(list(argv)) or 0)
    monkeypatch.setattr(sys, "argv", ["dnf-helper.exe", "activities"])

    entrypoint = _load_entrypoint()

    assert entrypoint.run() == 0
    assert calls == [["activities"]]
