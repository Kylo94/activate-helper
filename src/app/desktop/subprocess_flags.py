"""Windows 子进程的控制台窗口隐藏与进程探活封装。

打包版 spec 用 ``console=False``，程序自身不弹控制台；但它用 ``subprocess``
拉起的控制台程序（tasklist / taskkill / schtasks / cmd / node.exe）在 Windows
上仍会各自弹一个黑窗口——启动/停止服务、设置定时任务时就会闪一串命令框。
所有这类调用统一经过 :func:`no_window_kwargs` 加 ``CREATE_NO_WINDOW``。

进程探活也有 Windows 专属坑：``os.kill(pid, 0)`` **不能**用来判断存活——
CPython 的 Windows 实现会把任意信号（含 0）交给 TerminateProcess，等于杀掉
进程。原来每 200ms 拉起一次 ``tasklist`` 既闪框又拖慢启动，改用
:func:`pid_alive` 的 Win32 API 只查询、不干预、不起子进程。
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from typing import Any


def no_window_kwargs() -> dict[str, Any]:
    """返回给 ``subprocess.run`` / ``Popen`` 的额外参数。

    Windows 下隐藏子进程控制台窗口，其他平台返回空字典（不影响原行为、不破坏
    测试里注入的假 subprocess）。
    """
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def _pid_alive_win32(pid: int) -> bool:
    """用 Win32 API 查询进程是否存活，不发送信号也不终止进程。"""
    # getattr 取 windll：typeshed 在非 Windows 平台不声明该属性，直接引用会被
    # mypy strict 判定为不存在；本函数只在 win32 分支调用。B009 不适用此跨平台场景。
    kernel32: Any = getattr(ctypes, "windll").kernel32  # noqa: B009
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def pid_alive(pid: int) -> bool:
    """跨平台进程探活：不启动子进程、不发送任何信号。

    取代原 ``tasklist`` 轮询（闪框 + 启动慢）与不可用的 ``os.kill(pid, 0)``。
    """
    if pid <= 0:
        return False
    if sys.platform == "win32":
        return _pid_alive_win32(pid)
    try:
        os.kill(pid, 0)
    except (OSError, ProcessLookupError):
        return False
    return True
