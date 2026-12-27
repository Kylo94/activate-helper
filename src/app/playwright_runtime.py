"""打包版按需补齐 Playwright 驱动（Python 包 + greenlet + node + cli.js，不含 Chromium）。

精简版 exe 为控制体积与启动速度不内置 playwright 及其 140MB 的 node 驱动
（见 ``packaging/dnf-helper.spec`` 的 ``excludes``）。用户点「下载内核」时
从这里免费拉取对应平台的运行时解包，落到用户目录
``~/.dnf-helper/playwright-runtime/<version>/`` 并插入 ``sys.path``。
同步 API 依赖的 greenlet 扩展也随运行时一并下发（CI 打包不安装 qr 依赖，
exe 内不含 greenlet）。之后 ``import playwright`` / ``sync_playwright()`` 与源码版
完全一致，再由 ``browser_manager`` 调 ``node cli.js install chromium`` 下载浏览器内核。

服务端接口 ``GET /api/v1/playwright-runtime`` 免费开放，与活动包授权无关。
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import sys
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

from app.download_progress import DownloadInfo, SpeedMeter

# 与服务端 client_runtime/<version>/<platform>.zip 保持一致。
RUNTIME_VERSION = "1.65.3"

ALLOWED_PLATFORMS = frozenset(
    {
        "darwin-arm64",
        "darwin-x64",
        "win-amd64",
        "win32",
        "win-arm64",
        "linux-x64",
        "linux-arm64",
    }
)


def platform_key() -> str:
    """把当前系统/架构映射为服务端 runtime 包平台名。"""
    system = platform.system().lower()
    machine = platform.machine().lower()
    if system == "darwin":
        return "darwin-arm64" if machine == "arm64" else "darwin-x64"
    if system == "windows":
        if machine in ("amd64", "x86_64"):
            return "win-amd64"
        if machine in ("arm64", "aarch64"):
            return "win-arm64"
        return "win32"
    if machine in ("x86_64", "amd64"):
        return "linux-x64"
    return "linux-arm64"


def runtime_dir(version: str = RUNTIME_VERSION) -> Path:
    """运行时解包目录；源码版也落在用户目录，避免污染 checkout。"""
    from app.paths import user_data_dir

    return user_data_dir() / "playwright-runtime" / version


def browsers_dir(version: str = RUNTIME_VERSION) -> Path:
    """旧版 ``PLAYWRIGHT_BROWSERS_PATH=0`` 对应的浏览器目录（仅兼容迁移用）。

    冻结版 Python 启动 playwright 驱动时会注入 ``PLAYWRIGHT_BROWSERS_PATH=0``，
    旧版把内核下载到这里，容易出现「内核下载完成但未检测到 Chromium」。
    现在统一改到 :func:`browsers_cache_dir`（用户数据目录 ``browsers/``），
    该目录仅用于迁移已有内核。
    """
    return runtime_dir(version) / "playwright" / "driver" / "package" / ".local-browsers"


def browsers_cache_dir() -> Path:
    """浏览器内核统一缓存目录：用户数据目录下的 ``browsers/``。

    不再放在启动器（exe）同级目录，避免在安装目录生成无用的 ``browsers/``
    （打包版允许只读安装，且内置浏览器现在优先复用系统 Edge / Chrome）。
    目录只在真正下载内核时才按需创建。
    """
    from app.paths import user_data_dir

    return user_data_dir() / "browsers"


def _legacy_exe_browsers_dir() -> Path | None:
    """旧版放在启动器（exe）同级的 ``browsers/``，仅用于兼容迁移，绝不创建。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "browsers"
    return None


def _has_browser_dirs(root: Path) -> bool:
    """目录里是否已有 Chromium 内核（不依赖驱动，只看目录形态）。"""
    prefixes = ("chromium-", "chromium_headless_shell-", "ffmpeg-")
    try:
        return any(
            entry.is_dir() and entry.name.startswith(prefixes) for entry in root.iterdir()
        )
    except OSError:
        return False


def _migrate_browsers(legacy: Path, target: Path) -> None:
    """把旧目录里的内核迁到 ``browsers/``，失败则忽略（继续用旧目录）。

    仅在旧目录确实已有内核时调用；不存在的目标目录此时才会被创建。
    """
    try:
        target.mkdir(parents=True, exist_ok=True)
        for entry in legacy.iterdir():
            destination = target / entry.name
            if destination.exists():
                continue
            try:
                shutil.move(str(entry), str(destination))
            except OSError:
                pass
    except OSError:
        pass


def _cleanup_legacy_exe_browsers(primary: Path) -> None:
    """迁移旧版 exe 同级 ``browsers/`` 中已有内核；空目录顺手移除，绝不创建。"""
    legacy = _legacy_exe_browsers_dir()
    if legacy is None or not legacy.is_dir():
        return
    if _has_browser_dirs(legacy):
        _migrate_browsers(legacy, primary)
    try:
        legacy.rmdir()  # 仅空目录会成功；残留内容保持不动
    except OSError:
        pass


def ensure_browsers_path(version: str = RUNTIME_VERSION) -> Path | None:
    """统一 Playwright CLI 与 Python 驱动使用的浏览器缓存目录（不创建目录）。

    规则：
    - 已显式设置 ``PLAYWRIGHT_BROWSERS_PATH``（非 "0"）时沿用该目录；
    - 冻结版或 ``PLAYWRIGHT_BROWSERS_PATH=0``（旧版注入值）统一指向用户数据
      目录下的 ``browsers/``；
    - 源码版未设置时返回 ``None``，沿用 Playwright 默认缓存。

    启动时只解析路径、不创建目录：没有系统浏览器且用户点击下载内核时，
    才由 ``browser_manager`` 按需创建。旧版 ``.local-browsers`` 或 exe 同级
    ``browsers/`` 已有内核时自动迁移到新目录，免去重复下载。
    """
    existing = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if existing and existing != "0":
        legacy = _legacy_exe_browsers_dir()
        # 旧版入口脚本会把 exe 同级 browsers/ 写入环境变量；识别后改走数据目录，
        # 避免旧目录继续被沿用。其余显式设置仍以用户指定为准。
        if legacy is None or os.path.normcase(str(Path(existing).resolve())) != os.path.normcase(
            str(legacy.resolve())
        ):
            return Path(existing)
        existing = "0"
    if existing == "0" or getattr(sys, "frozen", False):
        primary = browsers_cache_dir()
        legacy = browsers_dir(version)
        if not _has_browser_dirs(primary) and _has_browser_dirs(legacy):
            _migrate_browsers(legacy, primary)
        _cleanup_legacy_exe_browsers(primary)
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(primary)
        return primary
    return None


def _runtime_greenlet_present(root: Path) -> bool:
    """运行时目录里是否自带可用的 greenlet 编译扩展（同步 API 必需）。"""
    pkg = root / "greenlet"
    if not (pkg / "__init__.py").is_file():
        return False
    return any(pkg.glob("_greenlet*.so")) or any(pkg.glob("_greenlet*.pyd"))


def _greenlet_ok(root: Path) -> bool:
    """判断 greenlet 是否可用：优先看运行时目录，其次看宿主环境自带。"""
    if _runtime_greenlet_present(root):
        return True
    try:
        import greenlet  # type: ignore[import-untyped]
    except ImportError:
        return False
    return hasattr(greenlet, "getcurrent")


def _driver_ok(root: Path) -> bool:
    driver = root / "playwright" / "driver"
    node = driver / ("node.exe" if os.name == "nt" else "node")
    cli = driver / "package" / "cli.js"
    init = root / "playwright" / "__init__.py"
    if not (node.is_file() and cli.is_file() and init.is_file()):
        return False
    # playwright.sync_api 依赖 greenlet；精简版 exe 与早期运行时包都不带它，
    # 缺失时会在点击登录后才报 "No module named 'greenlet'"，这里提前判定为不可用。
    return _greenlet_ok(root)


def ensure_importable(version: str = RUNTIME_VERSION) -> bool:
    """已下载过运行时就把它插到 sys.path 最前面；无网络、无副作用。

    放在 ``app/__init__.py`` 调用：任何 ``import app.*`` 都会先执行，因此
    ``sessions/browser.py`` / ``desktop/environment.py`` / ``browser_manager.py``
    里的 ``from playwright.sync_api import ...`` 都能命中用户目录的运行时。
    """
    ensure_browsers_path(version)
    root = runtime_dir(version)
    if not _driver_ok(root):
        return False
    text = str(root)
    if text not in sys.path:
        sys.path.insert(0, text)
    return True


def _safe_extract(archive: zipfile.ZipFile, target: Path) -> None:
    """解包 ``playwright/`` 与 ``greenlet/`` 运行时文件，拒绝路径穿越与符号链接。

    greenlet 只取顶层运行时文件（``__init__.py`` 与 ``_greenlet*`` 编译扩展），
    跳过轮子里的 tests/ 与 C++ 源码，避免无谓占用空间。
    """
    allowed_greenlet_suffixes = (".py", ".so", ".pyd", ".dll", ".dylib")
    for info in archive.infolist():
        name = info.filename.replace("\\", "/")
        parts = name.split("/")
        if ".." in parts:
            continue
        if name.startswith("playwright/"):
            pass
        elif name.startswith("greenlet/"):
            if len(parts) != 2 or not parts[1].endswith(allowed_greenlet_suffixes):
                continue
        else:
            continue
        if (info.external_attr >> 16) & 0o170000 == 0o120000:  # symlink
            continue
        dest = target / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        if info.is_dir():
            continue
        with archive.open(info) as src, dest.open("wb") as out:
            shutil.copyfileobj(src, out)


def download_runtime(
    settings: Any = None,
    *,
    version: str = RUNTIME_VERSION,
    plat: str | None = None,
    timeout: float = 180.0,
    on_progress: Callable[[str], None] | None = None,
    on_status: Callable[[DownloadInfo], None] | None = None,
) -> tuple[bool, str]:
    """下载并原子安装 Playwright 运行时；返回 (ok, message)。"""
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    if plat is None:
        plat = platform_key()
    if plat not in ALLOWED_PLATFORMS or not re.fullmatch(r"\d+(?:\.\d+){1,3}", version):
        return False, f"不支持的运行时平台或版本：{plat}/{version}"

    def progress(text: str) -> None:
        if on_progress is not None:
            on_progress(text)

    try:
        from app import license as license_mod

        base_url = license_mod._server_url(settings).rstrip("/")
    except (ImportError, ValueError) as exc:
        return False, f"未配置授权服务器：{exc}"

    url = f"{base_url}/api/v1/playwright-runtime"
    source = f"授权服务器（{urlparse(base_url).netloc}）"
    stage_label = "Playwright 驱动"
    meter = SpeedMeter()

    def emit(info: DownloadInfo) -> None:
        progress(info.format())
        if on_status is not None:
            on_status(info)

    emit(DownloadInfo(source=source, stage=stage_label))
    tmp_parent = runtime_dir(version).parent
    tmp_parent.mkdir(parents=True, exist_ok=True)
    zip_path = tmp_parent / f".playwright-runtime-{plat}-{os.getpid()}.zip"
    stage = tmp_parent / f".playwright-runtime-stage-{os.getpid()}"
    try:
        try:
            with requests.get(
                url,
                params={"platform": plat, "version": version},
                stream=True,
                timeout=timeout,
            ) as resp:
                if resp.status_code != 200:
                    detail = ""
                    try:
                        detail = str(resp.json().get("detail", ""))
                    except ValueError:
                        detail = resp.text[:120]
                    return False, f"服务端返回 {resp.status_code}：{detail}"
                total = 0
                try:
                    size = int(resp.headers.get("Content-Length") or 0)
                except ValueError:
                    size = 0
                with zip_path.open("wb") as out:
                    for chunk in resp.iter_content(chunk_size=1024 * 256):
                        if chunk:
                            out.write(chunk)
                            total += len(chunk)
                            emit(
                                DownloadInfo(
                                    source=source,
                                    stage=stage_label,
                                    downloaded=total,
                                    total=size,
                                    speed_bps=meter.update(total),
                                )
                            )
        except requests.RequestException as exc:
            return False, f"下载 Playwright 驱动失败：{exc}"

        emit(DownloadInfo(source=source, stage=stage_label, state="extracting"))
        try:
            with zipfile.ZipFile(zip_path) as archive:
                if archive.testzip() is not None:
                    return False, "Playwright 驱动包损坏，请重试"
                if stage.exists():
                    shutil.rmtree(stage)
                stage.mkdir(parents=True)
                _safe_extract(archive, stage)
        except (zipfile.BadZipFile, OSError) as exc:
            return False, f"解压 Playwright 驱动失败：{exc}"

        node = stage / "playwright" / "driver" / ("node.exe" if os.name == "nt" else "node")
        if node.is_file():
            node.chmod(node.stat().st_mode | 0o755)
        for ext in (stage / "greenlet").glob("*.so"):
            ext.chmod(ext.stat().st_mode | 0o755)
        if not _driver_ok(stage):
            return False, "Playwright 驱动包内容不完整"

        target = runtime_dir(version)
        if target.exists():
            shutil.rmtree(target)
        os.replace(stage, target)
        ensure_importable(version)
        emit(DownloadInfo(source=source, stage=stage_label, state="done", downloaded=1, total=1))
        return True, "Playwright 驱动已就绪"
    finally:
        zip_path.unlink(missing_ok=True)
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
