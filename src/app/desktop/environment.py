"""环境检测：给桌面启动器展示运行状态，全部为纯函数，便于测试。

检测项只回答"是什么状态"，不在这里做修复动作（下载/设置由各自服务负责）。
"""

from __future__ import annotations

import socket
import sys
from dataclasses import dataclass
from pathlib import Path

from app.paths import is_frozen, user_data_dir

DEFAULT_PORT = 8080
_PORT_SEARCH_SPAN = 100


@dataclass(frozen=True)
class EnvironmentInfo:
    """启动器「检测环境」面板的数据。"""

    python_version: str
    frozen: bool
    app_version: str
    data_dir: str
    database_exists: bool
    secret_key_exists: bool
    browser_installed: bool
    browser_path: str
    platform: str
    service_port: int = DEFAULT_PORT
    service_port_free: bool = True
    service_port_suggested: int = DEFAULT_PORT

    def lines(self) -> list[str]:
        """转成逐行文本，GUI 与 CLI 都能直接用。"""
        if self.service_port_free:
            port_line = f"服务端口：{self.service_port}（可用）"
        else:
            port_line = (
                f"服务端口：{self.service_port} 被占用，"
                f"启动时将自动改用 {self.service_port_suggested}"
            )
        return [
            f"运行形态：{'打包版' if self.frozen else '源码版'}",
            f"应用版本：{self.app_version}",
            f"Python：{self.python_version}",
            f"操作系统：{self.platform}",
            f"数据目录：{self.data_dir}",
            f"数据库：{'已初始化' if self.database_exists else '未初始化'}",
            f"加密密钥：{'已就绪' if self.secret_key_exists else '首次启动自动生成'}",
            f"浏览器内核：{'已安装' if self.browser_installed else '未安装（需下载）'}",
            f"浏览器路径：{self.browser_path or '—'}",
            port_line,
        ]


def _app_version() -> str:
    """优先读打包后的常量，回退 pyproject（源码版）。"""
    try:
        from app.core.constants import APP_VERSION

        return APP_VERSION
    except ImportError:
        return ""


def _chromium_executable() -> Path | None:
    """返回本机 Chromium 可执行文件；playwright 不可用时返回 None。"""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None
    with sync_playwright() as playwright:
        path = Path(playwright.chromium.executable_path)
    return path if path.is_file() else None


def port_free(port: int, host: str = "0.0.0.0") -> bool:
    """端口能否被绑定。绑定成功即视为空闲（随后立即关闭释放）。

    不设 SO_REUSEADDR：Windows 上该选项允许多个 socket 绑定同一端口，
    会让"占用中"误判为"空闲"，导致启动仍报端口冲突。
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
        except OSError:
            return False
        return True


def find_available_port(
    preferred: int = DEFAULT_PORT,
    host: str = "0.0.0.0",
    span: int = _PORT_SEARCH_SPAN,
) -> int:
    """从 preferred 起向上找第一个空闲端口；全占满则回退到 0（系统分配）。

    Web UI 绑定 0.0.0.0，因此检测同样绑定 0.0.0.0，覆盖所有网卡。
    """
    for port in range(preferred, preferred + span):
        if port_free(port, host):
            return port
    return 0


def detect_environment() -> EnvironmentInfo:
    """汇总启动器需要展示的环境状态。"""
    data_dir = user_data_dir()
    from app.paths import SECRET_KEY_FILENAME

    executable = _chromium_executable()
    port_free_now = port_free(DEFAULT_PORT)
    return EnvironmentInfo(
        python_version=sys.version.split()[0],
        frozen=is_frozen(),
        app_version=_app_version(),
        data_dir=str(data_dir),
        database_exists=(data_dir / "dnf_helper_local.db").is_file(),
        secret_key_exists=(data_dir / SECRET_KEY_FILENAME).is_file(),
        browser_installed=executable is not None,
        browser_path=str(executable) if executable else "",
        platform=sys.platform,
        service_port=DEFAULT_PORT,
        service_port_free=port_free_now,
        service_port_suggested=(
            DEFAULT_PORT if port_free_now else find_available_port(DEFAULT_PORT)
        ),
    )
