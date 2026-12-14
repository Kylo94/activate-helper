"""运行记录：按账号/状态筛选，中文活动名 + 彩色状态徽章。"""

from __future__ import annotations

import asyncio
from typing import Any

from nicegui import ui

from app.accounts import list_accounts
from app.config import Settings
from app.ui import navigation, services
from app.ui import state as ui_state


def _is_paid(settings: Settings) -> bool:
    """当前是否有任一账号已授权（用于决定是否展示 AI 排障入口）。"""
    from app.ai_advice import _find_paid_account

    return _find_paid_account(settings) is not None


def build_action(row: services.RecordRow, settings: Settings, *, paid: bool) -> dict[str, Any]:
    """表格操作列的按钮载荷。

    id / code / account 供两个回调定位记录，缺一不可——历史上这里漏了 id，
    导致 AI 排障按钮点击后静默 return。集中构造便于测试字段完整性。
    """
    return {
        "id": row.id,
        "code": row.code,
        "account": row.account_id,
        "ai": paid and services.can_show_ai_advice(row, settings),
    }


def render(settings: Settings) -> None:
    accounts = list_accounts()
    selected: dict[str, object] = {
        "account": ui_state.selected_account_id(), "status": "全部"
    }
    account_select: ui.select | None = None

    table = ui.table(
        columns=[
            {
                "name": "id", "label": "#", "field": "id",
                "align": "left", "sortable": True, "style": "width:52px",
            },
            {
                "name": "name", "label": "活动", "field": "name",
                "align": "left", "sortable": True, "style": "min-width:130px",
            },
            {
                "name": "account", "label": "账号", "field": "account",
                "align": "left", "style": "width:72px",
            },
            {
                "name": "status", "label": "状态", "field": "status",
                "align": "center", "style": "width:78px",
            },
            {
                "name": "duration", "label": "耗时", "field": "duration",
                "align": "center", "style": "width:64px",
            },
            {
                "name": "started", "label": "开始时间", "field": "started",
                "align": "left", "sortable": True, "style": "width:140px",
            },
            {
                "name": "message", "label": "结果说明", "field": "message",
                "align": "left", "style": "min-width:220px",
            },
            {
                "name": "action", "label": "操作", "field": "action",
                "align": "center", "style": "width:128px",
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
              'ah-badge-warning': props.value === 'blocked' || props.value === 'skipped',
              'ah-badge-info': props.value === 'running',
            }">
            {{ ({success:'✅ 成功', skipped:'⏭ 跳过', failed:'❌ 失败', running:'⏳ 执行中',
                blocked:'🔒 未登录', error:'⚠️ 异常'})[props.value] || props.value }}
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

    def _on_settings_from_row(event: Any) -> None:
        payload = event.args
        if not isinstance(payload, dict):
            return
        # props.row 是整行数据；code/account 在 action 子字典里（见 refresh 构造的 rows）
        action = payload.get("action")
        if not isinstance(action, dict):
            return
        code = action.get("code")
        account = action.get("account")
        if not isinstance(code, str) or not isinstance(account, int):
            return
        ui_state.set_selected_account_id(account)
        navigation.go("activities" if code == "dnf_chronicle" else "workbench")

    def _on_ai_from_row(event: Any) -> None:
        payload = event.args
        if not isinstance(payload, dict):
            return
        row_id = payload.get("id")
        if not isinstance(row_id, int):
            return
        row = next(
            (r for r in services.recent_records(settings, limit=200) if r.id == row_id), None
        )
        if row is not None:
            _show_advice_dialog(row)

    # 操作列按钮用真正的 NiceGUI 元素构建：slot 里字符串模板的 $emit 不会冒泡到
    # q-table，事件会静默丢失（AI 与齿轮都点不动的根因）。按钮各自 .on('click',
    # js_handler='() => emit(props.row)') 才能把当前行可靠送到 Python 回调。
    with table.add_slot("body-cell-action"):
        with table.cell("action"):
            ai_btn = ui.button(icon="auto_awesome", color="accent").props(
                "dense size=sm :label=\"props.value && props.value.ai ? 'AI' : ''\" "
                ":disable=\"!(props.value && props.value.ai)\""
            ).tooltip("AI 排障建议")
            ai_btn.on("click", js_handler="() => emit(props.row)", handler=_on_ai_from_row)
            gear_btn = ui.button(icon="settings", color="primary").props(
                "flat dense size=sm :disable=\"!props.value\""
            ).tooltip("去设置")
            gear_btn.on("click", js_handler="() => emit(props.row)", handler=_on_settings_from_row)

    def _show_advice_dialog(row: services.RecordRow) -> None:
        with ui.dialog() as dialog, ui.card().classes("ah-card q-pa-lg").style("max-width:520px"):
            ui.label("AI 排障建议").classes("ah-title q-mb-sm")
            ui.label(f"{row.name} · {row.category}").classes("text-caption ah-muted q-mb-md")
            result: dict[str, tuple[str, tuple[str, ...], str] | None] = {"value": None}

            def render_result() -> None:
                body.clear()
                with body:
                    advice = result["value"]
                    if advice is None:
                        ui.label("暂时无法获取建议（未授权或网络不可用），请稍后重试。").classes(
                            "ah-muted text-body2"
                        )
                        return
                    title, steps, reason = advice
                    ui.label(title).classes("text-subtitle1 q-mb-sm")
                    if reason:
                        ui.label(reason).classes("ah-muted text-caption q-mb-md")
                    with ui.column().classes("gap-1"):
                        for step in steps:
                            ui.row().classes("items-start gap-2").style("align-items:flex-start")
                            ui.icon("check_circle", size="18px", color="primary")
                            ui.label(step).classes("text-body2")

            def fetch() -> tuple[str, tuple[str, ...], str] | None:
                return services.fetch_record_advice(row, settings)

            async def load() -> None:
                render_loading()
                result["value"] = await asyncio.to_thread(fetch)
                render_result()

            def render_loading() -> None:
                body.clear()
                with body:
                    ui.spinner(size="lg")
                    ui.label("正在分析失败原因…").classes("ah-muted text-caption")

            body = ui.column().classes("w-full")
            render_loading()
            with ui.row().classes("w-full justify-end q-mt-md gap-2"):
                ui.button("关闭", on_click=dialog.close).classes("ah-btn").props("flat")
                ui.button("重新分析", icon="auto_awesome", on_click=load).classes("ah-btn")
        dialog.open()
        # 打开即触发一次加载：一次性 timer 支持 async 回调，避免在同步上下文裸调
        ui.timer(0.1, load, once=True, immediate=False)

    # 付费门控：进入页面时判定一次（离线验签，无网络）；免费用户不显示 AI 按钮。
    paid = _is_paid(settings)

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
                "action": build_action(r, settings, paid=paid),
            }
            for r in rows
        ]

    def on_account_change(event: Any) -> None:
        selected["account"] = event.value
        # 跟随全局账号：选具体账号时同步顶部选择器；"全部账号"传 None
        if event.value is not None:
            ui_state.set_selected_account_id(event.value)
        refresh()

    def on_global_account_change() -> None:
        # 顶部切换账号 → 本页筛选跟随（不设"全部账号"）
        aid = ui_state.selected_account_id()
        selected["account"] = aid
        if account_select is not None:
            account_select.value = aid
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
        account_select = ui.select(
            {None: "全部账号", **{a.id: f"#{a.id} {a.name}" for a in accounts}},
            value=ui_state.selected_account_id(),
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

    ui_state.subscribe(on_global_account_change)
    ui.timer(15, refresh)
    refresh()
