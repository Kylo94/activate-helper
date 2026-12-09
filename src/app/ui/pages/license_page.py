"""授权与更新页：账号激活码、授权状态、手动同步。

服务端地址未配置时整页显示「未启用」，不打扰 1.x 免费用户。
授权语义：license 管「拉取权」，不管「使用权」——过期只影响拉新活动。
"""

from __future__ import annotations

from nicegui import ui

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
                status_label.text = "请先在顶部选择账号"
                hint_label.text = ""
                return
            status = license_status(qq, settings, machine_id=get_machine_id())
            if status.valid:
                status_label.text = (
                    f"✅ 已授权 · 到期 {status.expires_at}（剩余 {status.days_left} 天）"
                )
                hint_label.text = "可拉取新活动；到期后已下载活动仍可用到活动结束。"
            else:
                status_label.text = f"未授权：{status.reason}"
                hint_label.text = "输入激活码后点「激活」；一码可用于 5 个 QQ。"

        def do_activate() -> None:
            from app.license import activate

            _, qq = current_qq()
            if not qq:
                hint_label.text = "请先选择账号"
                return
            if not code_input.value or not code_input.value.strip():
                hint_label.text = "请输入激活码"
                return
            result = activate(
                code_input.value.strip(), qq, settings, machine_id=get_machine_id()
            )
            if result.valid:
                code_input.value = ""
                ui.notify("激活成功，授权已保存", type="positive")
            else:
                ui.notify(result.reason, type="negative")
            refresh()

        ui.button("激活", icon="check", on_click=do_activate).props("color=primary")

        ui.separator()
        sync_hint = ui.label("").classes("text-caption text-grey")

        def do_sync() -> None:
            from app.activities import remote

            _, qq = current_qq()
            if not qq:
                ui.notify("请先选择账号", type="warning")
                return
            result = remote.sync(settings, qq)
            sync_hint.text = (
                f"已同步至版本 {result.version}（{result.files} 个活动）"
                if result.updated else result.reason
            )
            ui.notify(
                "收费活动已更新" if result.updated else result.reason,
                type="positive" if result.ok else "warning",
            )

        with ui.row().classes("items-center gap-2"):
            ui.label("活动同步：").classes("text-body2")
            ui.button("立即同步", icon="sync", on_click=do_sync).props("outline")

        ui_state.subscribe(refresh)
        refresh()
