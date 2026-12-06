"""执行控制：选账号 + 勾选活动，后台批量执行，终端风彩色实时日志。"""

from __future__ import annotations

import html
import threading
from typing import Any

from nicegui import run, ui

from app.accounts import list_accounts
from app.config import Settings
from app.ui import navigation, services

# 供看板「执行此活动」跳转时预填
_pending: dict[str, object] = {}

_STATUS_LOG_CLS = {
    "success": "ah-log-ok",
    "failed": "ah-log-fail",
    "error": "ah-log-fail",
    "blocked": "ah-log-warn",
    "stopped": "ah-log-warn",
    "running": "ah-log-info",
}


def request_run(account: int | None, code: str) -> None:
    """看板调用：预填执行参数并跳转。"""
    _pending["account"] = account
    _pending["code"] = code


def render(settings: Settings) -> None:
    accounts = list_accounts()
    account_ids = {a.id: f"#{a.id} {a.name}" for a in accounts}
    # 支持多选账号：一次执行 = 勾选的活动 × 每个选中账号
    selected_accounts: dict[str, list[int]] = {
        "ids": [accounts[0].id] if accounts else []
    }
    activity_checks: dict[str, ui.checkbox] = {}
    activity_names: dict[str, str] = {}
    stop_flag = threading.Event()
    running = {"active": False}
    event_queue: list[services.RunEvent] = []
    # 日志项：普通行是 HTML 字符串；任务是可展开的步骤列表对象
    log_items: list[str | dict[str, Any]] = []
    tasks: dict[str, dict[str, Any]] = {}
    # UI 元素用 holder 承载，函数先行定义、元素后建，避免前向引用
    holder: dict[str, object] = {}

    def step_icon(status: str) -> str:
        return {
            "running": "⏳",
            "success": "✅",
            "skipped": "⏭",
            "failed": "❌",
            "pending": "⚪",
        }.get(status, "·")

    def task_html(task: dict[str, Any]) -> str:
        cls = _STATUS_LOG_CLS.get(str(task["status"]), "")
        name_cls = cls or "ah-log-name"
        icon = html.escape(str(task["icon"]))
        name = html.escape(str(task["name"]))
        account = html.escape(str(task["account"]))
        message = html.escape(str(task["message"]))
        head = (
            f'<div class="ah-task-head"><span class="ah-log-time">[{task["elapsed"]}]</span> '
            f'<span class="{name_cls}">{icon} {name}</span>'
            f'<span class="ah-log-time"> · {account}</span> '
            f'<span class="{cls}">{message}</span></div>'
        )
        rows: list[str] = []
        for step in task["steps"]:
            step_cls = _STATUS_LOG_CLS.get(str(step["status"]), "")
            detail = html.escape(str(step["detail"]))
            suffix = f'<span class="ah-log-time"> · {detail}</span>' if detail else ""
            rows.append(
                f'<div class="ah-step-row"><span class="ah-step-icon {step_cls}">'
                f'{step_icon(str(step["status"]))}</span>'
                f'<span>{html.escape(str(step["label"]))}</span>{suffix}</div>'
            )
        if not rows:
            return head + '<div class="ah-step-list ah-log-time">等待步骤开始…</div>'
        return head + '<div class="ah-step-list">' + "".join(rows) + "</div>"

    def render_log() -> None:
        log_el = holder.get("log")
        if isinstance(log_el, ui.html):
            log_el.content = "".join(
                item if isinstance(item, str) else task_html(item) for item in log_items
            )

    def log(text: str, cls: str = "") -> None:
        safe = html.escape(text)
        line = f'<div class="{cls}">{safe}</div>' if cls else f"<div>{safe}</div>"
        log_items.append(line)
        if len(log_items) > 300:
            del log_items[:-300]
        render_log()

    def clear_log() -> None:
        log_items.clear()
        tasks.clear()
        render_log()

    def refresh_activities() -> None:
        area = holder.get("area")
        if not isinstance(area, ui.element):
            return
        area.clear()
        activity_checks.clear()
        aids = selected_accounts["ids"]
        if not aids:
            return
        # 活动取所有选中账号的并集；默认勾选 = 在任一账号启用的活动。
        # 已归档（禁用/不可用/时间窗全结束）的活动不展示，避免误选后白跑。
        merged: dict[str, tuple[str, bool]] = {}
        for aid in aids:
            for card in services.activity_cards(aid, settings):
                if card.archived:
                    continue
                prev = merged.get(card.code)
                # 只要有一个账号启用，默认就勾上
                merged[card.code] = (card.name, (prev[1] if prev else False) or card.enabled)
        with area:
            if not merged:
                ui.label("所选账号没有可执行的活动（已禁用/到期活动已隐藏）").classes(
                    "ah-muted text-caption q-pa-sm"
                )
            for code, (name, enabled) in merged.items():
                activity_names[code] = name
                activity_checks[code] = ui.checkbox(
                    name, value=enabled
                ).classes("text-caption").props("dense")

    def on_account_change(event: object) -> None:
        # NiceGUI multiple select 的 value 是选中 id 的列表
        value = getattr(event, "value", None)
        if isinstance(value, (list, tuple, set)):
            selected_accounts["ids"] = [int(v) for v in value]
        elif value is None:
            selected_accounts["ids"] = []
        else:
            selected_accounts["ids"] = [int(value)]
        refresh_activities()

    def set_all(value: bool) -> None:
        for checkbox in activity_checks.values():
            checkbox.set_value(value)

    def stop() -> None:
        stop_flag.set()
        ui.notify("已请求中止，当前活动结束后停止", type="warning")

    def on_event(event: services.RunEvent) -> None:
        # 后台线程只入队，UI 线程由 timer 消费（控件更新必须在事件循环线程）
        event_queue.append(event)

    async def start() -> None:
        if running["active"]:
            ui.notify("正在执行中", type="warning")
            return
        aids = selected_accounts["ids"]
        if not aids:
            ui.notify("请先选择账号（可多选）", type="warning")
            return
        codes = [code for code, chk in activity_checks.items() if chk.value]
        if not codes:
            ui.notify("请至少勾选一个活动", type="warning")
            return
        stop_btn = holder.get("stop_btn")
        start_btn = holder.get("start_btn")
        stop_flag.clear()
        running["active"] = True
        if isinstance(start_btn, ui.button):
            start_btn.disable()
        if isinstance(stop_btn, ui.button):
            stop_btn.enable()
        clear_log()
        total = len(codes) * len(aids)
        acct_desc = "、".join(account_ids.get(a, f"#{a}") for a in aids)
        log(f"▶ 开始执行：{len(aids)} 个账号 × {len(codes)} 个活动 = {total} 项", "ah-log-info")
        log(f"  账号：{acct_desc}", "ah-log-info")

        task_pairs = [(aid, code) for aid in aids for code in codes]
        await run.io_bound(
            services.run_batch, task_pairs, settings, on_event, stop_flag.is_set
        )
        # 先把后台已完成但尚未投递的事件刷进日志，再写「执行完成」
        drain()
        running["active"] = False
        if isinstance(start_btn, ui.button):
            start_btn.enable()
        if isinstance(stop_btn, ui.button):
            stop_btn.disable()
        log("✔ 执行完成", "ah-log-info")

    def drain() -> None:
        if not event_queue:
            return
        batch = list(event_queue)
        event_queue.clear()
        changed = False
        for event in batch:
            if event.kind == "step":
                task = tasks.get(event.task_id)
                if task is None:
                    continue
                steps: list[dict[str, Any]] = task["steps"]
                row = next((s for s in steps if s["label"] == event.step), None)
                if row is None:
                    steps.append(
                        {
                            "label": event.step,
                            "status": event.step_status or "running",
                            "detail": event.message,
                            "elapsed": event.elapsed,
                        }
                    )
                else:
                    row["status"] = event.step_status or row["status"]
                    if event.message:
                        row["detail"] = event.message
                    row["elapsed"] = event.elapsed
                changed = True
                continue

            if event.kind == "system" or not event.task_id:
                name = event.name or activity_names.get(event.code, event.code)
                cls = _STATUS_LOG_CLS.get(event.status, "")
                name_cls = cls or "ah-log-name"
                safe_msg = html.escape(event.message)
                log_items.append(
                    f'<div><span class="ah-log-time">[{event.elapsed}]</span> '
                    f'<span class="{name_cls}">{event.icon} {html.escape(name)}</span>'
                    f'<span class="ah-log-time"> · {html.escape(event.account)}</span> '
                    f'<span class="{cls}">{safe_msg}</span></div>'
                )
                changed = True
                continue

            task = tasks.get(event.task_id)
            if task is None:
                task = {
                    "id": event.task_id,
                    "name": event.name or activity_names.get(event.code, event.code),
                    "account": event.account,
                    "icon": event.icon,
                    "status": event.status,
                    "message": event.message,
                    "elapsed": event.elapsed,
                    "steps": [],
                }
                tasks[event.task_id] = task
                log_items.append(task)
            else:
                task.update(
                    icon=event.icon,
                    status=event.status,
                    message=event.message,
                    elapsed=event.elapsed,
                )
                if event.name:
                    task["name"] = event.name
                # 内置 Python 活动没有 JSON 步骤，补一行汇总，保证每个任务都有列表
                if not task["steps"] and event.status != "running":
                    step_status = {
                        "success": "success",
                        "skipped": "skipped",
                        "blocked": "skipped",
                        "failed": "failed",
                        "error": "failed",
                    }.get(event.status, "success")
                    task["steps"].append(
                        {
                            "label": "执行完成",
                            "status": step_status,
                            "detail": event.message,
                            "elapsed": event.elapsed,
                        }
                    )
            changed = True

        if len(log_items) > 300:
            del log_items[:-300]
        if changed:
            render_log()

    # ---------- 控制区（函数已定义，可直接绑定） ----------
    with ui.card().classes("ah-card q-pa-md w-full q-mb-md"):
        with ui.row().classes("w-full items-end gap-3 flex-wrap"):
            holder["account_select"] = ui.select(
                account_ids,
                value=selected_accounts["ids"],
                multiple=True,
                label="账号（可多选）",
                on_change=on_account_change,
            ).classes("w-64")
            ui.button("全选", icon="select_all", on_click=lambda: set_all(True)).classes(
                "ah-btn"
            ).props("flat size=sm")
            ui.button(
                "全不选", icon="check_box_outline_blank", on_click=lambda: set_all(False)
            ).classes(
                "ah-btn"
            ).props("flat size=sm")
            ui.space()
            holder["stop_btn"] = ui.button("中止", icon="stop", on_click=stop).classes(
                "ah-btn"
            ).props("color=negative outline disable")
            holder["start_btn"] = ui.button(
                "开始执行", icon="play_arrow", on_click=start
            ).classes("ah-btn").props("color=primary")

        ui.separator().classes("ah-divider q-my-md")
        with ui.row().classes("w-full items-center q-mb-sm"):
            ui.label("⚡ 选择活动").classes("ah-section-title")
            ui.space()
            ui.label("勾选要批量领取的活动，默认取看板的启用状态").classes(
                "text-caption ah-muted"
            )
        holder["area"] = ui.element("div").classes("ah-activity-grid w-full")

    # ---------- 日志区 ----------
    with ui.card().classes("ah-card q-pa-md w-full"):
        with ui.row().classes("w-full items-center"):
            ui.label("📜 执行日志").classes("ah-section-title q-mb-sm")
            ui.space()
            ui.button(
                icon="delete_sweep", on_click=clear_log
            ).props("flat dense size=sm").tooltip("清空日志")
        holder["log"] = ui.html("").classes("ah-terminal w-full")

    ui.timer(0.2, drain)
    refresh_activities()

    # 处理看板跳转预填
    pending_code = _pending.pop("code", None)
    account_override = _pending.pop("account", None)
    if pending_code:
        pending_account = account_override if isinstance(account_override, int) else None
        # 看板「执行此活动」预填：切到该账号（单选）并勾上该活动
        new_ids = [pending_account] if pending_account else selected_accounts["ids"]
        if new_ids != selected_accounts["ids"]:
            selected_accounts["ids"] = new_ids
            # 同步多选下拉的显示值
            acct_select = holder.get("account_select")
            if isinstance(acct_select, ui.select):
                acct_select.value = new_ids
            refresh_activities()
        if pending_code in activity_checks:
            activity_checks[pending_code].set_value(True)
        navigation.go("runner")
