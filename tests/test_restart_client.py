"""重启客户端与重启主服务按钮的离线测试。"""

from __future__ import annotations

import inspect
import os
from typing import Any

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


def test_independent_env_resets_pyinstaller_parent_binding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """冻结版重启必须重置 PyInstaller 环境变量，避免新旧进程共用 _MEI 目录。"""
    monkeypatch.delenv("PYINSTALLER_RESET_ENVIRONMENT", raising=False)
    monkeypatch.setattr(restart.sys, "frozen", True, raising=False)
    assert restart.independent_env()["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
    assert "PYINSTALLER_RESET_ENVIRONMENT" not in os.environ

    monkeypatch.setattr(restart.sys, "frozen", False, raising=False)
    assert "PYINSTALLER_RESET_ENVIRONMENT" not in restart.independent_env()


def test_windows_frozen_restart_spawns_detached_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows onefile 不用 os.execv，改为独立分离进程以清理自己的 _MEI 目录。"""
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(restart.sys, "frozen", True, raising=False)
    monkeypatch.setattr(restart.os, "name", "nt")
    monkeypatch.setattr(
        restart.subprocess,
        "Popen",
        lambda cmd, **kw: calls.append({"cmd": cmd, "kw": kw}),
    )
    monkeypatch.setattr(restart.os, "_exit", lambda _code: None)
    monkeypatch.setattr(
        restart.os, "execv", lambda *_a: pytest.fail("Windows frozen must not execv")
    )
    assert restart.sys.frozen is True
    assert restart.os.name == "nt"
    assert restart.launch_independent.__globals__["os"] is restart.os
    assert restart.launch_independent.__globals__["sys"] is restart.sys
    restart.launch_independent(["C:/dnf-helper.exe"])
    assert len(calls) == 1
    assert calls[0]["cmd"] == ["C:/dnf-helper.exe"]
    assert calls[0]["kw"]["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
    assert calls[0]["kw"]["close_fds"] is True
    assert calls[0]["kw"]["creationflags"] & 0x00000008


def test_launcher_restart_uses_independent_launch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(restart, "launcher_restart_command", lambda: ["/bin/exe"])
    monkeypatch.setattr(restart, "launch_independent", lambda cmd: None)
    assert restart.restart_launcher() is True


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


def test_launcher_check_update_shows_real_reason() -> None:
    """检查更新失败时展示真实原因（例如需整包升级），不静默写成已是最新版本。"""

    class Var:
        def __init__(self) -> None:
            self.value = ""

        def set(self, value: str) -> None:
            self.value = value

    panel = object.__new__(launcher.Launcher)
    panel._update_progress = None
    panel._update_check_button = None
    panel._update_apply_button = None
    panel._restart_client_button = None
    panel._restart_service_button = None
    panel._update_busy = True
    panel._update_status = Var()
    panel._client_status = Var()
    panel._activity_status = Var()
    panel._finish_update(
        {
            "ok": True,
            "pending": {},
            "message": "热更新无法解决此问题，需要重新触发 GitHub 打包并下载新客户端整包",
            "client_status": "客户端：需整包升级 v4.0.0+",
        },
        checking=True,
    )
    assert panel._update_busy is False
    assert "GitHub 打包" in panel._update_status.value
    assert "整包升级" in panel._client_status.value

    panel._finish_update({"ok": True, "pending": {}}, checking=True)
    assert panel._update_status.value == "已是最新版本"
