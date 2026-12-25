"""NiceGUI 应用入口：单页 + 五个标签页。

页面：工作台（看板+执行）、账号、授权与更新、运行记录、活动定义 / 调试。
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
# 启动时只读检查得到的云端更新（build() 只跑一次，结果供各 client 首页弹窗消费）。
# licensed=True 仅在 check_update.available 时置位——后者已验证账号持有有效 license，
# 即「有激活账户」；无激活账户时绝不弹活动更新弹窗。
_PENDING_UPDATE: dict[str, int | bool | str] = {
    "version": 0,
    "local_version": 0,
    "licensed": False,
    "notes": "",
}
# 进程级标记：每次服务启动后，活动更新弹窗最多弹一次（首个打开的 client 消费）。
# 用模块变量而非 app.storage.user，避免持久化后重启服务也不再弹。
_UPDATE_PROMPTED = False
# 启动时只读检查得到的客户端热更新；有新版才在首页弹「发现客户端更新」。
_PENDING_CLIENT_UPDATE: dict[str, int | bool | str] = {
    "available": False,
    "version": 0,
    "local_version": 0,
    "notes": "",
}
# 进程级标记：每次服务启动后，客户端热更新弹窗最多弹一次。
_CLIENT_UPDATE_PROMPTED = False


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
                license_tab = ui.tab("授权与更新", icon="verified_user")
                records = ui.tab("运行记录", icon="history")
                # 活动定义 JSON 编辑器 + 单步调试属进阶用途，改名并移到末位，
                # 避免与工作台卡片上的「设置」（活动专属参数）混淆。
                activities = ui.tab("活动定义 / 调试", icon="tune")

    def refresh_health_chip() -> None:
        """只读状态灯：与工作台/账号页共用缓存，点进去看明细（不做账号切换）。"""
        if health_chip is None:
            return
        from app.session_verify import STATUS_INVALID, STATUS_UNKNOWN
        from app.ui import session_check_card

        healths, checked_at = session_check_card.load_cached_healths(settings)
        css = "ah-muted"
        if not healths:
            health_chip.text = "账号健康 · 未检测"
            health_chip.tooltip("点击到工作台做一次登录态检测")
        else:
            statuses = [session_check_card.health_status(h) for h in healths]
            attention = sum(1 for s in statuses if s == STATUS_INVALID)
            stale = sum(1 for h in healths if h.stale)
            unknown = sum(1 for s in statuses if s == STATUS_UNKNOWN)
            if attention:
                health_chip.text = f"账号健康 · {attention} 待处理"
                css = "text-negative"
            elif stale:
                health_chip.text = f"账号健康 · {stale} 待复检"
            elif unknown:
                health_chip.text = f"账号健康 · {unknown} 未验证"
            else:
                health_chip.text = f"账号健康 · {len(healths)} 正常"
                css = "text-positive"
            health_chip.tooltip(
                session_check_card.overview_summary(healths)
                + (f"（{checked_at} 检测）" if checked_at else "")
                + "\n点击到工作台查看登录态总览"
            )
        health_chip.classes(add=css, remove="ah-muted text-positive text-negative")

    state.subscribe(refresh_health_chip)
    state.subscribe_session_health(refresh_health_chip)
    refresh_health_chip()

    def _prompt_activity_update() -> None:
        """首页弹窗引导：云端活动有更新时提示点击更新。

        时机：每次服务启动后首次打开弹一次（进程级 ``_UPDATE_PROMPTED``）；
        前提：必须有激活账户（``licensed``，由 check_update 验证 license 后置位）。
        无论是否弹窗，结束后都接着走客户端热更新提示（活动优先、客户端其次）。
        """
        global _UPDATE_PROMPTED
        if _UPDATE_PROMPTED:
            _prompt_client_update()
            return
        if not _PENDING_UPDATE.get("licensed"):
            _prompt_client_update()
            return
        pending_version = _PENDING_UPDATE.get("version", 0)
        if not isinstance(pending_version, int) or pending_version <= 0:
            _prompt_client_update()
            return
        _UPDATE_PROMPTED = True
        local_v = _PENDING_UPDATE.get("local_version", 0)
        from app.update_notes import notes_line

        with ui.dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style("min-width:420px"):
            ui.label("🆕 发现新活动").classes("ah-title q-mb-sm")
            ui.label(
                f"云端活动包已更新到 v{pending_version}（当前 v{local_v}）。"
                "更新后可看到最新活动与修复。"
            ).classes("text-body2")
            note_text = notes_line(_PENDING_UPDATE.get("notes", ""))
            if note_text:
                ui.label(note_text).classes("text-caption q-mt-xs")
            ui.label(
                "授权仅用于拉取新活动；已下载的活动照常可用，不受授权到期影响。"
            ).classes("text-caption ah-muted q-mt-sm")
            status = ui.label("").classes("text-caption ah-muted q-mt-xs")
            progress = ui.linear_progress(value=0, show_value=False).classes("w-full q-mt-xs")
            busy = {"active": False}

            async def do_update() -> None:
                from app.activities import remote

                if busy["active"]:
                    return
                busy["active"] = True
                update_btn.disable()
                status.text = "正在更新…"
                progress.props("indeterminate")
                try:
                    from nicegui import run as ng_run

                    result = await ng_run.io_bound(
                        remote.sync_on_start, settings, timeout=15.0
                    )
                    progress.props(remove="indeterminate")
                    if result.updated:
                        progress.value = 1
                        status.text = f"已更新到 v{result.version}（{result.files} 个活动）"
                        _PENDING_UPDATE["version"] = 0
                        state.notify_account_changed()
                        ui.notify("活动已更新到最新版本", type="positive")
                        dlg.close()
                        _prompt_client_update()
                    else:
                        progress.value = 0
                        status.text = result.reason or "更新未完成，请稍后重试"
                        ui.notify(status.text, type="warning")
                except Exception as exc:  # noqa: BLE001 - 更新失败只提示，不打断使用
                    progress.props(remove="indeterminate")
                    progress.value = 0
                    status.text = f"更新失败：{type(exc).__name__}"
                    ui.notify(status.text, type="negative")
                finally:
                    busy["active"] = False
                    update_btn.enable()

            def _later() -> None:
                dlg.close()
                _prompt_client_update()

            with ui.row().classes("w-full justify-end gap-2 q-mt-md"):
                ui.button("稍后", on_click=_later).classes("ah-btn").props("flat")
                update_btn = ui.button(
                    "立即更新", icon="sync", on_click=do_update
                ).classes("ah-btn").props("color=primary")
        dlg.open()

    def _prompt_client_update() -> None:
        """首页弹窗引导：客户端热更新有新版时提示点击更新（下载校验后重启生效）。

        只读检查结果来自 build() 启动时的 ``app_update.check_update``，已由
        ``boot_supported()`` 确认当前进程走引导器、覆盖层能生效；每次服务启动
        后最多弹一次（进程级 ``_CLIENT_UPDATE_PROMPTED``），不自动静默下载。
        """
        global _CLIENT_UPDATE_PROMPTED
        if _CLIENT_UPDATE_PROMPTED:
            return
        if not _PENDING_CLIENT_UPDATE.get("available"):
            return
        pending_version = _PENDING_CLIENT_UPDATE.get("version", 0)
        if not isinstance(pending_version, int) or pending_version <= 0:
            return
        _CLIENT_UPDATE_PROMPTED = True
        local_v = _PENDING_CLIENT_UPDATE.get("local_version", 0)
        from app.update_notes import notes_line

        with ui.dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style("min-width:420px"):
            ui.label("🆕 发现客户端更新").classes("ah-title q-mb-sm")
            ui.label(
                f"客户端热更新已发布 v{pending_version}（当前 v{local_v}）。"
                "下载校验后重启客户端即可生效，无需重新下载整包。"
            ).classes("text-body2")
            note_text = notes_line(_PENDING_CLIENT_UPDATE.get("notes", ""))
            if note_text:
                ui.label(note_text).classes("text-caption q-mt-xs")
            ui.label(
                "更新只覆盖程序代码与内置活动定义，不影响账号、登录态与授权。"
            ).classes("text-caption ah-muted q-mt-sm")
            status = ui.label("").classes("text-caption ah-muted q-mt-xs")
            progress = ui.linear_progress(value=0, show_value=False).classes("w-full q-mt-xs")
            busy = {"active": False}

            def do_restart() -> None:
                from app.desktop.restart import restart_client

                ui.notify("正在重启客户端，稍后页面会自动刷新…", type="positive")
                ui.run_javascript("setTimeout(() => location.reload(), 2500)")
                restart_client(delay=1.2)

            async def do_update() -> None:
                from app import app_update

                if busy["active"]:
                    return
                busy["active"] = True
                update_btn.disable()
                status.text = "正在下载并校验客户端热更新…"
                progress.props("indeterminate")
                try:
                    from nicegui import run as ng_run

                    result = await ng_run.io_bound(
                        app_update.sync_on_start, settings, timeout=15.0
                    )
                    progress.props(remove="indeterminate")
                    if result.updated:
                        progress.value = 1
                        _PENDING_CLIENT_UPDATE["available"] = False
                        status.text = (
                            f"已下载热更新 v{result.version}，点「重启客户端」生效"
                        )
                        ui.notify("客户端热更新已下载，请点「重启客户端」生效", type="positive")
                        update_btn.set_visibility(False)
                        restart_button.set_visibility(True)
                    else:
                        progress.value = 0
                        status.text = result.reason or "更新未完成，请稍后重试"
                        ui.notify(status.text, type="warning")
                except Exception as exc:  # noqa: BLE001 - 更新失败只提示，不打断使用
                    progress.props(remove="indeterminate")
                    progress.value = 0
                    status.text = f"更新失败：{type(exc).__name__}"
                    ui.notify(status.text, type="negative")
                finally:
                    busy["active"] = False
                    update_btn.enable()

            with ui.row().classes("w-full justify-end gap-2 q-mt-md"):
                ui.button("稍后", on_click=dlg.close).classes("ah-btn").props("flat")
                update_btn = ui.button(
                    "立即更新", icon="system_update_alt", on_click=do_update
                ).classes("ah-btn").props("color=primary")
                restart_button = ui.button(
                    "重启客户端", icon="restart_alt", on_click=do_restart
                ).classes("ah-btn").props("color=primary")
                restart_button.set_visibility(False)
        dlg.open()

    def _bootstrap_dialogs() -> None:
        """页面就绪后先过使用须知门槛，同意后再触发活动更新弹窗。"""
        from app.ui import usage_notice

        usage_notice.render_gate(on_accepted=_prompt_activity_update)

    ui.timer(0.6, _bootstrap_dialogs, once=True)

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
    # 桌面启动器拉起的服务已由启动器完成更新检测，Web 首页不再重复弹窗；
    # Docker / 直接 `python -m app.cli ui` 缺少该标记，仍保留 Web 启动检测。
    if settings.license_sync_on_start and os.environ.get("DNF_LAUNCHER_UPDATE_CHECKED") != "1":
        # 只读检查云端是否有新版本；有更新由首页弹窗引导用户点击更新，
        # 不再静默下载，避免用户不知道活动何时/为何变化。
        try:
            check = remote.check_update(settings, timeout=3.0)
            if check.available:
                # check_update 内部已验证账号持有有效 license，available=True 即
                # 等价于「有激活账户」；只有此时才允许首页弹活动更新提示。
                _PENDING_UPDATE["licensed"] = True
                _PENDING_UPDATE["version"] = check.version
                _PENDING_UPDATE["local_version"] = check.local_version
                _PENDING_UPDATE["notes"] = check.notes
                logger.info(
                    "发现云端活动包更新：本地 v%s → 云端 v%s",
                    check.local_version, check.version,
                )
        except Exception as exc:  # noqa: BLE001 - 检查失败不影响 UI 启动
            logger.warning("启动检查云端活动更新失败：%s", exc)

        # 同步角检测客户端热更新（只读，不自动下载）；仅引导器启动的进程支持覆盖层，
        # 开发时直接 python -m app.cli 不检查，避免误提示无法生效的更新。
        try:
            from app import app_update

            if app_update.boot_supported():
                client_check = app_update.check_update(settings, timeout=3.0)
                if client_check.available:
                    _PENDING_CLIENT_UPDATE["available"] = True
                    _PENDING_CLIENT_UPDATE["version"] = client_check.version
                    _PENDING_CLIENT_UPDATE["local_version"] = client_check.local_version
                    _PENDING_CLIENT_UPDATE["notes"] = client_check.notes
                    logger.info(
                        "发现客户端热更新：本地 v%s → 云端 v%s",
                        client_check.local_version, client_check.version,
                    )
        except Exception as exc:  # noqa: BLE001 - 检查失败不影响 UI 启动
            logger.warning("启动检查客户端热更新失败：%s", exc)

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
