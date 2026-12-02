"""运行记录：按账号/状态筛选，查看耗时与失败原因。"""

from __future__ import annotations

from typing import Any

from nicegui import ui

from app.accounts import list_accounts
from app.config import Settings
from app.ui import services


def render(settings: Settings) -> None:
    accounts = list_accounts()
    selected: dict[str, object] = {"account": None, "status": "全部"}
    table = ui.table(
        columns=[
            {"name": "id", "label": "#", "field": "id", "align": "left", "sortable": True},
            {"name": "account", "label": "账号", "field": "account", "align": "left"},
            {
                "name": "code", "label": "活动", "field": "code",
                "align": "left", "sortable": True,
            },
            {"name": "status", "label": "状态", "field": "status", "align": "center"},
            {"name": "duration", "label": "耗时", "field": "duration", "align": "center"},
            {
                "name": "started", "label": "开始时间", "field": "started",
                "align": "left", "sortable": True,
            },
            {"name": "message", "label": "结果说明", "field": "message", "align": "left"},
        ],
        rows=[],
        row_key="id",
        pagination=30,
    ).classes("w-full")

    def refresh() -> None:
        rows = services.recent_records(
            settings,
            account_id=selected["account"],  # type: ignore[arg-type]
            limit=200,
        )
        if selected["status"] != "全部":
            rows = [r for r in rows if r.status == selected["status"]]
        table.rows = [
            {
                "id": r.id,
                "account": r.account,
                "code": r.code,
                "status": f"{r.icon} {r.status}",
                "duration": r.duration,
                "started": r.started,
                "message": f"[{r.category}] {r.message}" if r.category else r.message,
            }
            for r in rows
        ]

    def on_account_change(event: Any) -> None:
        selected["account"] = event.value
        refresh()

    def on_status_change(event: Any) -> None:
        selected["status"] = event.value
        refresh()

    def confirm_clear() -> None:
        def do_clear() -> None:
            services.clear_all_records(selected["account"])  # type: ignore[arg-type]
            dialog.close()
            refresh()
            ui.notify("运行记录已清理", type="positive")

        with ui.dialog() as dialog, ui.card():
            ui.label("确认清理运行记录？此操作不可恢复。")
            with ui.row().classes("w-full justify-end"):
                ui.button("取消", on_click=dialog.close)
                ui.button("清理", color="negative", on_click=do_clear)
        dialog.open()

    with ui.row().classes("w-full items-center gap-3 q-pa-md"):
        ui.label("账号").classes("text-subtitle2")
        ui.select(
            {None: "全部账号", **{a.id: f"#{a.id} {a.name}" for a in accounts}},
            value=None,
            on_change=on_account_change,
        ).classes("w-48")
        ui.label("状态").classes("text-subtitle2")
        ui.select(
            ["全部", "success", "failed", "running"],
            value="全部",
            on_change=on_status_change,
        ).classes("w-32")
        ui.button(icon="refresh", on_click=lambda: refresh()).props("flat dense").tooltip("刷新")
        ui.space()
        ui.button(
            "清理当前筛选记录",
            icon="delete_sweep",
            on_click=confirm_clear,
        ).props("outline color=negative")

    ui.timer(15, refresh)  # 自动刷新，执行时能即时看到新记录
    refresh()
