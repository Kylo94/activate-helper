"""执行控制：选账号 + 勾选活动，后台批量执行，实时滚动日志。"""

from __future__ import annotations

import threading
from typing import Any

from nicegui import run, ui

from app.accounts import list_accounts
from app.config import Settings
from app.ui import navigation, services

# 供看板「执行此活动」跳转时预填
_pending: dict[str, object] = {}


def request_run(account: int | None, code: str) -> None:
    """看板调用：预填执行参数并跳转。"""
    _pending["account"] = account
    _pending["code"] = code


def render(settings: Settings) -> None:
    accounts = list_accounts()
    account_ids = {a.id: f"#{a.id} {a.name}" for a in accounts}
    selected_account: dict[str, int | None] = {
        "id": accounts[0].id if accounts else None
    }
    activity_checks: dict[str, ui.checkbox] = {}
    stop_flag = threading.Event()
    running = {"active": False}
    event_queue: list[services.RunEvent] = []
    log_holder: dict[str, ui.log | None] = {"obj": None}

    ui.label("执行控制").classes("text-h6 font-bold q-pa-md")
    ui.label("选择账号与活动后开始执行；执行在后台进行，日志实时显示。").classes(
        "text-caption q-px-md opacity-70"
    )

    # 先把会被引用的函数定义好
    def refresh_activities() -> None:
        activity_area.clear()
        activity_checks.clear()
        aid = selected_account["id"]
        if not aid:
            return
        cards = services.activity_cards(aid, settings)
        with activity_area:
            for card in cards:
                activity_checks[card.code] = ui.checkbox(
                    f"{card.name}（`{card.code}`）", value=card.enabled
                ).classes("text-caption")

    def set_all(value: bool) -> None:
        for checkbox in activity_checks.values():
            checkbox.set_value(value)

    def on_account_change(event: Any) -> None:
        selected_account["id"] = event.value
        refresh_activities()

    def stop() -> None:
        stop_flag.set()
        ui.notify("已请求中止，当前活动结束后停止", type="warning")

    def on_event(event: services.RunEvent) -> None:
        # 后台线程只入队，UI 线程由 timer 消费（ui.log.push 非线程安全）
        event_queue.append(event)

    async def start() -> None:
        if running["active"]:
            ui.notify("正在执行中", type="warning")
            return
        aid = selected_account["id"]
        if not aid:
            ui.notify("请先选择账号", type="warning")
            return
        codes = [code for code, chk in activity_checks.items() if chk.value]
        if not codes:
            ui.notify("请至少勾选一个活动", type="warning")
            return
        stop_flag.clear()
        running["active"] = True
        start_btn.disable()
        stop_btn.enable()
        assert log_holder["obj"] is not None
        log_holder["obj"].clear()
        log_holder["obj"].push(f"开始执行：账号 #{aid}，共 {len(codes)} 个活动")

        tasks = [(aid, code) for code in codes]
        await run.io_bound(
            services.run_batch, tasks, settings, on_event, stop_flag.is_set
        )
        running["active"] = False
        start_btn.enable()
        stop_btn.disable()
        if log_holder["obj"]:
            log_holder["obj"].push("执行完成")

    with ui.card().classes("w-full q-mb-md"):
        with ui.row().classes("w-full gap-4 items-end flex-wrap"):
            ui.select(
                account_ids,
                value=accounts[0].id if accounts else None,
                label="账号",
                on_change=on_account_change,
            ).classes("w-64")
            ui.button("全选", icon="select_all", on_click=lambda: set_all(True)).props("flat")
            ui.button("全不选", icon="select_none", on_click=lambda: set_all(False)).props("flat")
            ui.space()
            start_btn = ui.button("开始执行", icon="play_arrow", on_click=start).props(
                "color=primary"
            )
            stop_btn = ui.button("中止", icon="stop", on_click=stop).props(
                "color=negative outline disable"
            )

        ui.separator().classes("q-my-sm")
        ui.label("活动列表").classes("text-subtitle2 font-bold")
        activity_area = ui.column().classes("w-full gap-1")

    with ui.card().classes("w-full"):
        ui.label("执行日志").classes("text-subtitle2 font-bold")
        log_holder["obj"] = ui.log(max_lines=300).classes(
            "w-full h-80 bg-grey-2 font-mono text-caption"
        )

    def drain() -> None:
        if not event_queue:
            return
        batch = list(event_queue)
        event_queue.clear()
        for event in batch:
            if log_holder["obj"]:
                log_holder["obj"].push(
                    f"[{event.elapsed}] {event.icon} {event.account} / {event.code}: "
                    f"{event.status} {event.message}"
                )

    ui.timer(0.2, drain)
    refresh_activities()

    # 处理看板跳转预填
    pending_code = _pending.pop("code", None)
    account_override = _pending.pop("account", None)
    if pending_code:
        pending_account = account_override if isinstance(account_override, int) else None
        if pending_account and pending_account != selected_account["id"]:
            selected_account["id"] = pending_account
            refresh_activities()
        if pending_code in activity_checks:
            activity_checks[pending_code].set_value(True)
        navigation.go("runner")
