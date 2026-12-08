"""开发环境的 desktop 子命令：直接启动桌面设置面板。"""

from __future__ import annotations

import app.cli as cli
import app.desktop.launcher as launcher


def test_desktop_command_parses() -> None:
    args = cli._build_parser().parse_args(["desktop"])
    assert args.command == "desktop"


def test_desktop_command_shows_launcher(monkeypatch) -> None:
    calls: list[bool] = []

    def fake_show_launcher() -> None:
        calls.append(True)

    monkeypatch.setattr(launcher, "show_launcher", fake_show_launcher)
    assert cli.main(["desktop"]) == 0
    assert calls == [True]


def test_desktop_launcher_does_not_start_ui_inline(monkeypatch) -> None:
    """面板返回后 CLI 不再阻塞调用 Web UI；服务由面板的子进程管理。"""
    import app.ui.app as ui_app

    calls: list[bool] = []

    def fake_show_launcher() -> None:
        calls.append(True)

    monkeypatch.setattr(launcher, "show_launcher", fake_show_launcher)

    def fail_ui(*_args, **_kwargs) -> None:
        raise AssertionError("桌面面板不应在 CLI 主线程内启动 Web UI")

    monkeypatch.setattr(ui_app, "run", fail_ui)
    assert cli.main(["desktop"]) == 0
    assert calls == [True]
