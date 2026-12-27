"""运行诊断：CLI ``doctor`` 与 Web UI「维护 / 关于」共用的只读采集。

无启动器环境（源码运行、Docker、Linux 无桌面）没有桌面端的「环境检测」页，
这里把版本、数据目录、数据库、浏览器内核、授权、定时任务、开机自启、
活动包与热更新状态收敛成一组结构化条目，CLI 直接逐行打印，Web UI 取其中
几项展示；全部只读探测，异常降级为提示文本，不修改任何配置。
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass

from app import app_update
from app.activities import remote
from app.activities.registry import all_activities
from app.config import Settings
from app.core.constants import APP_VERSION
from app.desktop import data_manager, license_view, system_tasks
from app.desktop.environment import detect_environment
from app.paths import is_frozen


@dataclass(frozen=True)
class DiagnosticItem:
    """一条诊断结果：``key`` 供 UI 定位，``label/value`` 展示，``hint`` 是下一步建议。"""

    key: str
    label: str
    value: str
    hint: str = ""

    def line(self) -> str:
        return f"{self.label}：{self.value}" + (f"（{self.hint}）" if self.hint else "")


@dataclass(frozen=True)
class DiagnosticReport:
    """只读诊断报告。"""

    items: tuple[DiagnosticItem, ...]

    def get(self, key: str) -> DiagnosticItem | None:
        for item in self.items:
            if item.key == key:
                return item
        return None

    def value(self, key: str, default: str = "") -> str:
        item = self.get(key)
        return item.value if item is not None else default

    def hint(self, key: str, default: str = "") -> str:
        item = self.get(key)
        return item.hint if item is not None else default

    def lines(self) -> list[str]:
        return [item.line() for item in self.items]


def in_container() -> bool:
    """粗判是否运行在容器内（与 Web UI 的容器模式提示同一口径）。"""
    return os.path.exists("/.dockerenv") or bool(os.environ.get("DNF_IN_DOCKER"))


def runtime_label() -> str:
    """当前运行形态：打包版 / 容器（Docker）/ 源码版。"""
    if is_frozen():
        return "打包版"
    if in_container():
        return "容器（Docker）"
    return "源码版"


def boot_supported_for_hot_update() -> bool:
    """当前进程是否经启动引导器运行（客户端热更新覆盖层能生效）。"""
    try:
        return bool(app_update.boot_supported())
    except Exception:  # noqa: BLE001
        return False


def data_dir_source() -> str:
    """数据目录的来源，便于排查「设置不生效 / 数据好像丢失」。"""
    if os.environ.get("DNF_USER_DATA_DIR", "").strip():
        return "来自环境变量 DNF_USER_DATA_DIR"
    try:
        if data_manager.configured_data_dir() is not None:
            return "来自 launcher-prefs.json 的 data_dir 偏好"
    except Exception:  # noqa: BLE001 - 偏好文件损坏时按默认目录说明
        pass
    return "默认目录"


def _redact_database_url(url: str) -> str:
    """非 SQLite 连接串隐去密码，避免诊断输出泄露凭据。"""
    if "://" not in url or "@" not in url:
        return url
    scheme, _, rest = url.partition("://")
    creds, _, host = rest.rpartition("@")
    if ":" in creds:
        user, _, _password = creds.partition(":")
        return f"{scheme}://{user}:***@{host}"
    return url


def _database_item(settings: Settings) -> DiagnosticItem:
    url = settings.database_url
    prefix = "sqlite:///"
    if url.startswith(prefix):
        raw = url[len(prefix) :]
        if raw == ":memory:":
            return DiagnosticItem("database", "数据库", "sqlite（内存）", "进程退出即清除")
        path = raw
        try:
            exists = os.path.isfile(path)
        except OSError:
            exists = False
        hint = "已初始化" if exists else "尚未初始化（首次启动自动创建）"
        return DiagnosticItem("database", "数据库", path, hint)
    return DiagnosticItem("database", "数据库", _redact_database_url(url))


def _browser_item(env: object) -> DiagnosticItem:
    installed = bool(getattr(env, "browser_installed", False))
    system_browser = str(getattr(env, "system_browser", "") or "")
    browser_path = str(getattr(env, "browser_path", "") or "")
    if installed:
        return DiagnosticItem(
            "browser",
            "浏览器内核",
            "已安装",
            browser_path or "可扫码 / 网页登录",
        )
    if system_browser:
        return DiagnosticItem(
            "browser",
            "浏览器内核",
            f"未安装（检测到系统 {system_browser}，仅缺 Playwright 驱动）",
            "执行 browser-kernel --install 补齐驱动即可，无需下载 Chromium 内核",
        )
    return DiagnosticItem(
        "browser",
        "浏览器内核",
        "未安装",
        "纯 HTTP 扫码无需内核；需要浏览器登录时执行 browser-kernel --install",
    )


def _license_item(settings: Settings) -> DiagnosticItem:
    try:
        state = license_view.license_state(settings)
    except Exception as exc:  # noqa: BLE001 - 授权探测失败不拖垮诊断
        return DiagnosticItem("license", "本机授权", "查询失败", str(exc))
    if state.valid:
        text = state.status_text.replace("✅ ", "").strip()
        return DiagnosticItem("license", "本机授权", text)
    return DiagnosticItem(
        "license",
        "本机授权",
        state.status_text,
        "CLI 执行 license-activate --code DH-XXXX 或 Web UI 右上角「维护」激活",
    )


def _schedule_item() -> DiagnosticItem:
    try:
        info = system_tasks.schedule_info()
    except Exception as exc:  # noqa: BLE001 - 系统命令异常时仍输出可读结果
        return DiagnosticItem("schedule", "定时领取", "查询失败", str(exc))
    if info.enabled:
        when = f"每天 {info.time_text}" if info.time_text else info.detail or "已设置"
        return DiagnosticItem("schedule", "定时领取", f"已开启（{when}）")
    return DiagnosticItem(
        "schedule",
        "定时领取",
        "未设置",
        "可用 schedule set --time 08:00 设置，或用系统 cron / docker-compose.cron.yml",
    )


def _autostart_item() -> DiagnosticItem:
    try:
        enabled = system_tasks.autostart_enabled()
    except Exception as exc:  # noqa: BLE001
        return DiagnosticItem("autostart", "开机自启", "查询失败", str(exc))
    hint = ""
    if not enabled and sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        hint = "无桌面 Linux 建议用 systemd unit 或 @reboot cron（见 docs/scheduling.md）"
    return DiagnosticItem(
        "autostart", "开机自启", "已开启" if enabled else "未开启", hint
    )


def _activities_item(settings: Settings) -> DiagnosticItem:
    try:
        classes = all_activities()
        available = sum(1 for cls in classes if cls.is_available())
    except Exception as exc:  # noqa: BLE001
        return DiagnosticItem("activities", "活动", "读取失败", str(exc))
    try:
        version = remote.local_version(settings)
    except Exception:  # noqa: BLE001
        version = 0
    hint = f"服务端活动包 v{version}" if version > 0 else "尚未同步服务端活动包"
    return DiagnosticItem("activities", "活动", f"可用 {available} / 共 {len(classes)}", hint)


def _update_item() -> DiagnosticItem:
    try:
        text = app_update.status_text()
        hint = "" if app_update.boot_supported() else "当前运行方式不加载热更新覆盖层"
    except Exception as exc:  # noqa: BLE001
        text, hint = "查询失败", str(exc)
    return DiagnosticItem("update", "客户端热更新", text, hint)


def collect_diagnostics(settings: Settings) -> DiagnosticReport:
    """采集全部只读诊断项（顺序即 CLI/UI 展示顺序）。"""
    env = detect_environment()
    version_value = str(getattr(env, "app_version", "") or APP_VERSION) + f"（{runtime_label()}）"
    version_hint = (
        f"Python {getattr(env, 'python_version', sys.version.split()[0])} · {sys.platform}"
    )
    port_free = bool(getattr(env, "service_port_free", True))
    port = int(getattr(env, "service_port", 8080))
    if port_free:
        port_item = DiagnosticItem("port", "服务端口", f"{port} 可用")
    else:
        suggested = getattr(env, "service_port_suggested", port)
        port_item = DiagnosticItem(
            "port", "服务端口", f"{port} 被占用", f"启动 Web UI 时自动改用 {suggested}"
        )
    items = (
        DiagnosticItem("version", "应用版本", version_value, version_hint),
        DiagnosticItem(
            "data_dir", "数据目录", str(getattr(env, "data_dir", "")), data_dir_source()
        ),
        _database_item(settings),
        _browser_item(env),
        _license_item(settings),
        _update_item(),
        _schedule_item(),
        _autostart_item(),
        _activities_item(settings),
        port_item,
    )
    return DiagnosticReport(items)
