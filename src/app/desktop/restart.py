"""重启客户端主服务进程，使客户端热更新覆盖层立即生效。

热更新文件由 ``app_update_boot.install_overlay()`` 在进程启动时挂到
``sys.meta_path`` 最前面，无法替换当前进程内存里已加载的模块。因此点
「重启客户端」需要重新启动进程：

- 打包版：``sys.executable`` 是 exe，带 ``ui`` 参数重入入口脚本，重新挂载覆盖层；
- 源码版：``[python, -m, app.cli, *argv[1:]]``；
- Docker：PID 1 被替换，容器不退出、端口重新监听。

PyInstaller 6.x 的 onefile 启动器（Windows 单文件 exe）通过
``_PYI_ARCHIVE_FILE`` / ``_PYI_APPLICATION_HOME_DIR`` 让子进程复用父进程的
``_MEIxxxx`` 临时目录；如果直接重启自身而不重置这套环境变量，新旧进程会争抢
同一个解压目录，出现「failed to remove temporary directory _MEI...」以及重启后
随机缺 ``.pyd``（典型报错 ``No module named cryptography.hazmat.bindings._rust``）。
因此独立实例一律设置 ``PYINSTALLER_RESET_ENVIRONMENT=1``，Windows 冻结版再以
独立分离进程启动，避免继承父进程句柄。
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


def independent_env() -> dict[str, str]:
    """构造独立实例的环境：冻结版重置 PyInstaller 父子进程绑定。"""
    env = os.environ.copy()
    if getattr(sys, "frozen", False):
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def launch_independent(cmd: list[str]) -> None:
    """启动一个不复用当前 PyInstaller 临时目录的新实例，成功时不返回。"""
    env = independent_env()
    if getattr(sys, "frozen", False) and os.name == "nt":
        # Windows onefile：不能用 os.execv（本质仍是 CreateProcess + 继承句柄的
        # 子进程），改为真正分离的新进程；父进程随后直接退出，让 bootloader
        # 安心清理自己的 _MEI 目录。
        flags = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        )
        subprocess.Popen(cmd, env=env, close_fds=True, creationflags=flags)
        os._exit(0)
        return
    try:
        os.environ.update(env)
        os.execv(cmd[0], cmd)
    except OSError:
        # 极少数平台不允许 execv 覆盖自身，退化为起新进程后退出旧进程。
        subprocess.Popen(cmd, env=env, **no_window_kwargs())
        os._exit(0)
        return


def restart_launcher() -> bool:
    """由桌面启动器重启自身；失败返回 False 让调用方提示用户。"""
    cmd = launcher_restart_command()
    if not cmd or not cmd[0]:
        return False
    try:
        launch_independent(cmd)
    except OSError:
        return False
    return True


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
            launch_independent(cmd)
        except OSError:
            return

    timer = threading.Timer(max(delay, 0.0), _exec)
    timer.daemon = True
    timer.start()
    if on_schedule is not None:
        on_schedule()
    return True
