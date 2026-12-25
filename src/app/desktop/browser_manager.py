"""桌面启动器的浏览器内核管理：检测、下载。

打包版里 ``sys.executable`` 指向 exe 而非 python，``python -m playwright`` 不可用。
精简版 exe 也不内置 playwright 驱动（控制体积与启动速度）；首次点「下载内核」时
由 ``app.playwright_runtime`` 从授权服务器免费拉取对应平台的 Python 包 + node +
cli.js 到用户目录并注入 ``sys.path``，随后统一走
``node cli.js install chromium`` 下载 Chromium，源码版与冻结版通用。
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.desktop.subprocess_flags import no_window_kwargs

MIRROR_HOST = "https://npmmirror.com/mirrors/playwright"

# 「浏览器内核说明」按钮的弹窗内容：说清它不是必需品，以及何时才需要。
BROWSER_HELP = """浏览器内核（Chromium）说明

【这不是必须下载的】
日常流程——扫码登录、领取活动、查看记录——全部走纯 HTTP，不需要浏览器内核。
不下载它，正常领取活动完全不受影响。

【什么情况下才需要】
1. 浏览器扫码登录降级：论坛 / 心悦等渠道在自动补齐凭证失败时，会降级打开浏览器扫码。
2. 自动账密登录的验证码：触发 QQ 风控验证码时，需要在浏览器页面里查看并提交。
3. 依赖 JS 渲染的页面：少数活动页或授权流程靠脚本执行，纯 HTTP 无法完成。

【精简版 vs 完整版】
- 精简版：不含浏览器内核。首次遇到上述场景时程序会提示并按需下载（约 130MB）。
- 完整版（-full.zip）：已预下载并内置浏览器内核，解压即可用上述功能，无需再下载。

【建议】
只用扫码登录 + 自动领取的话，不必下载，省下 130MB 空间和下载时间。
经常需要浏览器扫码或遇到验证码，可以提前下载，或直接使用完整版。
"""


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
    # Windows 的 node 带 .exe 后缀（与 build_full.py 同类问题）
    node = driver / ("node.exe" if os.name == "nt" else "node")
    cli = driver / "package" / "cli.js"
    if not node.is_file() or not cli.is_file():
        return None
    return node, cli


def chromium_installed() -> bool:
    """检测 Chromium 内核是否已就绪（不启动浏览器）。"""
    from app.playwright_runtime import ensure_importable

    ensure_importable()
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
        **no_window_kwargs(),
    )


def install_chromium(*, timeout: int = 600) -> InstallResult:
    """下载 Chromium 内核：官方源失败自动回退国内镜像。

    供桌面启动器在后台线程调用；GUI 只展示结果，不阻塞事件循环。
    """
    paths = _driver_paths()
    if paths is None:
        from app import playwright_runtime

        ok, message = playwright_runtime.download_runtime()
        if not ok:
            return InstallResult(False, message)
        paths = _driver_paths()
        if paths is None:
            return InstallResult(False, "Playwright 驱动未就绪，请重试下载内核")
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
