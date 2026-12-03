"""活动看板：统计概览 + 紧凑网格卡片，展示引擎/时间窗/启用/最近结果。"""

from __future__ import annotations

from typing import Any

from nicegui import ui

from app.accounts import list_accounts
from app.config import Settings
from app.ui import navigation, services

_STATUS_TAG = {
    "success": ("✅ 成功", "ah-badge-positive"),
    "skipped": ("⏭ 跳过", "ah-badge-warning"),
    "failed": ("❌ 失败", "ah-badge-negative"),
    "running": ("⏳ 执行中", "ah-badge-info"),
    "blocked": ("🔒 未登录", "ah-badge-warning"),
}


def render(settings: Settings) -> None:
    accounts = list_accounts()
    selected: dict[str, int | None] = {"id": accounts[0].id if accounts else None}

    with ui.row().classes("w-full items-center gap-3 q-mb-md flex-wrap"):
        ui.label("📊 活动看板").classes("ah-title")

    with ui.row().classes("w-full items-center gap-3 q-mb-md flex-wrap"):
        ui.label("账号").classes("text-caption ah-muted")

        account_sel = ui.select(
            {a.id: f"#{a.id} {a.name}" for a in accounts},
            value=selected["id"],
        ).classes("w-56")

        def on_account_change(event: Any) -> None:
            selected["id"] = event.value
            refresh()

        account_sel.on_value_change(on_account_change)
        ui.button(icon="refresh", on_click=lambda: refresh()).classes("ah-btn").props(
            "flat dense"
        ).tooltip("刷新")
        ui.space()
        ui.label("🔄 每 30 秒自动刷新 · 状态取自最近运行记录").classes(
            "text-caption ah-muted"
        )

    # 统计概览
    stats_row = ui.row().classes("w-full gap-3 q-mb-md flex-wrap")

    # 活动网格（可用）/ 折叠区（归档）
    grid = ui.element("div").classes("ah-activity-grid w-full")
    archived_area = ui.element("div").classes("w-full q-mt-lg")

    def _render_card(card: services.ActivityCard) -> None:
        tag_text, tag_cls = _STATUS_TAG.get(card.last_status, ("— 未运行", "ah-badge"))
        state_cls = (
            "is-success" if card.last_status == "success"
            else "is-failed" if card.last_status == "failed"
            else "is-off"
        )
        grey = " ah-archived" if card.archived else ""
        with ui.card().classes(
            f"ah-card ah-card-hover ah-activity {state_cls}{grey}"
        ):
            with ui.row().classes("w-full items-start gap-2"):
                cb = ui.checkbox(
                    "", value=card.enabled,
                    on_change=lambda e, c=card.code: on_switch(c, e.value),
                ).props("dense").tooltip(
                    "活动已归档，不可启用" if card.archived else "启用此活动"
                )
                if card.archived:
                    cb.disable()
                with ui.column().classes("gap-0 flex-1"):
                    with ui.row().classes("items-center gap-2 flex-wrap"):
                        ui.label(card.name).classes("ah-activity-name")
                        if not card.available:
                            ui.label("不可用").classes("ah-badge ah-badge-negative")
                        if card.archived and card.available:
                            ui.label("已归档").classes("ah-badge ah-badge-warning")
                        if card.window_status == "窗口外":
                            ui.label("窗口外").classes("ah-badge ah-badge-warning")
                    ui.label(card.code).classes("ah-activity-code")
                run_btn = ui.button(
                    icon="play_arrow",
                    on_click=lambda _, c=card.code: run_one(c),
                ).classes("ah-btn").props("flat dense round color=primary").tooltip(
                    "活动已归档，不可执行" if card.archived else "执行此活动"
                )
                if card.archived:
                    run_btn.disable()
            with ui.row().classes("w-full items-center gap-2 q-mt-sm flex-wrap"):
                ui.label(card.engine.upper()).classes("ah-badge ah-badge-info")
                ui.label(card.window_status).classes("ah-badge")
                ui.space()
                ui.label(tag_text).classes(f"ah-badge {tag_cls}")
            detail = card.last_message or card.description or "—"
            if card.unavailable_reason:
                detail = f"不可用：{card.unavailable_reason}"
            ui.label(detail[:150]).classes("ah-activity-detail q-mt-sm")

    def run_one(code: str) -> None:
        from app.ui.pages import runner_page

        runner_page.request_run(account=selected["id"], code=code)
        navigation.go("runner")

    def on_switch(code: str, value: bool) -> None:
        if selected["id"]:
            services.set_enabled(selected["id"], code, value)

    def refresh() -> None:
        stats_row.clear()
        grid.clear()
        archived_area.clear()
        if not selected["id"]:
            with grid:
                ui.label("暂无账号，请到「账号凭证」页添加").classes("ah-muted q-pa-md")
            return
        cards = services.activity_cards(selected["id"], settings)
        active = [c for c in cards if not c.archived]
        archived = [c for c in cards if c.archived]
        enabled_n = sum(1 for c in active if c.enabled)
        ok_n = sum(1 for c in active if c.last_status == "success")
        skip_n = sum(1 for c in active if c.last_status == "skipped")
        fail_n = sum(1 for c in active if c.last_status == "failed")

        with stats_row:
            for value, label, cls in (
                (len(active), "可运行活动", "ah-stat-primary"),
                (enabled_n, "已启用", "ah-stat-positive"),
                (ok_n, "最近成功", "ah-stat-positive"),
                (skip_n, "最近跳过", "ah-stat-warning"),
                (fail_n, "最近失败", "ah-stat-negative"),
                (len(archived), "已归档", "ah-stat-primary"),
            ):
                with ui.element("div").classes(f"ah-stat {cls}"):
                    ui.label(str(value)).classes("ah-stat-value")
                    ui.label(label).classes("ah-stat-label")

        with grid:
            for card in active:
                _render_card(card)

        with archived_area:
            if archived:
                with ui.expansion(
                    f"📦 已归档 / 不可用活动（{len(archived)}）", icon="archive"
                ).classes("ah-form-section w-full"):
                    ui.label("活动到期、手动禁用或标记不可用的活动集中在此，不可启用或执行。").classes(
                        "ah-muted text-caption q-mb-sm"
                    )
                    with ui.element("div").classes("ah-activity-grid w-full"):
                        for card in archived:
                            _render_card(card)

    ui.timer(30, refresh)
    refresh()
