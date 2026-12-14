"""NiceGUI 应用入口：单页 + 五个标签页。

页面：工作台（看板+执行）、账号、活动设置、授权与更新、运行记录。
顶部只放只读的账号健康状态灯（点击跳到工作台登录态总览），不再有全局
账号切换器——执行账号范围由工作台的多选决定，配置账号由各页内部选择。
"""

from __future__ import annotations

import logging
import os

from nicegui import app, ui

from app.config import Settings, get_settings
from app.ui import navigation, services, share_relay, state, theme
from app.ui.pages import (
    accounts_page,
    activities_page,
    dashboard_page,
    license_page,
    records_page,
)

logger = logging.getLogger(__name__)

_BUILT = False


def _detect_container() -> bool:
    """粗判是否在容器内运行（用于登录方式提示）。"""
    if os.path.exists("/.dockerenv"):
        return True
    return bool(os.environ.get("DNF_IN_DOCKER"))


def _favicon() -> str:
    """返回图标文件路径；缺失时回退到爪印 emoji。"""
    from app.paths import resource_root

    icon = resource_root() / "app" / "assets" / "icon.png"
    return str(icon) if icon.is_file() else "🐾"


def _build_page(settings: Settings) -> None:
    """构建页面内容（每次客户端连接时回调）。"""
    # 同一 client 重建页面时先清掉上一轮订阅，避免旧控件回调残留
    state.reset_client_subscriptions()
    theme.inject()
    dark = ui.dark_mode()
    health_chip: ui.button | None = None

    with ui.header().classes("ah-header px-6 py-2"):
        with ui.column().classes("w-full gap-1"):
            with ui.row().classes("w-full items-center justify-between"):
                with ui.row().classes("items-center gap-3"):
                    ui.icon("auto_awesome", size="28px").classes("text-white")
                    with ui.column().classes("gap-0"):
                        ui.label("DNF 蚊子腿助手").classes("ah-brand-title text-white")
                        ui.label("每日奖励 · 一键领取 · 状态可视").classes("ah-brand-sub")
                with ui.row().classes("items-center gap-2"):
                    health_chip = ui.button(
                        on_click=lambda: navigation.go("workbench")
                    ).classes("ah-header-chip ah-header-health").props("flat dense")
                    ui.label(f"🌏 {settings.timezone}").classes("ah-header-chip")
                    if _detect_container():
                        ui.label("🐳 容器模式").classes("ah-header-chip")
                    ui.button(
                        icon="dark_mode", on_click=lambda: dark.toggle()
                    ).props("flat dense round").tooltip("切换亮/暗主题")
            # 页签放进固定 header：页面上下滚动时导航始终可见
            with ui.tabs().classes("ah-tabs w-full bg-transparent") as tabs:
                workbench = ui.tab("工作台", icon="space_dashboard")
                accounts = ui.tab("账号", icon="manage_accounts")
                activities = ui.tab("活动设置", icon="tune")
                license_tab = ui.tab("授权与更新", icon="verified_user")
                records = ui.tab("运行记录", icon="history")

    def refresh_health_chip() -> None:
        """只读状态灯：展示多账号登录态概览，点进去看明细（不做账号切换）。"""
        if health_chip is None:
            return
        from app.ui import session_check_card

        healths, checked_at = session_check_card.load_cached_healths()
        if not healths:
            health_chip.text = "账号健康 · 未检测"
            health_chip.tooltip("点击到工作台做一次登录态检测")
            return
        attention = sum(1 for h in healths if h.needs_attention)
        health_chip.text = (
            f"账号健康 · {len(healths)} 正常" if attention == 0
            else f"账号健康 · {attention} 待处理"
        )
        health_chip.tooltip(
            f"{len(healths)} 个账号 · {attention} 个待处理"
            + (f"（{checked_at} 检测）" if checked_at else "")
            + "\n点击到工作台查看登录态总览"
        )

    state.subscribe(refresh_health_chip)
    refresh_health_chip()

    navigation.register(
        tabs,
        {
            "workbench": workbench,
            "dashboard": workbench,  # 兼容旧调用
            "runner": workbench,
            "accounts": accounts,
            "activities": activities,
            "license": license_tab,
            "records": records,
        },
    )

    with ui.tab_panels(tabs, value=workbench).classes("w-full ah-page"):
        with ui.tab_panel(workbench):
            dashboard_page.render(settings)
        with ui.tab_panel(accounts):
            accounts_page.render(settings)
        with ui.tab_panel(activities):
            activities_page.render(settings)
        with ui.tab_panel(license_tab):
            license_page.render(settings)
        with ui.tab_panel(records):
            records_page.render(settings)


def build(settings: Settings | None = None) -> None:
    """注册页面路由（幂等）。必须在 ui.run() 之前调用。"""
    global _BUILT
    if _BUILT:
        return
    settings = settings or services.bootstrap()

    # 启动时恢复已缓存的收费活动（不依赖 license——使用权与拉取权分离）。
    from app.activities import remote

    remote.register_cached_activities()
    if settings.license_sync_on_start:
        try:
            result = remote.sync_on_start(settings, timeout=3.0)
            if result.updated:
                logger.info(
                    "启动自动同步收费活动：版本 %s，%s 个文件", result.version, result.files
                )
        except Exception as exc:  # noqa: BLE001 - 同步失败不影响 UI 启动
            logger.warning("启动自动同步收费活动失败：%s", exc)

    @ui.page("/")
    def _index() -> None:
        _build_page(settings)

    @app.get("/health")
    def _health() -> dict[str, str]:
        return {"status": "ok"}

    share_relay.register_routes(settings)

    _BUILT = True


def run(host: str = "0.0.0.0", port: int = 8080, *, show: bool = False) -> int:
    """启动 Web 服务，返回实际监听端口。

    端口被占用时自动向上寻找空闲端口（默认从传入端口起最多试 100 个），
    避免桌面版双击启动时因端口冲突失败。返回实际端口供调用方打印地址。
    """
    from app.desktop.environment import find_available_port

    settings = get_settings()
    services.bootstrap(settings)
    actual_port = find_available_port(port, host)
    share_relay.configure(host, actual_port)
    build(settings)
    print(f"Web UI 已启动：http://{host}:{actual_port}", flush=True)
    ui.run(
        host=host,
        port=actual_port,
        title="DNF 蚊子腿助手",
        favicon=_favicon(),
        dark=None,
        show=show,
        reload=False,
        storage_secret=settings.secret_key,
    )
    return actual_port
