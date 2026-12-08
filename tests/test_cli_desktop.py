"""开发环境的 desktop 子命令：直接启动桌面设置面板。"""

from __future__ import annotations

import app.cli as cli
import app.desktop.launcher as launcher


def test_desktop_command_parses() -> None:
    args = cli._build_parser().parse_args(["desktop"])
    assert args.command == "desktop"


def test_desktop_command_shows_launcher(monkeypatch) -> None:
    calls: list[bool] = []

    monkeypatch.setattr(launcher, "show_launcher", lambda: calls.append(True) or False)
    assert cli.main(["desktop"]) == 0
    assert calls == [True]


def test_desktop_launcher_cancelled_skips_ui(monkeypatch) -> None:
    """面板被取消时不启动 Web UI。"""
    import app.ui.app as ui_app

    monkeypatch.setattr(launcher, "show_launcher", lambda: False)

    def fail_ui(*_args, **_kwargs) -> None:
        raise AssertionError("取消面板后不应启动 Web UI")

    monkeypatch.setattr(ui_app, "run", fail_ui)
    assert cli.main(["desktop"]) == 0
