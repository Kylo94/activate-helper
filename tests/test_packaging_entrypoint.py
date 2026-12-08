"""打包入口：无参数双击显示桌面启动器，带参数走 CLI。"""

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


def test_no_args_shows_launcher(monkeypatch) -> None:
    calls: list[list[str]] = []
    launcher_calls: list[bool] = []
    monkeypatch.setattr(cli, "main", lambda argv: calls.append(list(argv)) or 0)
    monkeypatch.setattr(sys, "argv", ["dnf-helper.exe"])

    import app.desktop.launcher as launcher

    def fake_show_launcher() -> None:
        launcher_calls.append(True)

    monkeypatch.setattr(launcher, "show_launcher", fake_show_launcher)
    entrypoint = _load_entrypoint()

    assert entrypoint.run() == 0
    assert launcher_calls == [True]
    assert calls == []  # Web UI 由面板的后台子进程管理，不再走入口主线程


def test_no_args_launcher_does_not_block_in_cli(monkeypatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(cli, "main", lambda argv: calls.append(list(argv)) or 0)
    monkeypatch.setattr(sys, "argv", ["dnf-helper.exe"])

    import app.desktop.launcher as launcher

    monkeypatch.setattr(launcher, "show_launcher", lambda: None)
    entrypoint = _load_entrypoint()

    assert entrypoint.run() == 0
    assert calls == []


def test_explicit_args_are_preserved(monkeypatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(cli, "main", lambda argv: calls.append(list(argv)) or 0)
    monkeypatch.setattr(sys, "argv", ["dnf-helper.exe", "activities"])

    entrypoint = _load_entrypoint()

    assert entrypoint.run() == 0
    assert calls == [["activities"]]
