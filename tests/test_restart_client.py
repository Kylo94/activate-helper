"""重启客户端按钮的离线测试。"""

from __future__ import annotations

import inspect

import pytest

from app.desktop import restart
from app.ui import app as ui_app
from app.ui.pages import license_page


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


def test_ui_offers_restart_after_client_update() -> None:
    """授权页与首页更新弹窗都要有「重启客户端」按钮并调用 restart_client。"""
    license_src = inspect.getsource(license_page.render)
    app_src = inspect.getsource(ui_app._build_page)
    for src in (license_src, app_src):
        assert "重启客户端" in src
        assert "restart_client(delay=1.2)" in src
        assert "restart_button.set_visibility(True)" in src
