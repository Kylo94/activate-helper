"""环境检测：给桌面启动器展示运行状态，全部为纯函数，便于测试。

检测项只回答"是什么状态"，不在这里做修复动作（下载/设置由各自服务负责）。
"""

from __future__ import annotations

import datetime as dt
import json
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
    client_hot_update_version: int = 0
    client_code_version: str = ""
    client_updated_at: str = ""
    activity_updated_at: str = ""
    system_browser: str = ""

    def lines(self) -> list[str]:
        """转成逐行文本，GUI 与 CLI 都能直接用。"""
        if self.service_port_free:
            port_line = f"服务端口：{self.service_port}（可用）"
        else:
            port_line = (
                f"服务端口：{self.service_port} 被占用，"
                f"启动时将自动改用 {self.service_port_suggested}"
            )
        version_line = f"应用版本：{self.app_version}"
        if self.client_hot_update_version > 0:
            extra = (
                f"（热更新 v{self.client_hot_update_version}"
                + (f" · 代码 {self.client_code_version}" if self.client_code_version else "")
                + "）"
            )
            version_line += extra
        return [
            f"运行形态：{'打包版' if self.frozen else '源码版'}",
            version_line,
            f"客户端最后更新：{_display_time(self.client_updated_at)}",
            f"活动最后更新：{_display_time(self.activity_updated_at)}",
            f"Python：{self.python_version}",
            f"操作系统：{self.platform}",
            f"数据目录：{self.data_dir}",
            f"数据库：{'已初始化' if self.database_exists else '未初始化'}",
            f"加密密钥：{'已就绪' if self.secret_key_exists else '首次启动自动生成'}",
            f"浏览器内核：{_browser_status_text(self.browser_installed, self.system_browser)}",
            f"浏览器路径：{self.browser_path or '—'}",
            port_line,
        ]


def _browser_status_text(installed: bool, system_browser: str) -> str:
    """浏览器内核状态文案：系统浏览器缺驱动时也要点明只差驱动。"""
    if installed:
        return "已安装"
    if system_browser:
        return (
            f"未安装（已检测到系统 {system_browser}，仅缺 Playwright 驱动；"
            "在「管理内核」页点「安装驱动」补齐，无需下载 Chromium）"
        )
    return "未安装（可选下载）"


def _display_time(raw: str) -> str:
    """把 ISO UTC 时间戳转成用户本地时间；缺失或非法显示「—」。"""
    if not raw:
        return "—"
    try:
        parsed = dt.datetime.fromisoformat(raw)
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone()
        return parsed.strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return "—"


def _update_timestamps() -> tuple[int, str, str, str]:
    """读取客户端热更新与活动包的最近同步时间；任一异常都降级为空。"""
    hot_version = 0
    client_code = ""
    client_at = ""
    activity_at = ""
    try:
        from app import app_update

        info = app_update.local_info()
        hot_version = int(info.get("version", 0) or 0)
        client_code = str(info.get("client_version") or "")
        client_at = str(info.get("synced_at") or "")
    except Exception:  # noqa: BLE001 - 环境检测不因读取失败而中断
        pass
    try:
        from app.activities import remote

        meta = remote.cache_dir() / "paid_meta.json"
        data = json.loads(meta.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            activity_at = str(data.get("synced_at") or "")
    except Exception:  # noqa: BLE001
        pass
    return hot_version, client_code, client_at, activity_at


def _app_version() -> str:
    """优先读打包后的常量，回退 pyproject（源码版）。"""
    try:
        from app.core.constants import APP_VERSION

        return APP_VERSION
    except ImportError:
        return ""


def _chromium_executable() -> Path | None:
    """返回本机可用浏览器路径（Chromium 或系统 Chrome/Edge）；不可用时返回 None。

    只有系统 Chrome/Edge、但 Playwright 驱动还没下载时不能算已安装：驱动未就绪
    时根本拉不起浏览器，Web 端扫码仍会提示缺内核。这里与
    ``browser_manager.chromium_installed()`` 保持同一口径，避免出现
    「启动器显示已安装、Web 却弹未安装」的矛盾。

    不启动 sync_playwright（在 asyncio 事件循环中调用会报错），只读文件系统
    与驱动元数据。
    """
    try:
        from app.desktop import browser_manager

        if not browser_manager.chromium_installed():
            return None
        found = browser_manager._installed_chromium_executable()
    except Exception:  # noqa: BLE001 - 环境检测不因探测失败而中断
        return None
    if found is not None and found.is_file():
        return found
    try:
        from app.sessions.browser import detect_system_browser

        target = detect_system_browser()
    except Exception:  # noqa: BLE001 - 环境检测不因探测失败而中断
        target = None
    if target is None:
        return None
    return Path(target.executable_path) if target.executable_path else Path(target.label)


def _system_browser_name() -> str:
    """启动器文案用：本机可复用的系统浏览器名称（缺驱动时给出明确下一步）。"""
    try:
        from app.desktop import browser_manager

        return browser_manager.system_browser_label()
    except Exception:  # noqa: BLE001
        return ""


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
    hot_version, client_code, client_at, activity_at = _update_timestamps()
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
        client_hot_update_version=hot_version,
        client_code_version=client_code,
        client_updated_at=client_at,
        activity_updated_at=activity_at,
        system_browser=_system_browser_name(),
    )
