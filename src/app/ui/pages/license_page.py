"""授权与更新页：账号激活码、授权状态、手动同步。

服务端地址未配置时整页显示「未启用」，不打扰 1.x 免费用户。
授权语义：license 管「拉取权」，不管「使用权」——过期只影响拉新活动。
"""

from __future__ import annotations

from nicegui import run, ui

from app.accounts import get_account
from app.config import Settings
from app.http.tencent import qq_plain
from app.machine_id import get_machine_id
from app.ui import state as ui_state


def render(settings: Settings) -> None:
    if not settings.license_server_url.strip():
        with ui.column().classes("w-full items-center gap-2 q-py-xl text-grey"):
            ui.icon("lock", size="48px")
            ui.label("收费功能未启用").classes("text-h6")
            ui.label("当前为免费版本，所有内置活动可正常使用；如需拉取新活动，请配置授权服务器。")
        return

    with ui.column().classes("w-full gap-4"):
        ui.label("授权与更新").classes("text-h6")
        ui.label(
            "授权仅用于拉取新活动；已下载的活动可用到活动结束，不受授权到期影响。"
        ).classes("text-caption text-grey")

        status_label = ui.label("").classes("text-body2")
        code_input = ui.input("激活码", placeholder="DH-XXXX-XXXX-XXXX").classes("w-full")
        hint_label = ui.label("").classes("text-caption")

        def current_qq() -> tuple[int | None, str]:
            account_id = ui_state.selected_account_id()
            account = get_account(account_id) if account_id else None
            if account is None:
                return None, ""
            return account_id, qq_plain(account.uin)

        def refresh() -> None:
            from app.license import license_status

            account_id, qq = current_qq()
            if not qq:
                status_label.text = "请先到「账号」页添加账号"
                hint_label.text = ""
                return
            status = license_status(qq, settings, machine_id=get_machine_id())
            if status.valid:
                status_label.text = (
                    f"✅ 已授权 · 到期 {status.expires_at}（剩余 {status.remaining_text}）"
                )
                hint_label.text = "可拉取新活动；到期后已下载活动仍可用到活动结束。"
            else:
                status_label.text = f"未授权：{status.reason}"
                hint_label.text = (
                    "输入激活码后点「激活」；一码可用于 5 个 QQ。"
                    "已激活的 QQ 用同一张码续期会叠加剩余时长，换用其他码会覆盖当前授权。"
                )

        def submit_activate(code: str, qq: str) -> None:
            """真正提交激活（已激活场景由二次确认框确认后才会调用）。"""
            from app.license import activate

            result = activate(code, qq, settings, machine_id=get_machine_id())
            if result.valid:
                code_input.value = ""
                ui.notify("激活成功，授权已保存", type="positive")
            else:
                ui.notify(result.reason, type="negative")
            refresh()

        def do_activate() -> None:
            from app.license import license_status

            _, qq = current_qq()
            if not qq:
                hint_label.text = "请先选择账号"
                return
            code = (code_input.value or "").strip()
            if not code:
                hint_label.text = "请输入激活码"
                return

            # 已激活时先二次确认，不静默提交。服务端按「是否同一张码」决定续期语义：
            # 同码续期会在剩余时长上叠加，换码则覆盖重置——两种结果都让用户先看清楚。
            current = license_status(qq, settings, machine_id=get_machine_id())
            if not current.valid:
                submit_activate(code, qq)
                return

            with ui.dialog() as confirm_dlg, ui.card().classes("ah-card q-pa-lg"):
                ui.label("确认再次激活？").classes("text-h6 q-mb-sm")
                ui.label(
                    f"账号 {qq} 已授权，到期 {current.expires_at}"
                    f"（剩余 {current.remaining_text}）。"
                ).classes("text-body2")
                ui.label(
                    "若填的是同一张激活码，会在剩余时长上叠加新码天数（剩余小时不浪费）；"
                    "若换用另一张码，则覆盖当前授权、从现在重新计时。"
                    "绑定机器码以本次激活为准。"
                ).classes("text-caption text-grey q-mt-sm")
                with ui.row().classes("w-full justify-end q-mt-md gap-2"):

                    def confirm() -> None:
                        confirm_dlg.close()
                        submit_activate(code, qq)

                    ui.button("取消", on_click=confirm_dlg.close).props("flat")
                    ui.button("确认激活", color="warning", on_click=confirm)
            confirm_dlg.open()

        ui.button("激活", icon="check", on_click=do_activate).props("color=primary")

        ui.separator()
        sync_hint = ui.label("").classes("text-caption text-grey")
        sync_queue: list[str] = []
        syncing = {"active": False}

        def drain_sync_progress() -> None:
            if not sync_queue:
                return
            # 工作线程只入队，控件更新留在 UI 线程；展示最近阶段避免刷屏。
            sync_hint.text = " → ".join(sync_queue[-3:])
            sync_queue.clear()

        async def do_sync() -> None:
            from app.activities import remote

            _, qq = current_qq()
            if not qq:
                ui.notify("请先选择账号", type="warning")
                return
            if syncing["active"]:
                return
            syncing["active"] = True
            sync_button.disable()
            sync_queue.clear()
            sync_hint.text = "准备同步…"

            def on_progress(message: str) -> None:
                sync_queue.append(message)

            try:
                result = await run.io_bound(
                    remote.sync, settings, qq, on_progress=on_progress
                )
                if result.updated:
                    detail = f"已同步至版本 {result.version}（{result.files} 个活动）"
                    if result.removed:
                        detail += f"，清理 {result.removed} 个过期活动"
                else:
                    detail = result.reason
                sync_hint.text = detail
                ui.notify(
                    "活动已更新到最新" if result.updated else result.reason,
                    type="positive" if result.ok else "warning",
                )
                if result.updated:
                    # sync 里已重新注册缓存活动；通知工作台等页面立即重读活动列表，
                    # 否则要等工作台 30 秒定时刷新才会出现新同步的活动。
                    ui_state.notify_account_changed()
            finally:
                syncing["active"] = False
                sync_button.enable()

        with ui.row().classes("items-center gap-2"):
            ui.label("活动同步：").classes("text-body2")
            sync_button = ui.button("立即同步", icon="sync", on_click=do_sync).props(
                "outline"
            )

        ui.timer(0.1, drain_sync_progress)
        ui_state.subscribe(refresh)
        refresh()
