"""桌面面板的主服务进程管理。

Web UI 本身是阻塞式服务（``ui.run`` / uvicorn）。如果在 tkinter 主线程里直接
调用它，窗口会永久失去响应；这里改为启动独立子进程，面板只负责轮询状态与
停止服务。打包版用自身 exe 加参数启动 CLI，源码版用当前 Python 解释器执行
``app.cli``，两条路径都由入口脚本处理 ``freeze_support``。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.desktop.subprocess_flags import no_window_kwargs, pid_alive
from app.paths import is_frozen, user_data_dir

SOURCE_SRC_DIR = Path(__file__).resolve().parents[2]
SERVICE_LOG = "desktop-service.log"
# 后台服务状态文件：面板关闭后服务仍在跑，新面板据此识别 pid 与真实访问地址，
# 不再依赖内存里的 Popen 对象（它随面板进程退出而消失）。
SERVICE_STATE_FILE = "desktop-service.state.json"
# 启动器偏好（目前只有「后台运行」勾选），持久化到用户目录。
LAUNCHER_PREF_FILE = "launcher-prefs.json"
DEFAULT_URL = "http://127.0.0.1:8080"


@dataclass(frozen=True)
class ServiceStatus:
    """一次操作的结果，给 UI 直接展示。"""

    ok: bool
    message: str


def service_command() -> list[str]:
    """返回启动主服务的命令行（不含日志重定向）。

    不加 ``--show``：后台运行模式下服务只监听、不自动弹浏览器；用户需要时
    从面板「打开应用主页」进入。端口可能漂移，实际地址由日志解析。
    """
    if is_frozen():
        return [str(Path(sys.executable).resolve()), "ui"]
    return [sys.executable, "-m", "app.cli", "ui"]


def service_environment() -> dict[str, str]:
    """源码运行时把 ``src/`` 注入 PYTHONPATH，打包版沿用当前环境。"""
    if not os.environ.get("DNF_USER_DATA_DIR", "").strip():
        from app.desktop import data_manager

        data_manager.apply_data_dir_pref()
    env = os.environ.copy()
    if is_frozen():
        # 主服务会比启动器活得更久；必须重置 PyInstaller onefile 的父子进程
        # 绑定，否则关闭启动器时其 _MEI 临时目录清理会破坏正在运行的服务，
        # 或弹出「failed to remove temporary directory」警告。
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        return env
    src = str(SOURCE_SRC_DIR)
    current = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = src if not current else f"{src}{os.pathsep}{current}"
    return env


PopenFactory = Callable[..., Any]


def _state_path() -> Path:
    return user_data_dir() / SERVICE_STATE_FILE


def _read_state() -> dict[str, Any]:
    """读取后台服务状态文件；损坏/不存在返回空字典。"""
    try:
        value = json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _write_state(pid: int) -> None:
    path = _state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"pid": pid}), encoding="utf-8")
    except OSError:  # 状态文件非关键路径，失败不影响服务本身
        pass


def _clear_state() -> None:
    try:
        _state_path().unlink(missing_ok=True)
    except OSError:
        pass


def load_background_pref() -> bool:
    """读取「后台运行」勾选；文件缺失或损坏时默认开启。"""
    try:
        raw = (user_data_dir() / LAUNCHER_PREF_FILE).read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError):
        return True
    if isinstance(data, dict) and isinstance(data.get("background"), bool):
        return bool(data["background"])
    return True


def save_background_pref(enabled: bool) -> None:
    """保存「后台运行」勾选；偏好文件非关键路径，写失败不影响使用。"""
    path = user_data_dir() / LAUNCHER_PREF_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"background": bool(enabled)}), encoding="utf-8")
    except OSError:
        pass


def _pid_alive(pid: int) -> bool:
    """进程是否仍存活（跨平台；不启子进程、不发信号）。

    Windows 上原先每 200ms 拉起一次 ``tasklist``，既闪命令框又拖慢启动；
    现统一走 Win32 API 查询。注意 Windows 不能用 ``os.kill(pid, 0)`` 探活
    （CPython 会把它当成终止信号），细节见 subprocess_flags 模块。
    """
    return pid_alive(pid)


def running_pid() -> int | None:
    """当前后台服务的存活 pid（含本面板之外启动的），没有返回 None。"""
    state = _read_state()
    try:
        pid = int(state.get("pid", 0))
    except (TypeError, ValueError):
        return None
    return pid if _pid_alive(pid) else None


def service_url() -> str:
    """从服务日志解析真实监听地址；端口漂移也能拿到正确 URL。

    日志由 ``app.ui.app.run`` 打印 ``Web UI 已启动：http://host:port``。
    只取端口、固定用 127.0.0.1 访问（服务默认监听 0.0.0.0）。
    """
    try:
        text = (user_data_dir() / SERVICE_LOG).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return DEFAULT_URL
    match = re.findall(r"Web UI 已启动：http://[^:\s]+:(\d+)", text)
    if not match:
        return DEFAULT_URL
    return f"http://127.0.0.1:{match[-1]}"


def _probe_health(url: str, timeout: float = 1.0) -> bool:
    """探测 Web 服务是否真正可用：GET /health 返回 200 才算就绪。

    端口可通不代表页面已经能打开，因此统一用应用自己的健康检查判断，
    避免启动器刚变绿就点「打开应用主页」却访问失败。
    """
    target = url.rstrip("/") + "/health"
    try:
        with urllib.request.urlopen(target, timeout=timeout) as response:  # noqa: S310
            return int(getattr(response, "status", 200)) == 200
    except (OSError, ValueError, urllib.error.URLError):
        return False


class MainService:
    """管理唯一的 Web UI 子进程；所有方法都可从 tkinter 主线程安全调用。"""

    def __init__(self, popen: PopenFactory | None = None) -> None:
        self._popen: PopenFactory = popen or subprocess.Popen
        self._process: Any | None = None
        self._log_handle: Any | None = None

    def is_running(self) -> bool:
        """服务是否在运行：既看本面板启动的进程，也看状态文件里的后台进程。

        面板关闭再打开时，旧的 Popen 对象已丢失，只能靠 pid 文件识别后台服务。
        """
        process = self._process
        if process is not None:
            if process.poll() is None:
                return True
            self._release()
        return running_pid() is not None

    def start(self) -> ServiceStatus:
        """后台启动主服务；已在运行时不重复拉起，不自动弹浏览器。"""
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
                **no_window_kwargs(),
            )
        except (OSError, ValueError) as exc:
            if log is not None:
                log.close()
            return ServiceStatus(False, f"启动主服务失败：{exc}")
        self._process = process
        self._log_handle = log
        try:
            _write_state(int(getattr(process, "pid", 0)))
        except (TypeError, ValueError):
            _write_state(0)
        return ServiceStatus(True, "主服务已启动（后台运行，不弹浏览器）")

    def wait_until_ready(self, timeout: float = 60.0, interval: float = 0.25) -> ServiceStatus:
        """等待主服务真正可访问（/health 返回 200）后再返回成功。

        进程拉起成功不等于 Web 页面可访问；启动器在等待期间显示加载动画，
        就绪后才切到绿色「打开应用主页」。启动过程中进程退出或超时都返回失败。
        """
        deadline = time.monotonic() + timeout
        while True:
            if not self.is_running():
                return ServiceStatus(False, "主服务启动失败，请查看日志 desktop-service.log")
            if _probe_health(service_url()):
                return ServiceStatus(True, "主服务已就绪（后台运行，不弹浏览器）")
            if time.monotonic() >= deadline:
                return ServiceStatus(False, "主服务启动超时，请查看日志 desktop-service.log")
            time.sleep(interval)

    def stop(self) -> ServiceStatus:
        """停止主服务：本面板启动的走 Popen，外部后台服务走 pid。"""
        process = self._process
        if process is not None and process.poll() is None:
            try:
                if sys.platform == "win32":
                    # taskkill /T 连子进程一起结束（uvicorn/reload 可能派生进程）。
                    result = subprocess.run(
                        ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                        capture_output=True,
                        text=True,
                        timeout=10,
                        check=False,
                        **no_window_kwargs(),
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
            _clear_state()
            return ServiceStatus(True, "主服务已关闭")

        # 本面板没有 Popen 对象：状态文件里的后台进程（面板重开场景）按 pid 停。
        pid = running_pid()
        if pid is None:
            _clear_state()
            return ServiceStatus(False, "主服务未在运行")
        try:
            if sys.platform == "win32":
                result = subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    capture_output=True, text=True, timeout=10, check=False,
                    **no_window_kwargs(),
                )
                if result.returncode != 0:
                    return ServiceStatus(False, "关闭主服务失败")
            else:
                os.kill(pid, 15)  # SIGTERM
        except (OSError, subprocess.TimeoutExpired) as exc:
            return ServiceStatus(False, f"关闭主服务失败：{exc}")
        _clear_state()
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
