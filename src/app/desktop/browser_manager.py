"""桌面启动器的浏览器内核管理：检测、下载。

打包版里 ``sys.executable`` 指向 exe 而非 python，``python -m playwright`` 不可用。
精简版 exe 也不内置 playwright 驱动（控制体积与启动速度）；首次点「下载内核」时
由 ``app.playwright_runtime`` 从授权服务器免费拉取对应平台的 Python 包 + node +
cli.js 到用户目录并注入 ``sys.path``，随后统一走
``node cli.js install chromium`` 下载 Chromium，源码版与冻结版通用。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.desktop.subprocess_flags import no_window_kwargs

# 国内用户直连 playwright CDN 下载 Chromium 1255 常只有 ~0.2MB/s（191~217MiB 需十几分钟），
# 而 npmmirror 实测 ~8MB/s（约 16~30 秒）。默认走镜像，官方源仅作回退。
MIRROR_HOST = "https://npmmirror.com/mirrors/playwright"
MIRROR_TIMEOUT = 420
OFFICIAL_TIMEOUT = 180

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


def _chromium_executable() -> Path | None:
    """返回当前 Playwright 运行时期望的 Chromium 可执行文件路径。"""
    from app.playwright_runtime import ensure_browsers_path, ensure_importable

    ensure_browsers_path()
    ensure_importable()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None
    with sync_playwright() as playwright:
        return Path(playwright.chromium.executable_path)


def chromium_installed() -> bool:
    """检测 Chromium 内核是否已就绪（不启动浏览器）。"""
    executable = _chromium_executable()
    return executable is not None and executable.is_file()


def _browsers_roots() -> list[Path]:
    """Playwright 浏览器缓存根目录（环境变量优先，其次各平台默认位置）。"""
    from app.playwright_runtime import ensure_browsers_path

    env = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if env == "0":
        resolved = ensure_browsers_path()
        if resolved is not None:
            return [resolved]
    if env:
        return [Path(env)]
    roots = [Path.home() / ".cache" / "ms-playwright"]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.append(Path(local) / "ms-playwright")
    return roots


def _cleanup_partial_browsers() -> None:
    """清理安装中断留下的半成品目录，避免 Playwright 误判「已安装」而跳过。

    只在期望的可执行文件确实不存在时删除精确匹配的 ``chromium-<rev>`` 与
    ``chromium_headless_shell-<rev>`` 目录，不会碰其它浏览器或完整版内置内核。
    """
    paths = _driver_paths()
    if paths is None:
        return
    try:
        browsers = json.loads(
            (paths[1].parent / "browsers.json").read_text(encoding="utf-8")
        ).get("browsers", [])
    except (OSError, ValueError):
        return
    rev = next((b.get("revision") for b in browsers if b.get("name") == "chromium"), None)
    executable = _chromium_executable()
    if not rev or executable is None or executable.is_file():
        return
    for root in _browsers_roots():
        for name in (f"chromium-{rev}", f"chromium_headless_shell-{rev}"):
            target = root / name
            if target.is_dir():
                shutil.rmtree(target, ignore_errors=True)


def _install_once(
    node: Path,
    cli: Path,
    *,
    mirror: bool,
    timeout: int,
    on_progress: Callable[[str], None] | None = None,
    label: str = "国内镜像",
) -> subprocess.CompletedProcess[str]:
    from app.playwright_runtime import ensure_browsers_path

    # 与冻结版 Python 驱动的 PLAYWRIGHT_BROWSERS_PATH=0 对齐，避免 CLI 下到
    # 系统默认缓存而 Python 在 .local-browsers 里找不到内核。
    ensure_browsers_path()
    env = os.environ.copy()
    if mirror:
        env["PLAYWRIGHT_DOWNLOAD_HOST"] = MIRROR_HOST
    cmd = [str(node), str(cli), "install", "chromium"]
    if on_progress is None:
        return subprocess.run(
            cmd,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            **no_window_kwargs(),
        )

    # 流式读取 CLI 输出：Playwright 用 \r 刷新百分比，按行/回车拆段后上报进度。
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env=env,
        **no_window_kwargs(),
    )
    lines: list[str] = []
    last_pct = -1
    last_event = [time.monotonic()]
    finished = threading.Event()

    def report(text: str) -> None:
        last_event[0] = time.monotonic()
        on_progress(text)

    def drain(stream: Any) -> None:
        nonlocal last_pct
        buf = ""
        try:
            for chunk in iter(lambda: stream.read(4096), ""):
                last_event[0] = time.monotonic()
                buf += chunk
                parts = re.split(r"[\r\n]", buf)
                buf = parts.pop()
                for part in parts:
                    line = part.strip()
                    if not line:
                        continue
                    lines.append(line)
                    match = re.search(r"(\d{1,3})\s*%", line)
                    if match:
                        pct = int(match.group(1))
                        if pct != last_pct:
                            last_pct = pct
                            report(f"正在安装 Chromium 内核：{pct}%")
                    elif "Downloading" in line or "Installing" in line:
                        report("正在安装 Chromium 内核…")
        finally:
            stream.close()
        if buf.strip():
            line = buf.strip()
            lines.append(line)
            match = re.search(r"(\d{1,3})\s*%", line)
            if match and int(match.group(1)) != last_pct:
                report(f"正在安装 Chromium 内核：{match.group(1)}%")

    def heartbeat() -> None:
        # Windows 下 node 在管道里可能不刷新进度；定期给出心跳，避免看似「永久卡住」。
        while not finished.wait(2):
            if time.monotonic() - last_event[0] >= 20:
                hint = "国内镜像通常 1~3 分钟" if mirror else "正在连接官方源"
                report(f"仍在下载 Chromium 内核…（{hint}）")

    assert proc.stdout is not None
    reader = threading.Thread(target=drain, args=(proc.stdout,), daemon=True)
    reader.start()
    hb = threading.Thread(target=heartbeat, daemon=True)
    hb.start()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)
        raise
    finally:
        finished.set()
    reader.join(timeout=2)
    hb.join(timeout=2)
    output = "\n".join(lines)
    return subprocess.CompletedProcess(cmd, proc.returncode or 0, output, "")


def _failure_detail(result: subprocess.CompletedProcess[str]) -> str:
    combined = "\n".join(
        part for part in (result.stdout or "", result.stderr or "") if part
    )
    lines = [line.strip() for line in combined.splitlines() if line.strip()]
    return " | ".join(lines[-4:]) if lines else f"exit={result.returncode}"


def install_chromium(
    *, timeout: int | None = None, on_progress: Callable[[str], None] | None = None
) -> InstallResult:
    """下载并安装 Chromium 内核：默认国内镜像，失败回退官方源。

    供桌面启动器在后台线程调用；``on_progress`` 汇报驱动与内核的下载百分比与
    心跳，结束后复核可执行文件确实存在，并在失败时给出具体原因与路径。
    """

    def progress(text: str) -> None:
        if on_progress is not None:
            on_progress(text)

    from app.playwright_runtime import ensure_browsers_path

    ensure_browsers_path()
    paths = _driver_paths()
    if paths is None:
        from app import playwright_runtime

        progress("首次使用：正在下载 Playwright 驱动…")
        ok, message = playwright_runtime.download_runtime(on_progress=on_progress)
        if not ok:
            return InstallResult(False, message)
        paths = _driver_paths()
        if paths is None:
            return InstallResult(False, "Playwright 驱动未就绪，请重试下载内核")
    node, cli = paths

    # 官方 CDN 下载 191~217MiB 在国内常需十几分钟甚至超时；镜像优先可把等待
    # 压到 30 秒左右，也避免官方源超时残留导致「下载完成但未检测到」。
    if timeout is not None:
        sources: tuple[tuple[bool, int, str], ...] = (
            (False, timeout, "官方源"),
            (True, timeout, "国内镜像"),
        )
    else:
        sources = (
            (True, MIRROR_TIMEOUT, "国内镜像"),
            (False, OFFICIAL_TIMEOUT, "官方源"),
        )
    last_error = "未知错误"
    for mirror, source_timeout, label in sources:
        _cleanup_partial_browsers()
        progress(f"正在从{label}安装 Chromium 内核…")
        try:
            result = _install_once(
                node,
                cli,
                mirror=mirror,
                timeout=source_timeout,
                on_progress=on_progress,
                label=label,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            last_error = f"{label}下载失败：{exc}"
            continue
        if result.returncode == 0:
            if chromium_installed():
                return InstallResult(True, f"浏览器内核已安装（{label}）")
            executable = _chromium_executable()
            last_error = (
                "内核下载完成但未检测到 Chromium，请重试"
                f"（期望路径：{executable}）"
            )
            continue
        last_error = f"{label}下载失败：{_failure_detail(result)}"
    return InstallResult(False, last_error)


def browser_ready_text() -> str:
    """给启动器状态区显示的一句话。"""
    return "浏览器内核已安装" if chromium_installed() else "浏览器内核未安装，请点击下载"
