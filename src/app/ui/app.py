"""NiceGUI 应用入口：单页 + 四个标签页。

使用显式 @ui.page('/') 注册首页，避免 auto-index page 在 python -m 启动下的
root 回调未绑定问题（NiceGUI 4.x 要求 ui.run() 与页面定义在同一上下文）。
"""

from __future__ import annotations

import os

from nicegui import app, ui

from app.config import Settings, get_settings
from app.ui import navigation, services, theme
from app.ui.pages import (
    accounts_page,
    activities_page,
    dashboard_page,
    records_page,
    runner_page,
)

_BUILT = False


def _detect_container() -> bool:
    """粗判是否在容器内运行（用于登录方式提示）。"""
    if os.path.exists("/.dockerenv"):
        return True
    return bool(os.environ.get("DNF_IN_DOCKER"))


def _build_page(settings: Settings) -> None:
    """构建页面内容（每次客户端连接时回调）。"""
    theme.inject()
    dark = ui.dark_mode()

    with ui.header().classes("ah-header items-center justify-between px-6"):
        with ui.row().classes("items-center gap-3"):
            ui.icon("auto_awesome", size="28px").classes("text-white")
            with ui.column().classes("gap-0"):
                ui.label("DNF 蚊子腿助手").classes("ah-brand-title text-white")
                ui.label("每日奖励 · 一键领取 · 状态可视").classes("ah-brand-sub")
        with ui.row().classes("items-center gap-2"):
            ui.label(f"🌏 {settings.timezone}").classes("ah-header-chip")
            if _detect_container():
                ui.label("🐳 容器模式").classes("ah-header-chip")
            ui.button(
                icon="dark_mode", on_click=lambda: dark.toggle()
            ).props("flat dense round").tooltip("切换亮/暗主题")

    with ui.tabs().classes("ah-tabs w-full bg-transparent") as tabs:
        dashboard = ui.tab("活动看板", icon="space_dashboard")
        account_tab = ui.tab("账号凭证", icon="manage_accounts")
        runner = ui.tab("执行控制", icon="play_arrow")
        records = ui.tab("运行记录", icon="history")
        activities = ui.tab("活动配置", icon="tune")

    navigation.register(
        tabs,
        {
            "dashboard": dashboard,
            "accounts": account_tab,
            "runner": runner,
            "records": records,
            "activities": activities,
        },
    )

    with ui.tab_panels(tabs, value=dashboard).classes("w-full ah-page"):
        with ui.tab_panel(dashboard):
            dashboard_page.render(settings)
        with ui.tab_panel(account_tab):
            accounts_page.render(settings)
        with ui.tab_panel(runner):
            runner_page.render(settings)
        with ui.tab_panel(records):
            records_page.render(settings)
        with ui.tab_panel(activities):
            activities_page.render(settings)


def build(settings: Settings | None = None) -> None:
    """注册页面路由（幂等）。必须在 ui.run() 之前调用。"""
    global _BUILT
    if _BUILT:
        return
    settings = settings or services.bootstrap()

    @ui.page("/")
    def _index() -> None:
        _build_page(settings)

    @app.get("/health")
    def _health() -> dict[str, str]:
        return {"status": "ok"}

    _BUILT = True


def run(host: str = "0.0.0.0", port: int = 8080, *, show: bool = False) -> None:
    """启动 Web 服务。"""
    settings = get_settings()
    services.bootstrap(settings)
    build(settings)
    ui.run(
        host=host,
        port=port,
        title="DNF 蚊子腿助手",
        favicon="🐾",
        dark=None,
        show=show,
        reload=False,
        storage_secret=settings.secret_key,
    )
