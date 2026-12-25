"""重启客户端与重启主服务按钮的离线测试。"""

from __future__ import annotations

import inspect

import pytest

from app.desktop import launcher, restart
from app.ui import app as ui_app


def test_restart_command_frozen_and_source(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(restart.sys, "frozen", True, raising=False)
    monkeypatch.setattr(restart.sys, "executable", "/opt/dnf-helper/dnf-helper")
    monkeypatch.setattr(restart.sys, "argv", ["dnf-helper", "ui"])
    assert restart.restart_command() == ["/opt/dnf-helper/dnf-helper", "ui"]
    assert restart.launcher_restart_command() == ["/opt/dnf-helper/dnf-helper"]

    monkeypatch.setattr(restart.sys, "frozen", False, raising=False)
    monkeypatch.setattr(restart.sys, "executable", "/usr/bin/python3")
    monkeypatch.setattr(restart.sys, "argv", ["/repo/src/app/cli.py", "ui"])
    assert restart.restart_command() == ["/usr/bin/python3", "-m", "app.cli", "ui"]
    assert restart.launcher_restart_command() == ["/usr/bin/python3", "-m", "app.cli"]


def test_restart_client_execs_same_command(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(restart, "restart_command", lambda: ["/bin/exe", "ui"])
    monkeypatch.setattr(restart.os, "execv", lambda exe, cmd: calls.append((exe, cmd)))

    class FakeTimer:
        def __init__(self, delay: float, fn: object) -> None:
            self.delay = delay
            self.fn = fn

        def start(self) -> None:
            assert self.delay == 0.0
            self.fn()  # type: ignore[operator]

    monkeypatch.setattr(restart.threading, "Timer", FakeTimer)
    assert restart.restart_client(delay=0.0) is True
    assert calls == [("/bin/exe", ["/bin/exe", "ui"])]


def test_launcher_offers_restart_after_client_update() -> None:
    """客户端热更新后由启动器提供「重启客户端」，Web 不再承担更新职责。"""
    src = inspect.getsource(launcher.Launcher._build_widgets)
    assert '"重启客户端"' in src
    assert "self._restart_client" in src
    assert "self._restart_client_button.set(disabled=True)" in src
    assert "restart_client" in inspect.getsource(launcher.Launcher._finish_update)
    assert "restart_client" not in inspect.getsource(ui_app)


def test_launcher_restarts_only_main_service_after_activity_update() -> None:
    """活动包更新后只需重启主服务，避免重启启动器与丢失面板状态。"""
    src = inspect.getsource(launcher.Launcher._restart_service_async)
    assert "self._service.stop()" in src
    assert "self._service.start()" in src
    assert "os.execv" not in src
    assert '"重启主服务"' in inspect.getsource(launcher.Launcher._build_widgets)
