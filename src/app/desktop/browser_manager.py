"""桌面启动器的浏览器内核管理：检测、下载。

打包版里 ``sys.executable`` 指向 exe 而非 python，``python -m playwright`` 不可用。
Playwright 的 driver 自带 node + cli.js（随 Python 包安装），可直接
``node cli.js install chromium``，源码版与冻结版通用。
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

MIRROR_HOST = "https://npmmirror.com/mirrors/playwright"


@dataclass(frozen=True)
class InstallResult:
    """一次浏览器安装的结果。"""

    ok: bool
    message: str


def _driver_paths() -> tuple[Path, Path] | None:
    """返回 (node 可执行文件, cli.js)；playwright 未安装时返回 None。"""
    try:
        import playwright
    except ImportError:
        return None
    driver = Path(playwright.__file__).resolve().parent / "driver"
    node = driver / "node"
    cli = driver / "package" / "cli.js"
    if not node.is_file() or not cli.is_file():
        return None
    return node, cli


def chromium_installed() -> bool:
    """检测 Chromium 内核是否已就绪（不启动浏览器）。"""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False
    with sync_playwright() as playwright:
        return Path(playwright.chromium.executable_path).is_file()


def _install_once(
    node: Path, cli: Path, *, mirror: bool, timeout: int
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    if mirror:
        env["PLAYWRIGHT_DOWNLOAD_HOST"] = MIRROR_HOST
    return subprocess.run(
        [str(node), str(cli), "install", "chromium"],
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )


def install_chromium(*, timeout: int = 600) -> InstallResult:
    """下载 Chromium 内核：官方源失败自动回退国内镜像。

    供桌面启动器在后台线程调用；GUI 只展示结果，不阻塞事件循环。
    """
    paths = _driver_paths()
    if paths is None:
        return InstallResult(False, "Playwright 驱动未随包安装，无法下载浏览器")
    node, cli = paths
    try:
        result = _install_once(node, cli, mirror=False, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return InstallResult(False, f"官方源下载失败：{exc}")
    if result.returncode == 0:
        return InstallResult(True, "浏览器内核下载完成")

    try:
        result = _install_once(node, cli, mirror=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return InstallResult(False, f"镜像源下载失败：{exc}")
    if result.returncode == 0:
        return InstallResult(True, "浏览器内核下载完成（国内镜像）")

    detail = (result.stderr or result.stdout or "").strip().splitlines()
    tail = detail[-1] if detail else f"exit={result.returncode}"
    return InstallResult(False, f"下载失败：{tail}")


def browser_ready_text() -> str:
    """给启动器状态区显示的一句话。"""
    return "浏览器内核已安装" if chromium_installed() else "浏览器内核未安装，请点击下载"
