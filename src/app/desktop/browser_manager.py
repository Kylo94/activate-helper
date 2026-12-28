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
import platform as platform_mod
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

from app.desktop.subprocess_flags import no_window_kwargs
from app.download_progress import DownloadInfo, SpeedMeter

# 国内用户直连 playwright CDN 下载 Chromium 1255 常只有 ~0.2MB/s（191~217MiB 需十几分钟），
# 而 npmmirror 实测 ~8MB/s（约 16~30 秒）。默认走镜像，官方源仅作回退。
MIRROR_HOST = "https://npmmirror.com/mirrors/playwright"
MIRROR_LABEL = "国内镜像（npmmirror.com）"
OFFICIAL_HOST = "https://cdn.playwright.dev"
OFFICIAL_LABEL = "官方源（cdn.playwright.dev）"
MIRROR_TIMEOUT = 420
OFFICIAL_TIMEOUT = 180

# 「浏览器内核说明」按钮的弹窗内容：说清它不是必需品，以及何时才需要。
BROWSER_HELP = """浏览器内核（Chromium）说明

【不是必须下载的】
日常流程——扫码登录、领取活动、查看记录——全部走纯 HTTP，不需要浏览器内核。
不下载它，正常领取活动完全不受影响。

【什么情况下才需要】
1. 扫码弹窗里的「备用：浏览器扫码」（打开腾讯原登录页，可用已记住的头像快捷登录）。
2. 道聚城备用浏览器登录（补齐道域 skey）。
3. 论坛 / 心悦自动补齐失败后的浏览器兜底、COLG 论坛扫码登录、账密登录验证码。

【容量与精简方案】
- 优先复用系统浏览器：本机装有 Google Chrome 或 Microsoft Edge（Windows 10/11
  自带 Edge）时，只需补一个小体积的 Playwright 驱动（约 40–52MB），不再下载
  Chromium 内核；「管理内核」页可直接在已安装的系统浏览器之间切换，
  也可单独下载独立 Chromium 内核后切换。
- 没有系统浏览器时才下载 Chromium（Chrome for Testing，约 136–184MB，解压后
  约 300–380MB）。不再额外下载约 90MB 的 Headless Shell——无头扫码改用
  Chromium 自带的新无头模式，功能不变、体积更小。
- 所有发布包都不附带内核，需要时在启动器「诊断 → 管理内核」页或 Web UI
  顶栏「管理内核」手动点击下载独立内核，或选择已安装的系统浏览器并补齐驱动。
- 下载的浏览器统一放在用户数据目录下的 browsers/（例如
  ~/.dnf-helper/browsers/），不再写到启动器（exe）同级目录。下载页显示下载源、实时速度与精确进度。

【建议】
只用扫码登录 + 自动领取的话，不必下载；需要浏览器能力时优先使用系统
Chrome/Edge（省下数百 MB），没有系统浏览器再下载精简后的 Chromium 内核。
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
        # 精简版 exe 不含 Playwright 驱动：若启动器/主服务先于驱动下载启动，
        # 进程启动时的 ensure_importable 会漏掉后来才落盘的运行时。这里再尝试
        # 注入一次用户目录，避免长驻的 Web 进程一直误判「未安装内核」。
        try:
            from app import playwright_runtime
        except Exception:  # noqa: BLE001
            return None
        if not playwright_runtime.ensure_importable():
            return None
        try:
            import playwright
        except ImportError:
            return None
    driver = Path(playwright.__file__).resolve().parent / "driver"
    # Windows 的 node 带 .exe 后缀（跨平台驱动路径差异）
    node = driver / ("node.exe" if os.name == "nt" else "node")
    cli = driver / "package" / "cli.js"
    if not node.is_file() or not cli.is_file():
        return None
    return node, cli


def _installed_chromium_executable() -> Path | None:
    """不启动 Playwright，直接扫描已下载的 Chromium 可执行文件。

    ``playwright.chromium.executable_path`` 需要启动同步 API；在 Web（NiceGUI）
    的 asyncio 事件循环里调用会直接抛「Sync API inside the asyncio loop」，
    导致点击「备用浏览器扫码」后静默无反应。UI/检测路径一律走这里只读扫描。
    """
    paths = _driver_paths()
    if paths is None:
        return None
    cli = paths[1]
    revision: Any = None
    try:
        browsers = json.loads(
            (cli.parent / "browsers.json").read_text(encoding="utf-8")
        ).get("browsers", [])
        revision = next(
            (b.get("revision") for b in browsers if b.get("name") == "chromium"),
            None,
        )
    except (OSError, ValueError):
        revision = None
    for root in _browsers_roots():
        if not root.is_dir():
            continue
        bases = (
            [root / f"chromium-{revision}"]
            if revision
            else sorted(root.glob("chromium-*"))
        )
        for base in bases:
            if not base.is_dir():
                continue
            found: Path | None = None
            if sys.platform == "win32":
                found = next(
                    (p for p in base.glob("**/chrome.exe") if p.is_file()), None
                )
            elif sys.platform == "darwin":
                for pattern in (
                    "chrome-mac*/Google Chrome for Testing.app/Contents/MacOS/"
                    "Google Chrome for Testing",
                    "chrome-mac*/Chromium.app/Contents/MacOS/Chromium",
                    "**/Contents/MacOS/Google Chrome for Testing",
                    "**/Contents/MacOS/Chromium",
                ):
                    found = next((p for p in base.glob(pattern) if p.is_file()), None)
                    if found is not None:
                        break
            else:
                for pattern in ("chrome-linux64/chrome", "chrome-linux/chrome", "**/chrome"):
                    found = next((p for p in base.glob(pattern) if p.is_file()), None)
                    if found is not None:
                        break
            if found is not None:
                return found
    return None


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


def _system_browser_target() -> Any | None:
    """本机可复用的 Chrome/Edge（检测失败按无处理）。"""
    try:
        from app.sessions.browser import detect_system_browser

        return detect_system_browser()
    except Exception:  # noqa: BLE001
        return None


def system_browser_label() -> str:
    """当前可复用的系统浏览器名称（如 Microsoft Edge）；没有时返回空串。"""
    target = _system_browser_target()
    return str(getattr(target, "label", "") or "") if target is not None else ""


def chromium_installed() -> bool:
    """检测可用浏览器内核：Chromium 已装，或可复用系统 Chrome/Edge。

    全程只用文件系统与 Playwright 驱动元数据判断，**不启动 sync_playwright**，
    因此可在 Web 的 asyncio 事件循环中安全调用。驱动尚未下载时系统浏览器也
    无法驱动，仍算未就绪；下载驱动后检测到系统浏览器即跳过 Chromium 下载。
    """
    if _driver_paths() is None:
        return False
    if _installed_chromium_executable() is not None:
        return True
    return _system_browser_target() is not None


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
    if sys.platform == "darwin":
        roots.insert(0, Path.home() / "Library" / "Caches" / "ms-playwright")
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.append(Path(local) / "ms-playwright")
    return roots


def _cleanup_partial_browsers() -> None:
    """清理安装中断留下的半成品目录，避免 Playwright 误判「已安装」而跳过。

    只在期望的可执行文件确实不存在时删除精确匹配的 ``chromium-<rev>`` 与
    ``chromium_headless_shell-<rev>`` 目录，不会碰其它浏览器或系统浏览器缓存。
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


def _playwright_platform() -> tuple[str, str] | None:
    """映射到 Playwright 的 hostPlatform 与 CFT 压缩包后缀。"""
    machine = platform_mod.machine().lower()
    if sys.platform == "darwin":
        return ("mac-arm64", "mac-arm64") if machine == "arm64" else ("mac-x64", "mac-x64")
    if sys.platform == "win32":
        return ("win64", "win64")
    if sys.platform == "linux":
        if machine in ("x86_64", "amd64"):
            return ("linux64", "linux64")
        if machine in ("aarch64", "arm64"):
            return ("linux-arm64", "linux-arm64")
    return None


def _download_specs(cli: Path) -> list[tuple[str, str, str]] | None:
    """从 browsers.json 读出 Chromium 的下载路径与目录名。

    只下载完整 Chromium（约 136–184MB），不再附加 Headless Shell（约 90MB）：
    无头扫码改走 Chromium 的新无头模式（``channel="chromium"``），功能一致、
    安装体积显著更小。
    """
    plat = _playwright_platform()
    if plat is None:
        return None
    try:
        browsers = json.loads(
            (cli.parent / "browsers.json").read_text(encoding="utf-8")
        ).get("browsers", [])
    except (OSError, ValueError):
        return None
    chromium = next((b for b in browsers if b.get("name") == "chromium"), None)
    if chromium is None:
        return None
    version = chromium.get("browserVersion")
    revision = chromium.get("revision")
    if not version or not revision:
        return None
    key, suffix = plat
    return [
        (
            "Chromium 内核",
            f"builds/cft/{version}/{key}/chrome-{suffix}.zip",
            f"chromium-{revision}",
        )
    ]


def _stream_download(
    url: str,
    zip_path: Path,
    *,
    source: str,
    stage: str,
    deadline: float,
    on_progress: Callable[[str], None] | None,
    on_status: Callable[[DownloadInfo], None] | None,
) -> None:
    """流式下载并实时上报下载源、百分比、已下载大小与速度。"""

    def emit(info: DownloadInfo) -> None:
        if on_progress is not None:
            on_progress(info.format())
        if on_status is not None:
            on_status(info)

    emit(DownloadInfo(source=source, stage=stage))
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("下载超时")
    meter = SpeedMeter()
    done = 0
    with requests.get(url, stream=True, timeout=(15, min(60, remaining))) as resp:
        resp.raise_for_status()
        try:
            total = int(resp.headers.get("Content-Length") or 0)
        except ValueError:
            total = 0
        with zip_path.open("wb") as out:
            for chunk in resp.iter_content(chunk_size=256 * 1024):
                if not chunk:
                    continue
                if time.monotonic() > deadline:
                    raise TimeoutError("下载超时")
                out.write(chunk)
                done += len(chunk)
                emit(
                    DownloadInfo(
                        source=source,
                        stage=stage,
                        downloaded=done,
                        total=total,
                        speed_bps=meter.update(done),
                    )
                )
    if total and done != total:
        raise OSError(f"下载不完整：{done} / {total} 字节")


def _extract_browser(
    zip_path: Path,
    target: Path,
    *,
    source: str,
    stage: str,
    on_progress: Callable[[str], None] | None,
    on_status: Callable[[DownloadInfo], None] | None,
) -> None:
    """按 Playwright 目录布局解包并写 INSTALLATION_COMPLETE 标记。"""

    def emit(info: DownloadInfo) -> None:
        if on_progress is not None:
            on_progress(info.format())
        if on_status is not None:
            on_status(info)

    emit(DownloadInfo(source=source, stage=stage, state="extracting"))
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as archive:
        if archive.testzip() is not None:
            raise zipfile.BadZipFile("压缩包校验失败")
        for info in archive.infolist():
            name = info.filename.replace("\\", "/")
            parts = name.split("/")
            if not name or name.startswith("/") or ".." in parts:
                raise OSError(f"压缩包包含非法路径：{name}")
            dest = target / name
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:  # symlink
                link = archive.read(info).decode("utf-8", errors="replace")
                if link.startswith("/") or ".." in Path(link).parts:
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.is_symlink() or dest.exists():
                    dest.unlink()
                os.symlink(link, dest)
                continue
            if info.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as src, dest.open("wb") as out:
                shutil.copyfileobj(src, out)
    for candidate in target.rglob("*"):
        if candidate.is_file() and candidate.name in (
            "chrome",
            "chrome-headless-shell",
            "headless_shell",
        ):
            candidate.chmod(candidate.stat().st_mode | 0o755)
    (target / "INSTALLATION_COMPLETE").write_text("", encoding="utf-8")
    emit(DownloadInfo(source=source, stage=stage, state="done", downloaded=1, total=1))


def _stream_install(
    node: Path,
    cli: Path,
    *,
    mirror: bool,
    timeout: int,
    label: str,
    on_progress: Callable[[str], None] | None,
    on_status: Callable[[DownloadInfo], None],
) -> subprocess.CompletedProcess[str]:
    """流式下载 Chromium/Headless Shell，提供真实的源、速度与百分比。"""
    specs = _download_specs(cli)
    roots = _browsers_roots()
    if specs is None or not roots:
        raise ValueError("无法解析 Chromium 下载信息")
    host = MIRROR_HOST if mirror else OFFICIAL_HOST
    root = roots[0]
    # 内核目录只在真正开始下载时创建；避免启动/检测阶段生成空的 browsers/。
    root.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    for index, (title, rel, dir_name) in enumerate(specs, 1):
        stage = title if len(specs) == 1 else f"{title}（{index}/{len(specs)}）"
        url = f"{host}/{rel}"
        target = root / dir_name
        tmp_zip = root / f".{dir_name}.download.zip"
        try:
            _stream_download(
                url,
                tmp_zip,
                source=label,
                stage=stage,
                deadline=deadline,
                on_progress=on_progress,
                on_status=on_status,
            )
            _extract_browser(
                tmp_zip,
                target,
                source=label,
                stage=stage,
                on_progress=on_progress,
                on_status=on_status,
            )
        finally:
            tmp_zip.unlink(missing_ok=True)
    return subprocess.CompletedProcess([str(node), str(cli), "install", "chromium"], 0, "", "")


def _install_once(
    node: Path,
    cli: Path,
    *,
    mirror: bool,
    timeout: int,
    on_progress: Callable[[str], None] | None = None,
    label: str = MIRROR_LABEL,
    on_status: Callable[[DownloadInfo], None] | None = None,
) -> subprocess.CompletedProcess[str]:
    from app.playwright_runtime import ensure_browsers_path

    # 与冻结版 Python 驱动的 PLAYWRIGHT_BROWSERS_PATH=0 对齐，避免 CLI 下到
    # 系统默认缓存而 Python 在 .local-browsers 里找不到内核。
    ensure_browsers_path()
    if on_status is not None:
        try:
            return _stream_install(
                node,
                cli,
                mirror=mirror,
                timeout=timeout,
                label=label,
                on_progress=on_progress,
                on_status=on_status,
            )
        except (OSError, ValueError, TimeoutError, zipfile.BadZipFile) as exc:
            # 流式下载不可用时退回 Playwright CLI，仍保持按源回退策略。
            if on_progress is not None:
                on_progress(f"{label}流式下载失败（{exc}），改用 Playwright 安装器…")
    env = os.environ.copy()
    if mirror:
        env["PLAYWRIGHT_DOWNLOAD_HOST"] = MIRROR_HOST
    cmd = [str(node), str(cli), "install", "chromium", "--no-shell"]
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


def ensure_driver(
    *,
    on_progress: Callable[[str], None] | None = None,
    on_status: Callable[[DownloadInfo], None] | None = None,
) -> InstallResult:
    """只补齐 Playwright 驱动（约 40–52MB），不下载 Chromium 内核。

    切换到系统 Chrome/Edge 时如果没有驱动，Playwright 无法启动；由此入口
    在后台补齐，驱动就绪后所选系统浏览器即可生效。
    """
    if _driver_paths() is not None:
        return InstallResult(True, "Playwright 驱动已就绪")
    from app import playwright_runtime

    if on_progress is not None:
        on_progress("首次使用：正在下载 Playwright 驱动…")
    ok, message = playwright_runtime.download_runtime(
        on_progress=on_progress, on_status=on_status
    )
    if not ok:
        return InstallResult(False, message)
    if _driver_paths() is None:
        return InstallResult(False, "Playwright 驱动未就绪，请重试下载")
    return InstallResult(True, "Playwright 驱动已就绪")


def install_chromium(
    *,
    timeout: int | None = None,
    on_progress: Callable[[str], None] | None = None,
    on_status: Callable[[DownloadInfo], None] | None = None,
    force_bundled: bool = False,
) -> InstallResult:
    """下载并安装 Chromium 内核：默认国内镜像，失败回退官方源。

    供桌面启动器在后台线程调用；``on_progress`` 汇报单行状态文案，
    ``on_status`` 汇报结构化的下载源、百分比、已下载大小与实时速度。
    ``force_bundled=True`` 时忽略系统浏览器、强制下载独立 Chromium 内核
    （用于「管理内核」里的独立内核下载），并复核独立内核可执行文件确实存在。
    """

    def progress(text: str) -> None:
        if on_progress is not None:
            on_progress(text)

    from app.playwright_runtime import ensure_browsers_path

    ensure_browsers_path()
    paths = _driver_paths()
    if paths is None:
        driver = ensure_driver(on_progress=on_progress, on_status=on_status)
        if not driver.ok:
            return InstallResult(False, driver.message)
        paths = _driver_paths()
        if paths is None:
            return InstallResult(False, "Playwright 驱动未就绪，请重试下载内核")
    node, cli = paths

    # 精简方案：本机已有系统 Chrome/Edge 时直接复用它（Playwright 通过
    # channel 驱动），只需补齐上面的小型驱动，不再下载约 136~184MB 的
    # Chromium 内核。真正缺失浏览器时才进入下载流程。
    if not force_bundled:
        system_browser = _system_browser_target()
        if system_browser is not None:
            label = getattr(system_browser, "label", "系统浏览器")
            progress(f"已检测到系统浏览器（{label}），无需下载 Chromium 内核")
            return InstallResult(True, f"已检测到系统浏览器（{label}），无需下载 Chromium 内核")

    # 官方 CDN 下载 Chromium 在国内常需十几分钟甚至超时；镜像优先可把等待
    # 压到 30 秒左右，也避免官方源超时残留导致「下载完成但未检测到」。
    if timeout is not None:
        sources: tuple[tuple[bool, int, str], ...] = (
            (False, timeout, OFFICIAL_LABEL),
            (True, timeout, MIRROR_LABEL),
        )
    else:
        sources = (
            (True, MIRROR_TIMEOUT, MIRROR_LABEL),
            (False, OFFICIAL_TIMEOUT, OFFICIAL_LABEL),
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
                on_status=on_status,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            last_error = f"{label}下载失败：{exc}"
            continue
        if result.returncode == 0:
            if force_bundled:
                ready = _installed_chromium_executable() is not None
            else:
                ready = chromium_installed()
            if ready:
                return InstallResult(True, f"浏览器内核已安装（{label}）")
            executable = _chromium_executable()
            last_error = (
                "内核下载完成但未检测到 Chromium，请重试"
                f"（期望路径：{executable}）"
            )
            continue
        last_error = f"{label}下载失败：{_failure_detail(result)}"
    return InstallResult(False, last_error)


def install_bundled_chromium(
    *,
    timeout: int | None = None,
    on_progress: Callable[[str], None] | None = None,
    on_status: Callable[[DownloadInfo], None] | None = None,
) -> InstallResult:
    """强制下载独立 Chromium 内核（即使本机已有系统 Chrome/Edge）。"""
    return install_chromium(
        timeout=timeout,
        on_progress=on_progress,
        on_status=on_status,
        force_bundled=True,
    )


def browser_ready_text() -> str:
    """给启动器状态区显示的一句话。"""
    if not chromium_installed():
        return "浏览器内核未安装，请点击下载"
    if _installed_chromium_executable() is None:
        target = _system_browser_target()
        if target is not None:
            return f"浏览器内核已就绪（复用系统 {getattr(target, 'label', '浏览器')}，无需下载）"
    return "浏览器内核已安装"
