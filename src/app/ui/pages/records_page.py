"""运行记录：按账号/状态筛选，中文活动名 + 彩色状态徽章。"""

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
            {
                "name": "id", "label": "#", "field": "id",
                "align": "left", "sortable": True, "style": "width:56px",
            },
            {"name": "name", "label": "活动", "field": "name", "align": "left", "sortable": True},
            {"name": "account", "label": "账号", "field": "account", "align": "left"},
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
    ).classes("w-full ah-table")

    # 状态列用 Vue 模板按文本渲染彩色徽章（模板内自包含映射，不依赖外部方法）
    table.add_slot(
        "body-cell-status",
        """
        <q-td :props="props">
          <span class="ah-badge"
            :class="{
              'ah-badge-positive': props.value === 'success',
              'ah-badge-negative': props.value === 'failed' || props.value === 'error',
              'ah-badge-warning': props.value === 'blocked' || props.value === 'skipped',
              'ah-badge-info': props.value === 'running',
            }">
            {{ ({success:'✅ 成功', skipped:'⏭ 跳过', failed:'❌ 失败', running:'⏳ 执行中',
                blocked:'🔒 未登录', error:'⚠️ 异常'})[props.value] || props.value }}
          </span>
        </q-td>
        """,
    )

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
                "name": r.name,
                "account": r.account,
                "status": r.status,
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

        with ui.dialog() as dialog, ui.card().classes("ah-card q-pa-lg"):
            ui.label("清理运行记录？").classes("ah-title q-mb-sm")
            ui.label("此操作不可恢复。可按当前账号筛选清理，或清理全部。").classes(
                "ah-muted text-caption"
            )
            with ui.row().classes("w-full justify-end q-mt-md gap-2"):
                ui.button("取消", on_click=dialog.close).classes("ah-btn").props("flat")
                ui.button("确认清理", color="negative", on_click=do_clear).classes("ah-btn")
        dialog.open()

    with ui.row().classes("w-full items-center gap-3 q-mb-md flex-wrap"):
        ui.label("🕘 运行记录").classes("ah-title")
        ui.space()
        ui.label("账号").classes("text-caption ah-muted")
        ui.select(
            {None: "全部账号", **{a.id: f"#{a.id} {a.name}" for a in accounts}},
            value=None,
            on_change=on_account_change,
        ).classes("w-44")
        ui.label("状态").classes("text-caption ah-muted")
        ui.select(
            ["全部", "success", "skipped", "failed", "running", "blocked"],
            value="全部",
            on_change=on_status_change,
        ).classes("w-28")
        ui.button(icon="refresh", on_click=lambda: refresh()).classes("ah-btn").props(
            "flat dense"
        ).tooltip("刷新")
        ui.button(
            "清理记录", icon="delete_sweep", on_click=confirm_clear
        ).classes("ah-btn").props("outline color=negative size=sm")

    ui.timer(15, refresh)
    refresh()
