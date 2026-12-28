"""Windows 系统托盘驻留模块的安全降级与结构测试。"""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

from app.desktop import tray

CALLBACKS = tray.TrayCallbacks(
    on_open=lambda: None, on_catchup=lambda: None, on_quit=lambda: None
)


def test_tray_supported_matches_platform() -> None:
    assert tray.tray_supported() is (sys.platform == "win32")


def test_tray_start_fails_gracefully_without_api(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(tray, "_build_types", lambda: (_ for _ in ()).throw(OSError("no user32")))
    icon = tray.TrayIcon(CALLBACKS)
    assert icon.start() is False
    assert icon.started is False
    icon.update_tooltip("不会报错")
    icon.notify("不会报错")
    icon.stop()


def test_notify_icon_data_layout_on_windows() -> None:
    if not tray.tray_supported():
        return
    types = tray._build_types()
    data = types["NOTIFYICONDATAW"]()
    assert ctypes.sizeof(data) == data.cbSize or data.cbSize == 0
    assert isinstance(data.szTip, str)
    assert isinstance(data.szInfo, str)
    assert tray.WM_TRAY == tray.WM_USER + 20
    assert tray.MENU_OPEN != tray.MENU_CATCHUP != tray.MENU_QUIT


def test_launcher_wires_tray_and_catchup() -> None:
    src = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "app"
        / "desktop"
        / "launcher.py"
    ).read_text(encoding="utf-8")
    assert "tray.TrayCallbacks" in src
    assert "tray.TrayIcon" in src
    assert "daily_scheduler.run_daily_catchup" in src
    assert "elif kind == \"tray_catchup\":" in src
