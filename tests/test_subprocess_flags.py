"""Windows 子进程窗口隐藏与进程探活的纯逻辑测试。

真机上才会走到 Win32 API；这里用假 ctypes 模块模拟 OpenProcess /
GetExitCodeProcess，保证探活语义在没有 Windows 环境时也能验证——尤其要
锁死「不用 os.kill(pid, 0) 探活」这条，避免有人改回去误杀进程。
"""

from __future__ import annotations

import subprocess
import sys
from types import SimpleNamespace

import pytest

from app.desktop import subprocess_flags


def test_no_window_kwargs_is_empty_off_windows() -> None:
    if sys.platform == "win32":
        pytest.skip("该用例仅验证非 Windows 平台")
    assert subprocess_flags.no_window_kwargs() == {}


def test_no_window_kwargs_sets_flag_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess_flags, "sys", SimpleNamespace(platform="win32"))
    kwargs = subprocess_flags.no_window_kwargs()
    assert kwargs["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def test_pid_alive_rejects_nonpositive_pid() -> None:
    assert subprocess_flags.pid_alive(0) is False
    assert subprocess_flags.pid_alive(-1) is False


def test_pid_alive_off_windows_uses_os_kill(monkeypatch: pytest.MonkeyPatch) -> None:
    if sys.platform == "win32":
        pytest.skip("该用例仅验证非 Windows 平台")
    seen: list[tuple[int, int]] = []

    def fake_kill(pid: int, sig: int) -> None:
        seen.append((pid, sig))

    monkeypatch.setattr(subprocess_flags.os, "kill", fake_kill)
    assert subprocess_flags.pid_alive(4242) is True
    assert seen == [(4242, 0)]

    def gone(pid: int, sig: int) -> None:
        raise ProcessLookupError

    monkeypatch.setattr(subprocess_flags.os, "kill", gone)
    assert subprocess_flags.pid_alive(4242) is False


def _fake_ctypes(exit_code: int, *, handle: int = 123, query_ok: bool = True) -> SimpleNamespace:
    """构造假 ctypes.windll：GetExitCodeProcess 把 exit_code 写回 out.value。"""

    class FakeUlong:
        def __init__(self) -> None:
            self.value = 0

    kernel32 = SimpleNamespace(
        OpenProcess=lambda _access, _inherit, _pid: handle,
        GetExitCodeProcess=lambda _handle, out: _set_exit(out, exit_code) if query_ok else 0,
        CloseHandle=lambda _handle: None,
    )
    return SimpleNamespace(
        windll=SimpleNamespace(kernel32=kernel32),
        c_ulong=FakeUlong,
        byref=lambda value: value,
    )


def _set_exit(out: object, code: int) -> int:
    out.value = code  # type: ignore[attr-defined]
    return 1


def test_pid_alive_win32_still_active(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess_flags, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(subprocess_flags, "ctypes", _fake_ctypes(259))
    assert subprocess_flags.pid_alive(4242) is True


def test_pid_alive_win32_exited(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess_flags, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(subprocess_flags, "ctypes", _fake_ctypes(0))
    assert subprocess_flags.pid_alive(4242) is False


def test_pid_alive_win32_query_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess_flags, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(subprocess_flags, "ctypes", _fake_ctypes(259, query_ok=False))
    assert subprocess_flags.pid_alive(4242) is False


def test_pid_alive_win32_no_handle(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess_flags, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(subprocess_flags, "ctypes", _fake_ctypes(259, handle=0))
    assert subprocess_flags.pid_alive(4242) is False
