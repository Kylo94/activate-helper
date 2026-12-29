"""NiceGUI 应用入口：单页 + 四个业务标签页。

页面：工作台、账号、运行记录、活动脚本（定义编辑与单步调试）。
客户端更新/重启、活动包更新、激活码与授权状态的主入口是桌面启动器；
Web 页面为无启动器环境保留右上角「维护」弹窗作为显式入口（不自动弹提示），
只专注业务操作。顶部显示当前北京时间与夜间模式开关；不再有全局账号切换器——
参与执行的账号由工作台「操作区」账号卡片内的勾选决定，配置账号由各页内部选择。
"""

from __future__ import annotations

import asyncio
import os
from datetime import datetime, timedelta, timezone

from nicegui import app, ui

from app.config import Settings, get_settings
from app.ui import maintenance_dialog, navigation, services, share_relay, state, theme, web_auth
from app.ui.pages import (
    accounts_page,
    activities_page,
    dashboard_page,
    kernel_page,
    onboarding_page,
    records_page,
)

_BUILT = False
_BEIJING_TZ = timezone(timedelta(hours=8))


def beijing_time_text() -> str:
    """右上角实时北京时间。"""
    return datetime.now(_BEIJING_TZ).strftime("%H:%M:%S")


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
    """构建页面内容（每次客户端连接时回调）。

    首次使用流程：先弹使用须知；同意后若还没有任何账号，页面只展示
    「添加账号」（仅填备注称呼），创建后自动跳到账号页签并给出扫码引导。
    """
    # 同一 client 重建页面时先清掉上一轮订阅，避免旧控件回调残留
    state.reset_client_subscriptions()
    theme.inject()
    # 颜色主题从本地偏好恢复（跨启动/刷新记忆），并覆盖须知/首次引导等所有页面
    dark = ui.dark_mode(theme.theme_is_dark())

    from app.ui import usage_notice

    if not usage_notice.has_agreed():
        # 同意后刷新页面，按「是否有账号」进入首次添加账号页或主页面
        usage_notice.render_gate(on_accepted=lambda: ui.navigate.reload())
        return
    if onboarding_page.needs_onboarding():
        onboarding_page.render(settings)
        return
    _build_main_page(settings, dark)


def _set_night_mode(dark: ui.dark_mode, enabled: bool) -> None:
    """根据夜间模式开关同步亮/暗主题并持久化。"""
    if bool(dark.value) != enabled:
        dark.toggle()
    theme.save_dark(enabled)


def _build_main_page(settings: Settings, dark: ui.dark_mode | None = None) -> None:
    """正常业务主页面：四个页签（工作台 / 账号 / 运行记录 / 活动脚本）。"""
    if dark is None:
        dark = ui.dark_mode(theme.theme_is_dark())
    initial_tab = onboarding_page.consume_pending_tab()

    with ui.header().classes("ah-header px-6 py-2"):
        with ui.column().classes("w-full gap-1"):
            with ui.row().classes("w-full items-center justify-between"):
                with ui.row().classes("items-center gap-3 no-wrap"):
                    with ui.element("div").classes("ah-brand-mark"):
                        ui.icon("auto_awesome", size="21px").classes("text-white")
                    with ui.column().classes("gap-0"):
                        ui.label("阿拉德小管家").classes("ah-brand-title text-white")
                        ui.label("每日奖励 · 一键领取 · 状态可视").classes("ah-brand-sub")
                with ui.row().classes("items-center gap-2 no-wrap"):
                    if _detect_container():
                        ui.label("🐳 容器模式").classes("ah-header-chip")
                    clock = ui.label(beijing_time_text()).classes(
                        "ah-header-chip ah-header-clock"
                    ).tooltip("当前北京时间")
                    ui.timer(1.0, lambda: clock.set_text(beijing_time_text()))
                    ui.button(
                        icon="dns",
                        on_click=lambda: kernel_page.open_kernel_dialog(settings),
                    ).props("flat dense round").tooltip("管理内核（切换系统浏览器 / 下载独立内核）")
                    ui.button(
                        "维护",
                        icon="build_circle",
                        on_click=lambda: maintenance_dialog.open_maintenance_dialog(settings),
                    ).classes("ah-header-chip ah-header-health").props(
                        "flat dense no-caps"
                    ).tooltip("版本、授权、更新、内核与数据目录")
                    with ui.row().classes("items-center gap-1 no-wrap"):
                        ui.icon("dark_mode", size="18px").classes("text-white")
                        ui.switch(
                            value=theme.theme_is_dark(),
                            on_change=lambda e: _set_night_mode(dark, bool(e.value)),
                        ).props("dense color=white").tooltip("夜间模式")
            # 页签放进固定 header：页面上下滚动时导航始终可见
            with ui.tabs().classes("ah-tabs w-full bg-transparent") as tabs:
                workbench = ui.tab("工作台", icon="space_dashboard")
                accounts = ui.tab("账号", icon="manage_accounts")
                records = ui.tab("运行记录", icon="history")
                # 活动定义 JSON 编辑器 + 单步调试属进阶用途，命名「活动脚本」并放在末位，
                # 避免与工作台卡片上的「设置」（活动专属参数）混淆。
                activities = ui.tab("活动脚本", icon="code")

    navigation.register(
        tabs,
        {
            "workbench": workbench,
            "dashboard": workbench,  # 兼容旧调用
            "runner": workbench,
            "accounts": accounts,
            "activities": activities,
            "records": records,
        },
    )

    # panel 声明顺序必须与顶部 tabs 完全一致：Quasar 按 panel 索引方向决定
    # slide-left / slide-right 动画；若「活动脚本」排在「运行记录」前面，
    # 从运行记录切到活动脚本时动画就会左右颠倒。
    with ui.tab_panels(
        tabs, value=accounts if initial_tab == "accounts" else workbench
    ).classes("w-full ah-page"):
        with ui.tab_panel(workbench):
            dashboard_page.render(settings)
        with ui.tab_panel(accounts):
            accounts_page.render(settings)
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

    # 启动时恢复已缓存的收费活动（不依赖 license——使用权与拉取权分离）。
    from app.activities import remote

    remote.register_cached_activities()

    @ui.page("/")
    def _index() -> None:
        _build_page(settings)

    @app.get("/health")
    def _health() -> dict[str, str]:
        return {"status": "ok"}

    @app.on_startup
    async def _capture_ui_loop() -> None:
        # 扫码回填小监听跑在独立线程，通知页面时必须切回主 UI 事件循环
        state.set_ui_loop(asyncio.get_running_loop())

    share_relay.register_routes(settings)

    _BUILT = True


def run(host: str = "127.0.0.1", port: int = 8080, *, show: bool = False) -> int:
    """启动 Web 服务，返回实际监听端口。

    默认只监听回环地址；需要局域网/公网访问时显式传 ``--host 0.0.0.0``，
    此时自动启用访问口令鉴权。端口被占用时自动向上寻找空闲端口（最多试 100 个），
    避免桌面版双击启动时因端口冲突失败。返回实际端口供调用方打印地址。
    """
    from app.desktop import data_manager
    from app.desktop.environment import find_available_port

    # 与桌面启动器共用数据目录偏好（launcher-prefs.json）：无启动器直接启动 Web UI 时也生效
    data_manager.apply_data_dir_pref()
    settings = get_settings()
    services.bootstrap(settings)
    actual_port = find_available_port(port, host)
    share_relay.configure(host, actual_port)
    relay_port = share_relay.start_lan_relay(settings, host, actual_port)
    build(settings)
    session_secret = web_auth.install_auth_middleware(settings, host)
    print(f"Web UI 已启动：http://{host}:{actual_port}", flush=True)
    if relay_port:
        print(
            f"扫码回填监听：{share_relay.relay_base_url(settings)}/share-relay"
            "（仅回填页面与提交接口对局域网开放）",
            flush=True,
        )
    ui.run(
        host=host,
        port=actual_port,
        title="阿拉德小管家",
        favicon=_favicon(),
        dark=None,
        show=show,
        reload=False,
        storage_secret=session_secret,
    )
    return actual_port
