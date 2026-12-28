"""Web UI「维护 / 关于」弹窗：无启动器环境的授权、更新与运行信息入口。

桌面启动器仍是授权、热更新与活动包同步的主入口；源码运行、Docker、Linux
无桌面等没有启动器的环境，通过本弹窗完成同样的事：查看版本 / 数据目录 /
数据库 / 内核 / 定时任务状态，输入激活码激活本机授权，同步服务端活动包，
下载客户端热更新。全部是显式按需操作，不做启动自动提示，也不干扰正常领取。
"""

from __future__ import annotations

from nicegui import run, ui

from app.config import Settings
from app.desktop import diagnostics, license_view
from app.ui import services, state
from app.ui.dialogs import root_dialog
from app.ui.pages import kernel_page

_CONTAINER_RESTART_HINT = "重启容器后生效：docker compose restart"
_CLIENT_RESTART_HINT = "重启客户端后生效"


def restart_hint() -> str:
    """热更新生效方式提示：容器重启容器，桌面版重启客户端，源码版提示更新代码。"""
    if diagnostics.runtime_label() == "容器（Docker）":
        return _CONTAINER_RESTART_HINT
    return _CLIENT_RESTART_HINT


def apply_activity_sync(settings: Settings) -> tuple[bool, str]:
    """同步服务端活动包；成功后清掉服务层名称缓存，返回可直接展示的结果。

    可在后台线程执行（不触碰 NiceGUI 元素）；页面刷新由调用方在事件循环里
    通过 ``state.notify_account_changed()`` 触发。``remote.sync`` 内部已重新
    注册同步下来的活动，因此无需重启服务即可生效。
    """
    from app import license as license_mod
    from app.activities import remote
    from app.machine_id import get_machine_id

    mid = get_machine_id()
    active = license_mod.resolve_active_license(settings, machine_id=mid)
    if active is None:
        return False, "未找到有效授权：请先在上方输入激活码激活本机授权"
    qq, _token, _status = active
    result = remote.sync(settings, qq, machine_id=mid)
    if not result.ok:
        return False, f"同步失败：{result.reason}"
    if not result.updated:
        return True, f"活动包已是最新版本（v{result.version}）"
    services.invalidate_activity_cache()
    cleaned = f"，清理 {result.removed} 个过期活动" if result.removed else ""
    return True, (
        f"同步成功：版本 {result.version}，{result.files} 个收费活动已写入并生效{cleaned}"
    )


def download_client_update(settings: Settings) -> tuple[bool, str]:
    """下载并校验客户端客户端热更新包（可在后台线程执行）。"""
    from app import app_update

    if not app_update.boot_supported():
        return False, "当前运行方式不加载热更新覆盖层，请用 git pull 更新代码或重新拉取镜像"
    result = app_update.sync(settings)
    if not result.ok:
        return False, f"客户端热更新失败：{result.reason}"
    if not result.updated:
        return True, f"客户端已是最新：{result.reason}"
    return True, (
        f"客户端热更新已下载：v{result.version}（{result.files} 个文件），{restart_hint()}"
    )


def _info_row(label: str, value: str, hint: str = "") -> None:
    with ui.row().classes("w-full items-start gap-2 no-wrap"):
        ui.label(label).classes("ah-muted text-caption").style(
            "min-width:92px; flex:0 0 92px; padding-top:2px"
        )
        with ui.column().classes("gap-0 grow"):
            ui.label(value).classes("text-body2").style("word-break:break-all")
            if hint:
                ui.label(hint).classes("ah-muted text-caption")


def open_maintenance_dialog(settings: Settings) -> None:
    """打开「维护与关于」弹窗；所有操作在弹窗内完成并就地反馈结果。"""
    report = diagnostics.collect_diagnostics(settings)
    license_now = license_view.license_state(settings)

    with (
        root_dialog() as dlg,
        ui.card()
        .classes("ah-card q-pa-lg")
        .style("min-width:min(620px, 92vw); max-width:680px"),
    ):
        with ui.row().classes("w-full items-center justify-between no-wrap"):
            with ui.row().classes("items-center gap-2"):
                ui.icon("build_circle", size="26px").classes("text-primary")
                ui.label("维护与关于").classes("ah-title")
            ui.button(icon="close", on_click=dlg.close).props("flat dense round")
        ui.label(
            f"{report.value('version')} · 数据与更新都可在本窗口处理"
        ).classes("ah-muted text-caption")

        with ui.column().classes("w-full gap-2").style(
            "max-height:62vh; overflow-y:auto; padding-right:4px"
        ):
            for key in ("data_dir", "database", "browser", "update", "schedule"):
                item = report.get(key)
                if item is not None:
                    _info_row(item.label, item.value, item.hint)

            ui.separator()
            ui.label("授权").classes("text-subtitle1 text-weight-medium")
            license_status = ui.label(license_now.status_text).classes("text-body2")
            license_hint = ui.label(license_now.hint_text).classes("ah-muted text-caption")
            code_input = (
                ui.input("激活码", placeholder="DH-XXXX-XXXX-XXXX")
                .classes("w-full")
                .props("dense outlined")
            )
            license_msg = ui.label("").classes("text-caption")

            async def do_activate() -> None:
                code = (code_input.value or "").strip()
                if not code:
                    ui.notify("请输入激活码", type="warning")
                    return
                activate_btn.disable()
                license_msg.text = "正在激活…"
                try:
                    ok, message = await run.io_bound(
                        license_view.submit_activation, code, settings
                    )
                except Exception as exc:  # noqa: BLE001 - 网络/解析异常统一反馈
                    ok, message = False, f"激活失败：{exc}"
                finally:
                    activate_btn.enable()
                refreshed = license_view.license_state(settings)
                license_status.text = refreshed.status_text
                license_hint.text = refreshed.hint_text
                license_msg.text = message
                ui.notify(message, type="positive" if ok else "negative")

            activate_btn = (
                ui.button("激活", icon="key", on_click=do_activate)
                .classes("ah-btn")
                .props("color=primary")
            )

            ui.separator()
            ui.label("浏览器内核").classes("text-subtitle1 text-weight-medium")
            def open_kernel() -> None:
                dlg.close()
                kernel_page.open_kernel_dialog(settings)

            ui.button(
                "管理内核",
                icon="dns",
                on_click=open_kernel,
            ).props("outline dense color=primary")

            ui.separator()
            ui.label("当天补跑").classes("text-subtitle1 text-weight-medium")
            catchup_msg = ui.label("").classes("text-caption ah-muted")

            async def do_catchup() -> None:
                from app.accounts import list_accounts
                from app.services import daily_scheduler

                catchup_btn.disable()
                catchup_msg.text = "正在检查今天是否已执行并补跑…"
                try:
                    def job() -> str:
                        total = 0
                        days = 0
                        for account in list_accounts():
                            report = daily_scheduler.run_daily_catchup(account.id, settings)
                            total += report.executed
                            days += len(report.days_run)
                        return f"补跑完成：{days} 个账号执行当天活动 {total} 次（同一天不重复）"

                    text = await run.io_bound(job)
                except Exception as exc:  # noqa: BLE001
                    text = f"补跑失败：{exc}"
                finally:
                    catchup_btn.enable()
                catchup_msg.text = text
                ui.notify(text, type="positive" if "失败" not in text else "negative")

            catchup_btn = ui.button(
                "立即补跑（今天）", icon="replay", on_click=do_catchup
            ).props("outline dense color=primary")
            ui.label(
                "定时任务当天错过触发时间时可在这里补跑今天；跨天无法补领，同一天不会重复执行。"
            ).classes("ah-muted text-caption")

            ui.separator()
            ui.label("活动包与客户端更新").classes("text-subtitle1 text-weight-medium")
            action_msg = ui.label("").classes("text-caption")

            async def do_sync() -> None:
                sync_btn.disable()
                action_msg.text = "正在同步活动包…"
                try:
                    ok, text = await run.io_bound(apply_activity_sync, settings)
                except Exception as exc:  # noqa: BLE001
                    ok, text = False, f"同步失败：{exc}"
                finally:
                    sync_btn.enable()
                action_msg.text = text
                if ok:
                    state.notify_account_changed()
                ui.notify(text, type="positive" if ok else "negative")

            with ui.row().classes("w-full items-center gap-2"):
                sync_btn = (
                    ui.button("同步活动包", icon="cloud_sync", on_click=do_sync)
                    .classes("ah-btn")
                    .props("outline color=primary")
                )
                if diagnostics.boot_supported_for_hot_update():

                    async def do_update() -> None:
                        update_btn.disable()
                        action_msg.text = "正在检查并下载客户端热更新…"
                        try:
                            ok, text = await run.io_bound(
                                download_client_update, settings
                            )
                        except Exception as exc:  # noqa: BLE001
                            ok, text = False, f"客户端热更新失败：{exc}"
                        finally:
                            update_btn.enable()
                        action_msg.text = text
                        ui.notify(text, type="positive" if ok else "negative")

                    update_btn = (
                        ui.button("下载客户端热更新", icon="system_update", on_click=do_update)
                        .classes("ah-btn")
                        .props("outline color=primary")
                    )
                else:
                    ui.label("源码直跑不加载客户端热更新覆盖层，请用 git pull 更新代码").classes(
                        "ah-muted text-caption"
                    )

            ui.label(
                "命令行同样可用：license-activate、activities-sync、client-update、"
                "schedule、browser-kernel、doctor（详见 docs/cli-reference.md）"
            ).classes("ah-muted text-caption")

    dlg.open()
