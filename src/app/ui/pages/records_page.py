"""运行记录：按账号/状态筛选，中文活动名 + 彩色状态徽章 + 任务明细。"""

from __future__ import annotations

from typing import Any

from nicegui import ui

from app.accounts import list_accounts
from app.config import Settings
from app.ui import services
from app.ui import state as ui_state
from app.ui.pages.dashboard_page import task_card_html


def render(settings: Settings) -> None:
    accounts = list_accounts()
    selected: dict[str, object] = {
        # 独立记忆运行记录页最后查看的账号筛选（含「全部账号」= None），
        # 不跟随全局配置账号，避免每次打开都落在最后使用的账号上。
        "account": ui_state.records_account_filter(), "status": "全部"
    }

    rows_by_id: dict[int, services.RecordRow] = {}

    def _show_detail_dialog(row: services.RecordRow) -> None:
        """查看单条运行记录的任务结论与步骤明细。"""
        task = {
            "name": row.name,
            "account": row.account,
            "status": row.status,
            "message": row.message,
            "elapsed": row.duration,
            "steps": row.details,
        }
        with (
            ui.dialog() as dialog,
            ui.card().classes("ah-card ah-detail-card q-pa-lg").style(
                "max-width:760px; width:92vw"
            ),
        ):
            with ui.column().classes("w-full gap-2"):
                ui.label(f"📋 {row.name} · 任务明细").classes("ah-title")
                ui.label(
                    f"#{row.id} · {row.account} · {row.started}"
                    + (f" · 耗时 {row.duration}" if row.duration else "")
                ).classes("text-caption ah-muted")
                ui.html(task_card_html(task, open_details=True)).classes("w-full")
                if not row.details:
                    ui.label(
                        "该记录没有更细的步骤明细（旧版本记录或未产生步骤）。"
                    ).classes("text-caption ah-muted")
                with ui.row().classes("w-full justify-end q-mt-sm"):
                    ui.button("关闭", on_click=dialog.close).classes("ah-btn").props(
                        "flat dense"
                    )
        dialog.open()

    def _on_detail_from_row(event: Any) -> None:
        payload = event.args
        if not isinstance(payload, dict):
            return
        row_id = payload.get("id")
        if not isinstance(row_id, int):
            return
        row = rows_by_id.get(row_id)
        if row is not None:
            _show_detail_dialog(row)

    # 标题与筛选/清理栏必须排在表格之前：否则打开页面先看到 30 行长表，
    # 要滚到最底才能筛选或清理。
    with ui.row().classes("w-full items-center gap-3 q-mb-md flex-wrap"):
        ui.label("🕘 运行记录").classes("ah-title")
        ui.label(
            "历史结果台账 · 可筛选回看与查看任务明细；实时执行过程看工作台进度条与「明细」弹窗"
        ).classes("text-caption ah-muted")
        ui.space()
        ui.label("账号").classes("text-caption ah-muted")
        ui.select(
            {None: "全部账号", **{a.id: f"#{a.id} {a.name}" for a in accounts}},
            value=selected["account"],
            on_change=lambda e: on_account_change(e),
        ).classes("w-44")
        ui.label("状态").classes("text-caption ah-muted")
        ui.select(
            {
                "全部": "全部状态",
                "success": "✅ 成功",
                "skipped": "⏭ 跳过",
                "blocked": "⚠️ 警告",
                "failed": "❌ 失败",
                "error": "❌ 异常",
                "running": "⏳ 执行中",
            },
            value="全部",
            on_change=lambda e: on_status_change(e),
        ).classes("w-32")
        ui.button(icon="refresh", on_click=lambda: refresh()).classes("ah-btn").props(
            "flat dense"
        ).tooltip("刷新")
        ui.button(
            "清理记录", icon="delete_sweep", on_click=lambda: confirm_clear()
        ).classes("ah-btn").props("outline color=negative size=sm")

    table = ui.table(
        columns=[
            {
                "name": "id", "label": "#", "field": "id",
                "align": "left", "sortable": True,
                "style": "width:52px", "headerStyle": "width:52px",
            },
            {
                "name": "name", "label": "活动", "field": "name",
                "align": "left", "sortable": True,
                "style": "width:150px", "headerStyle": "width:150px",
            },
            {
                "name": "account", "label": "账号", "field": "account",
                "align": "left",
                "style": "width:84px", "headerStyle": "width:84px",
            },
            {
                "name": "status", "label": "状态", "field": "status",
                "align": "center",
                "style": "width:86px", "headerStyle": "width:86px",
            },
            {
                "name": "duration", "label": "耗时", "field": "duration",
                "align": "center",
                "style": "width:70px", "headerStyle": "width:70px",
            },
            {
                "name": "started", "label": "开始时间", "field": "started",
                "align": "left", "sortable": True,
                "style": "width:150px", "headerStyle": "width:150px",
            },
            # 不设宽度：占满其余列之后的所有剩余空间，内容超长由 ah-record-message 省略
            {
                "name": "message", "label": "结果说明", "field": "message",
                "align": "left",
            },
            {
                "name": "detail", "label": "明细", "field": "detail",
                "align": "center",
                "style": "width:64px", "headerStyle": "width:64px",
            },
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
              'ah-badge-warning': props.value === 'skipped',
              'ah-badge-caution': props.value === 'blocked',
              'ah-badge-info': props.value === 'running',
            }">
            {{ ({success:'✅ 成功', skipped:'⏭ 跳过', failed:'❌ 失败', running:'⏳ 执行中',
                blocked:'⚠️ 警告', error:'❌ 异常'})[props.value] || props.value }}
          </span>
        </q-td>
        """,
    )

    table.add_slot(
        "body-cell-message",
        """
        <q-td :props="props">
          <span class="ah-record-message" :title="props.value">{{ props.value }}</span>
        </q-td>
        """,
    )

    # 每条记录都能打开任务明细弹窗（新记录含步骤级明细，旧记录至少显示结论说明）。
    # 字符串 slot 的 $emit 不会冒泡到 q-table，必须用真元素 .on('click',
    # js_handler='() => emit(props.row)') 才能把当前行可靠送到 Python 回调。
    with table.add_slot("body-cell-detail"):
        with table.cell("detail"):
            ui.button(icon="list_alt").props(
                "dense round flat size=sm color=primary"
            ).classes("ah-btn").tooltip("查看任务明细").on(
                "click", js_handler="() => emit(props.row)", handler=_on_detail_from_row
            )

    def refresh() -> None:
        rows = services.recent_records(
            settings,
            account_id=selected["account"],  # type: ignore[arg-type]
            limit=200,
        )
        if selected["status"] != "全部":
            rows = [r for r in rows if r.status == selected["status"]]
        rows_by_id.clear()
        rows_by_id.update({r.id: r for r in rows})
        table.rows = [
            {
                "id": r.id,
                "name": r.name,
                "account": r.account,
                "status": r.status,
                "duration": r.duration,
                "started": r.started,
                "message": f"[{r.category}] {r.message}" if r.category else r.message,
                "detail": "",
            }
            for r in rows
        ]

    def on_account_change(event: Any) -> None:
        # 记住本次选择：账号 id 或「全部账号」（None），下次打开运行记录仍停在这里。
        ui_state.set_records_account_filter(event.value)
        selected["account"] = ui_state.records_account_filter()
        refresh()

    def on_global_account_change() -> None:
        # 运行记录筛选有独立记忆，不跟随顶部/其它页面的账号切换覆盖。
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

    ui_state.subscribe(on_global_account_change)
    ui.timer(15, refresh)
    refresh()
