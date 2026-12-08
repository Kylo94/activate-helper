"""环境检测：给桌面启动器展示运行状态，全部为纯函数，便于测试。

检测项只回答"是什么状态"，不在这里做修复动作（下载/设置由各自服务负责）。
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from app.paths import is_frozen, user_data_dir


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

    def lines(self) -> list[str]:
        """转成逐行文本，GUI 与 CLI 都能直接用。"""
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


def detect_environment() -> EnvironmentInfo:
    """汇总启动器需要展示的环境状态。"""
    data_dir = user_data_dir()
    from app.paths import SECRET_KEY_FILENAME

    executable = _chromium_executable()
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
    )
