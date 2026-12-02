"""活动看板：全部活动的引擎/时间窗/启用状态/最近结果，支持勾选启用与快捷执行。"""

from __future__ import annotations

from typing import Any

from nicegui import ui

from app.accounts import list_accounts
from app.config import Settings
from app.ui import navigation, services


def render(settings: Settings) -> None:
    accounts = list_accounts()
    selected: dict[str, int | None] = {"id": accounts[0].id if accounts else None}

    with ui.row().classes("items-center gap-3 w-full q-pa-md"):
        ui.label("账号").classes("text-subtitle2")

        def on_account_change(event: Any) -> None:
            selected["id"] = event.value
            refresh()

        ui.select(
            {a.id: f"#{a.id} {a.name}" for a in accounts},
            value=selected["id"],
            on_change=on_account_change,
        ).classes("w-64")
        ui.button(icon="refresh", on_click=lambda: refresh()).props("flat dense").tooltip("刷新")
        ui.space()
        ui.label("每 30 秒自动刷新；状态取自最近一次运行记录").classes("text-caption opacity-60")

    cards_container = ui.column().classes("w-full gap-2 q-px-md")

    def run_one(code: str) -> None:
        from app.ui.pages import runner_page

        runner_page.request_run(account=selected["id"], code=code)
        navigation.go("runner")

    def on_switch(code: str, value: bool) -> None:
        if selected["id"]:
            services.set_enabled(selected["id"], code, value)

    def refresh() -> None:
        cards_container.clear()
        if not selected["id"]:
            with cards_container:
                ui.label("暂无账号，请到「账号凭证」页添加").classes("text-warning q-pa-md")
            return
        with cards_container:
            for card in services.activity_cards(selected["id"], settings):
                status_color = (
                    "text-positive" if card.last_status == "success"
                    else "text-negative" if card.last_status == "failed"
                    else "text-grey"
                )
                status_text = {
                    "success": "✅ 成功",
                    "failed": "❌ 失败",
                    "running": "⏳ 执行中",
                }.get(card.last_status, "—")
                with ui.card().classes("w-full"):
                    with ui.row().classes("w-full items-center gap-3"):
                        ui.checkbox(
                            "启用",
                            value=card.enabled,
                            on_change=lambda e, c=card.code: on_switch(c, e.value),
                        ).classes("text-caption")
                        with ui.column().classes("gap-0 flex-1"):
                            with ui.row().classes("items-center gap-2"):
                                ui.label(card.name).classes("text-subtitle1 font-bold")
                                ui.badge(card.engine, color="blue-grey").classes("text-caption")
                                if not card.available:
                                    ui.badge("不可用", color="red")
                                if card.window_status == "窗口外":
                                    ui.badge("窗口外", color="orange")
                            ui.label(f"`{card.code}` · {card.window_status}").classes(
                                "text-caption opacity-70"
                            )
                            detail = card.last_message or card.description or "—"
                            if card.unavailable_reason:
                                detail = f"不可用：{card.unavailable_reason}"
                            ui.label(detail[:160]).classes(f"text-caption {status_color}")
                        ui.label(status_text).classes("text-caption")
                        if card.last_time:
                            ui.label(card.last_time).classes("text-caption opacity-60")
                        ui.button(
                            icon="play_arrow",
                            on_click=lambda _, c=card.code: run_one(c),
                        ).props("flat dense round").tooltip("执行此活动")

    ui.timer(30, refresh)  # 自动刷新状态
    refresh()
