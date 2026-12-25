"""重启客户端主服务进程，使客户端热更新覆盖层立即生效。

热更新文件由 ``app_update_boot.install_overlay()`` 在进程启动时挂到
``sys.meta_path`` 最前面，无法替换当前进程内存里已加载的模块。因此点
「重启客户端」用 ``os.execv`` 原地替换当前进程：

- 打包版：``sys.executable`` 是 exe，带 ``ui`` 参数重入入口脚本，重新挂载覆盖层；
- 源码版：``[python, -m, app.cli, *argv[1:]]``；
- Docker：PID 1 被替换，容器不退出、端口重新监听。

原地 exec 保留 PID，桌面启动器持有的 Popen 与状态文件里的 pid 仍然有效，
不需要手动重启启动器或重新启动主服务。
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from app.desktop.subprocess_flags import no_window_kwargs


def restart_command() -> list[str]:
    """构造与当前进程启动方式一致的重启命令行。"""
    if getattr(sys, "frozen", False):
        return [sys.executable, *sys.argv[1:]]
    if Path(sys.argv[0]).name == "cli.py":
        return [sys.executable, "-m", "app.cli", *sys.argv[1:]]
    return [sys.executable, *sys.argv]


def launcher_restart_command() -> list[str]:
    """构造重启桌面启动器（无参数打开面板）的命令行。"""
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, "-m", "app.cli"]


def restart_client(
    *, delay: float = 1.0, on_schedule: Callable[[], None] | None = None
) -> bool:
    """延迟后用当前命令行原地重启；返回是否已发起。

    延迟一秒让按钮点击的 HTTP 响应与 ``ui.notify`` 先送达浏览器，避免连接重置
    让用户以为点击失败。
    """
    cmd = restart_command()
    if not cmd or not cmd[0]:
        return False

    def _exec() -> None:
        try:
            os.execv(cmd[0], cmd)
        except OSError:
            # 极少数平台不允许 execv 覆盖自身，退化为起新进程后退出旧进程。
            try:
                subprocess.Popen(cmd, **no_window_kwargs())
            except OSError:
                return
            os._exit(0)

    timer = threading.Timer(max(delay, 0.0), _exec)
    timer.daemon = True
    timer.start()
    if on_schedule is not None:
        on_schedule()
    return True
