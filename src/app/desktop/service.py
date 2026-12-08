"""桌面面板的主服务进程管理。

Web UI 本身是阻塞式服务（``ui.run`` / uvicorn）。如果在 tkinter 主线程里直接
调用它，窗口会永久失去响应；这里改为启动独立子进程，面板只负责轮询状态与
停止服务。打包版用自身 exe 加参数启动 CLI，源码版用当前 Python 解释器执行
``app.cli``，两条路径都由入口脚本处理 ``freeze_support``。
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.paths import is_frozen, user_data_dir

SOURCE_SRC_DIR = Path(__file__).resolve().parents[2]
SERVICE_LOG = "desktop-service.log"


@dataclass(frozen=True)
class ServiceStatus:
    """一次操作的结果，给 UI 直接展示。"""

    ok: bool
    message: str


def service_command() -> list[str]:
    """返回启动主服务的命令行（不含日志重定向）。"""
    if is_frozen():
        return [str(Path(sys.executable).resolve()), "ui", "--show"]
    return [sys.executable, "-m", "app.cli", "ui", "--show"]


def service_environment() -> dict[str, str]:
    """源码运行时把 ``src/`` 注入 PYTHONPATH，打包版沿用当前环境。"""
    env = os.environ.copy()
    if is_frozen():
        return env
    src = str(SOURCE_SRC_DIR)
    current = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = src if not current else f"{src}{os.pathsep}{current}"
    return env


PopenFactory = Callable[..., Any]


class MainService:
    """管理唯一的 Web UI 子进程；所有方法都可从 tkinter 主线程安全调用。"""

    def __init__(self, popen: PopenFactory | None = None) -> None:
        self._popen: PopenFactory = popen or subprocess.Popen
        self._process: Any | None = None
        self._log_handle: Any | None = None

    def is_running(self) -> bool:
        """轮询子进程；已退出时清理句柄并返回 False。"""
        process = self._process
        if process is None:
            return False
        if process.poll() is None:
            return True
        self._release()
        return False

    def start(self) -> ServiceStatus:
        """启动主服务；已在运行时不重复拉起。"""
        if self.is_running():
            return ServiceStatus(False, "主服务已在运行中")
        log_path = user_data_dir() / SERVICE_LOG
        log: Any | None = None
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log = log_path.open("a", encoding="utf-8")
            process = self._popen(
                service_command(),
                env=service_environment(),
                cwd=str(SOURCE_SRC_DIR.parent),
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        except (OSError, ValueError) as exc:
            if log is not None:
                log.close()
            return ServiceStatus(False, f"启动主服务失败：{exc}")
        self._process = process
        self._log_handle = log
        return ServiceStatus(True, "主服务已启动，网页即将打开")

    def stop(self) -> ServiceStatus:
        """停止主服务及其子进程树。"""
        if not self.is_running():
            return ServiceStatus(False, "主服务未在运行")
        process = self._process
        if process is None:  # is_running() 可能刚清理掉已退出的进程
            return ServiceStatus(False, "主服务未在运行")
        try:
            if sys.platform == "win32":
                # taskkill /T 连子进程一起结束（uvicorn/reload 可能派生进程）。
                result = subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
                if result.returncode != 0:
                    process.kill()
            else:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return ServiceStatus(False, f"关闭主服务失败：{exc}")
        finally:
            self._release()
        return ServiceStatus(True, "主服务已关闭")

    def _release(self) -> None:
        """释放进程与日志文件句柄。"""
        self._process = None
        handle, self._log_handle = self._log_handle, None
        if handle is not None:
            try:
                handle.close()
            except OSError:  # noqa: BLE001  关闭日志失败不影响服务状态
                pass
