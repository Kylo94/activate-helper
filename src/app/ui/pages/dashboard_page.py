"""工作台：活动卡片 + 勾选执行 + 实时日志，三合一。

执行账号范围由本页「运行账号」多选决定（默认全部），勾选是一份共享清单，
作用于所有运行账号；一次执行 = 每个运行账号 × 每个勾选活动，不同账号并行、
同账号内串行。卡片按活动聚合多账号结果，状态显示成功/失败份数。
卡片上的运行按钮对该活动在所有运行账号上跑；底部「开始」批量跑勾选活动。
卡片收进默认折叠的活动抽屉，标题给出可运行/已勾选/已归档数量，
避免活动多时工作台被撑得过长；抽屉展开状态在自动刷新时保留。
"""

from __future__ import annotations

import asyncio
import html
import threading
from typing import Any

from nicegui import run, ui

from app.config import Settings
from app.ui import navigation, services, session_check_card, state

_STATUS_TAG = {
    "success": ("✅ 成功", "ah-badge-positive"),
    "skipped": ("⏭ 跳过", "ah-badge-warning"),
    "failed": ("❌ 失败", "ah-badge-negative"),
    "running": ("⏳ 执行中", "ah-badge-info"),
    "blocked": ("🔒 未登录", "ah-badge-warning"),
}
_STATUS_LOG_CLS = {
    "success": "ah-log-ok",
    "failed": "ah-log-fail",
    "error": "ah-log-fail",
    "blocked": "ah-log-warn",
    "stopped": "ah-log-warn",
    "running": "ah-log-info",
}
# 浏览器端直接滚动到日志区。卡片「运行」走 asyncio.create_task 后台任务，
# 后台协程没有客户端上下文，ui.run_javascript 会失败，故用 js_handler 绑定。
_SCROLL_LOG_JS = (
    "() => document.querySelector('.ah-log-card')"
    "?.scrollIntoView({behavior: 'smooth', block: 'start'})"
)

def brief_task_message(message: str, has_steps: bool) -> str:
    """有子步骤时父节点只保留「｜」前的结论，避免与子步骤重复打印。"""
    return message.split("｜", 1)[0] if has_steps else message


# 日志只呈现用户关心的四类信息：成功/失败、领到什么、失败原因、跳过原因。
# 判断性/循环性内部步骤没有结论，不进「用户可见步骤」；真正的技术异常
# （traceback、URL、堆栈）只在明细折叠区按需展示，不占主视图。
_SETTLED_STEP_STATUSES = frozenset({"success", "skipped", "failed"})
_NOISE_PREFIXES = ("调用 ", "请求 ", "GET ", "POST ", "debug:")
_NOISE_SUBSTRINGS = ("Traceback", "File \"", "http://", "https://", "{", "}")


def is_user_visible_step(step: dict[str, Any]) -> bool:
    """步骤是否值得在主日志出现：须有终态且带可读结论，过滤纯调试文本。"""
    if str(step.get("status", "")) not in _SETTLED_STEP_STATUSES:
        return False
    detail = str(step.get("detail", "") or "").strip()
    if not detail:
        return False
    if detail.startswith(_NOISE_PREFIXES):
        return False
    if any(token in detail for token in _NOISE_SUBSTRINGS):
        return False
    return True


def user_visible_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """过滤出对用户有意义的步骤明细（有结论、非技术噪音）。"""
    return [s for s in steps if is_user_visible_step(s)]


def task_result_summary(status: str, message: str, steps: list[dict[str, Any]]) -> str:
    """一句话结论：成功说领到什么，失败说原因，跳过说原因。

    优先取任务级 message（活动层已汇总）；为空时回退到可见步骤的结论拼接。
    """
    head = brief_task_message(message or "", bool(steps))
    if head.strip():
        return head.strip()
    visible = user_visible_steps(steps)
    if not visible:
        return {"success": "领取完成", "failed": "领取失败", "skipped": "已跳过"}.get(
            status, "执行完成"
        )
    return "；".join(str(s.get("detail", "")).strip() for s in visible[:3])


def step_icon(status: str) -> str:
    return {
        "running": "⏳", "success": "✅", "skipped": "⏭",
        "failed": "❌", "pending": "⚪",
    }.get(status, "·")


def task_card_html(task: dict[str, Any]) -> str:
    """把一次任务渲染成一张结果卡：结论为折叠开关，明细在卡内展开。

    关键约定（供 UI 测试校验）：有明细时返回一个 ``<details class="ah-task">``，
    ``<summary>`` 即结论行本身，步骤明细是其内部子节点——归属不会产生歧义，
    也不再有夹在两张卡之间的独立「查看明细」文字。无明细/执行中则返回普通卡。
    """
    from app.ui import services

    status = str(task["status"])
    steps: list[dict[str, Any]] = task.get("steps", [])
    tally = services.tally_steps(steps)
    settled = status not in ("running",)
    icon, cls = services.head_display_status(status, tally, settled=settled)
    name_cls = cls or "ah-log-name"
    summary = html.escape(task_result_summary(status, str(task.get("message", "")), steps))
    if status == "running":
        summary = "正在执行…"

    stats = ""
    if settled and tally.total:
        fail_cls = "ah-stat-fail-on" if tally.failed else "ah-stat-fail"
        stats = (
            '<span class="ah-task-stats">'
            f'<span class="ah-stat-ok">✓{tally.success}</span>'
            f'<span class="ah-stat-skip">·{tally.skipped}</span>'
            f'<span class="{fail_cls}">✗{tally.failed}</span>'
            "</span>"
        )
    head_inner = (
        f'<span class="ah-log-time">{html.escape(str(task.get("elapsed", "")))}</span> '
        f'<span class="{name_cls}">{html.escape(icon)} '
        f'{html.escape(str(task.get("name", "")))}</span>'
        f'<span class="ah-log-time"> · {html.escape(str(task.get("account", "")))}</span> '
        f'<span class="ah-task-summary {cls}">{summary}</span>{stats}'
    )
    plain_head = f'<div class="ah-task"><div class="ah-task-head">{head_inner}</div></div>'

    visible = user_visible_steps(steps)
    if not visible or status == "running":
        return plain_head
    rows: list[str] = []
    for step in visible:
        step_cls = _STATUS_LOG_CLS.get(str(step["status"]), "")
        detail = html.escape(str(step["detail"]))
        rows.append(
            f'<div class="ah-step-row"><span class="ah-step-icon {step_cls}">'
            f'{step_icon(str(step["status"]))}</span>'
            f'<span>{html.escape(str(step["label"]))} · {detail}</span></div>'
        )
    return (
        '<details class="ah-task">'
        f'<summary class="ah-task-head">{head_inner}'
        f'<span class="ah-detail-hint">明细 {len(visible)}'
        '<span class="ah-chev">▾</span></span></summary>'
        f'<div class="ah-step-list">{"".join(rows)}</div>'
        "</details>"
    )


def selectable_checked(selectable: list[str], values: dict[str, bool]) -> list[str]:
    """只返回可运行且被勾选的活动 code；归档活动即使被置真也不得执行。"""
    return [code for code in selectable if values.get(code, False)]


def activity_drawer_text(active_n: int, checked_n: int, archived_n: int) -> str:
    """折叠状态下的抽屉标题：只给数量结论，展开才看卡片细节。"""
    return (
        f"🎴 活动列表（可运行 {active_n} · "
        f"已勾选 {checked_n} · 已归档 {archived_n}）"
    )


def render(settings: Settings) -> None:
    holder: dict[str, object] = {}
    cards: list[services.ActivityCard] = []
    checks: dict[str, ui.checkbox] = {}
    selectable_codes: list[str] = []  # 仅未归档活动参与全选与批量执行
    stop_flag = threading.Event()
    running = {"active": False}
    # 运行账号范围：本页多选决定，默认全部；与配置账号（若还有）彻底解耦
    run_ids: list[int] = state.run_account_ids()
    event_queue: list[services.RunEvent] = []
    # 并发执行时多个账号 worker 线程同时 on_event，drain 在 UI 线程 copy+clear，
    # 需要同一把锁保护，避免事件在 copy 与 clear 之间落入队列后被误清丢失。
    event_queue_lock = threading.Lock()
    log_items: list[str | dict[str, Any]] = []
    tasks: dict[str, dict[str, Any]] = {}

    # ---------- 日志渲染（沿用原执行控制页） ----------

    def task_html(task: dict[str, Any]) -> str:
        """委托顶层纯函数：卡片结论即折叠开关，明细在卡内展开。"""
        return task_card_html(task)

    def render_log() -> None:
        log_el = holder.get("log")
        if isinstance(log_el, ui.html):
            log_el.content = "".join(
                item if isinstance(item, str) else task_html(item) for item in log_items
            )
            # 滚动到末尾由 theme 注入的前端 MutationObserver 统一处理：
            # 服务端 ui.run_javascript 在 timer/后台任务里没有 client 上下文会静默失败。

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

    def on_event(event: services.RunEvent) -> None:
        with event_queue_lock:
            event_queue.append(event)

    def drain() -> None:
        with event_queue_lock:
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
                name = event.name or services.activity_name(event.code)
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
                    "name": event.name or services.activity_name(event.code),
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
                    icon=event.icon, status=event.status,
                    message=event.message, elapsed=event.elapsed,
                )
                if event.name:
                    task["name"] = event.name
            changed = True
        if len(log_items) > 300:
            del log_items[:-300]
        if changed:
            render_log()

    # ---------- 勾选记忆 ----------

    restoring = {"active": False}

    def update_activity_drawer_label() -> None:
        """抽屉标题只放结论：折叠时也能看清可运行/已勾选/已归档数量。"""
        drawer = holder.get("activity_drawer")
        if not isinstance(drawer, ui.expansion):
            return
        if not run_ids:
            drawer.set_text("🎴 活动列表（请先在运行账号里选择账号）")
            return
        archived_n = sum(1 for c in cards if c.archived)
        drawer.set_text(
            activity_drawer_text(
                len(selectable_codes), len(checked_codes()), archived_n
            )
        )

    def update_start_btn() -> None:
        """开始按钮写明将执行多少个活动，避免默认展开后仍不知点了什么。"""
        start_btn = holder.get("start_btn")
        if isinstance(start_btn, ui.button):
            start_btn.set_text(f"开始领取（已选 {len(checked_codes())}）")

    def persist_selection() -> None:
        if restoring["active"]:
            return
        state.remember_activities_shared(checked_codes())
        update_activity_drawer_label()
        update_start_btn()

    def checked_codes() -> list[str]:
        # 归档 / 不可用活动即使被脚本置为勾选，也不得进入批量执行
        values = {code: bool(chk.value) for code, chk in checks.items()}
        return selectable_checked(selectable_codes, values)

    # ---------- 卡片与执行 ----------

    def stop() -> None:
        stop_flag.set()
        ui.notify("已请求中止，当前活动结束后停止", type="warning")

    async def start(codes: list[str] | None = None) -> None:
        if running["active"]:
            ui.notify("正在执行中", type="warning")
            return
        if not run_ids:
            ui.notify("请先在运行账号里选择至少一个账号", type="warning")
            return
        selected = codes if codes is not None else checked_codes()
        if not selected:
            # 未勾选时自动展开并定位活动列表，减少用户来回找
            drawer = holder.get("activity_drawer")
            if isinstance(drawer, ui.expansion):
                drawer.value = True
            try:
                await ui.run_javascript(
                    "document.querySelector('.ah-activity-drawer')?.scrollIntoView("
                    "{behavior:'smooth', block:'start'})"
                )
            except RuntimeError:
                pass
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
        # 开始执行后自动把执行日志滚动到视野内，省得手动往下翻
        try:
            await ui.run_javascript(
                "document.querySelector('.ah-log-card')?.scrollIntoView("
                "{behavior:'smooth', block:'start'})"
            )
        except RuntimeError:
            pass  # 后台任务可能没有客户端上下文，滚动失败不影响执行
        acct_names = {a.id: a.name for a in services_list_accounts()}
        acct_desc = "、".join(f"#{aid} {acct_names.get(aid, '')}".strip() for aid in run_ids)
        mode = (
            "单账号串行" if len(run_ids) == 1
            else f"多账号并行（并发 {services.ACCOUNT_CONCURRENCY}）"
        )
        total = len(run_ids) * len(selected)
        log(
            f"▶ 开始执行：{len(run_ids)} 个账号 × {len(selected)} 个活动 = {total} 项 · {mode}",
            "ah-log-info",
        )
        log(f"  账号：{acct_desc}", "ah-log-info")
        log(f"  活动：{'、'.join(services.activity_name(c) for c in selected)}", "ah-log-info")
        # 每个运行账号 × 每个勾选活动；run_batch 按账号分组，同账号串行、跨账号并行
        task_pairs = [(aid, code) for aid in run_ids for code in selected]
        workers = services.ACCOUNT_CONCURRENCY if len(run_ids) > 1 else 1
        await run.io_bound(
            services.run_batch,
            task_pairs,
            settings,
            on_event,
            stop_flag.is_set,
            workers,
        )
        drain()
        running["active"] = False
        if isinstance(start_btn, ui.button):
            start_btn.enable()
        if isinstance(stop_btn, ui.button):
            stop_btn.disable()
        log("✔ 执行完成", "ah-log-info")

    def services_list_accounts() -> list[Any]:
        from app.accounts import list_accounts

        return list_accounts()

    def run_one(code: str) -> None:
        async def launch() -> None:
            await start([code])

        asyncio.create_task(launch())

    def open_settings(code: str) -> None:
        """卡片设置齿轮：直接弹对应专属设置窗，不切到活动设置页。

        有专属设置的活动才显示齿轮（见 ActivityCard.has_settings）；这里直接
        打开弹窗，省去"跳转后再点一次"的额外步骤。若账号未选或 opener 缺失，
        才降级为跳转活动设置页并选中该活动，保证入口不会失效。
        """
        from app.ui.pages import activities_page

        # 弹窗内部提供账号选择器，默认取运行账号里的第一个
        default_aid = run_ids[0] if run_ids else None
        if default_aid is not None and activities_page.open_own_settings(
            code, default_aid, settings, run_account_ids=run_ids
        ):
            return
        activities_page.request_focus(code)
        navigation.go("activities")

    def open_detail(card: services.ActivityCard) -> None:
        """卡片只留结论，完整说明与限制在弹窗里按需展示。"""
        body = holder.get("detail_body")
        dialog = holder.get("detail_dialog")
        if not isinstance(body, ui.element) or not isinstance(dialog, ui.dialog):
            return
        body.clear()
        with body:
            with ui.row().classes("w-full items-center gap-2 flex-wrap"):
                ui.label(card.name).classes("ah-detail-title")
                if card.tier == "paid":
                    ui.label("PRO").classes("ah-badge ah-badge-paid").tooltip(
                        "收费活动：授权后可拉取，已下载可用到活动结束"
                    )
                if card.one_time:
                    ui.label("一次完成").classes("ah-badge ah-badge-onetime")
                if not card.available:
                    ui.label("不可用").classes("ah-badge ah-badge-negative")
                if card.archived and card.available:
                    ui.label("已归档").classes("ah-badge ah-badge-warning")
                if card.window_status == "窗口外":
                    ui.label("窗口外").classes("ah-badge ah-badge-warning")
                if card.window_status == "已结束":
                    ui.label("已过期").classes("ah-badge ah-badge-negative")
                ui.space()
                ui.label(_STATUS_TAG.get(card.last_status, ("— 未运行", "ah-badge"))[0]).classes(
                    f"ah-badge {_STATUS_TAG.get(card.last_status, ('— 未运行', 'ah-badge'))[1]}"
                )

            with ui.column().classes("ah-detail-section"):
                ui.label("活动说明").classes("ah-detail-label")
                ui.label(card.description or "暂无说明").classes("ah-detail-text")

            if card.manual_notes:
                with ui.column().classes("ah-detail-section ah-detail-warning"):
                    ui.label("需手动完成的前置条件").classes("ah-detail-label")
                    ui.label(card.manual_notes).classes("ah-detail-text")

            if card.unavailable_reason:
                with ui.column().classes("ah-detail-section ah-detail-negative"):
                    ui.label("不可用原因").classes("ah-detail-label")
                    ui.label(card.unavailable_reason).classes("ah-detail-text")

            with ui.column().classes("ah-detail-section"):
                ui.label("有效期与上次结果").classes("ah-detail-label")
                with ui.row().classes("w-full items-center gap-4 flex-wrap"):
                    ui.label(f"有效期：{card.window_status}").classes("ah-detail-text")
                    ui.label(
                        f"上次运行：{card.last_time}" if card.last_time else "尚未运行"
                    ).classes("ah-detail-text")
                if card.last_message:
                    ui.label(card.last_message).classes("ah-detail-message").tooltip(
                        card.last_message
                    )

            if card.homepage:
                with ui.column().classes("ah-detail-section"):
                    ui.label("活动原址").classes("ah-detail-label")
                    ui.link(
                        "活动原址 ↗", target=card.homepage, new_tab=True
                    ).classes("ah-home-link").tooltip("查看官方规则与奖励详情")

            with ui.row().classes("w-full items-center gap-2 q-mt-sm"):
                run_btn = ui.button(
                    "运行", icon="play_arrow",
                    on_click=lambda _, c=card.code: run_one(c),
                ).classes("ah-btn ah-activity-run").props("flat dense color=primary")
                run_btn.on("click", js_handler=_SCROLL_LOG_JS)
                if card.archived or not card.available:
                    run_btn.disable()
                if card.has_settings:
                    ui.button(
                        "设置", icon="settings",
                        on_click=lambda _, c=card.code: open_settings(c),
                    ).classes("ah-btn").props("flat dense").tooltip(
                        f"打开「{services.own_setting_label(card.code)}」"
                    )
                ui.space()
                ui.button("关闭", on_click=dialog.close).classes("ah-btn").props("flat dense")
        dialog.open()

    def render_grid() -> None:
        area = holder.get("area")
        stats_row = holder.get("stats")
        archive_area = holder.get("archive_area")
        if (
            not isinstance(area, ui.element)
            or not isinstance(stats_row, ui.element)
            or not isinstance(archive_area, ui.element)
        ):
            return
        restoring["active"] = True
        area.clear()
        stats_row.clear()
        if isinstance(archive_area, ui.element):
            archive_area.clear()
        checks.clear()
        selectable_codes.clear()
        if not run_ids:
            with area:
                ui.label("请先在运行账号里选择账号，或到「账号」页添加").classes(
                    "ah-muted q-pa-md"
                )
            update_activity_drawer_label()
            return
        # 多账号聚合成一份共享活动清单；勾选一次对所有运行账号生效
        cards_all = services.activity_cards_merged(run_ids, settings)
        active = [c for c in cards_all if not c.archived]
        archived = [c for c in cards_all if c.archived]
        cards[:] = cards_all

        enabled_n = sum(1 for c in active if c.enabled)
        ok_n = sum(1 for c in active if c.last_status == "success")
        fail_n = sum(1 for c in active if c.last_status == "failed")
        with stats_row:
            for value, label, cls in (
                (len(active), "可运行活动", "ah-stat-primary"),
                (enabled_n, "已启用", "ah-stat-positive"),
                (ok_n, "最近成功", "ah-stat-positive"),
                (fail_n, "最近失败", "ah-stat-negative"),
                (len(archived), "已归档", "ah-stat-primary"),
            ):
                with ui.element("div").classes(f"ah-stat {cls}"):
                    ui.label(str(value)).classes("ah-stat-value")
                    ui.label(label).classes("ah-stat-label")

        remembered = state.remembered_activities_shared()
        has_selection = state.has_shared_selection()

        def render_card(card: services.ActivityCard) -> None:
            tag_text, tag_cls = _STATUS_TAG.get(card.last_status, ("— 未运行", "ah-badge"))
            state_cls = (
                "is-success" if card.last_status == "success"
                else "is-failed" if card.last_status == "failed"
                else "is-off"
            )
            grey = " ah-archived" if card.archived else ""
            # 用户主动全不选时 remembered=[]，必须尊重（不回退到全选）；
            # 只有从未保存过勾选（首次进入）才用活动的默认启用状态。
            default_checked = (card.code in remembered) if has_selection else card.enabled
            with ui.card().classes(f"ah-card ah-activity-card {state_cls}{grey}"):
                # 统一紧凑卡片：勾选 + 名称/状态 + 说明一行；说明全文、人工条件、
                # 上次结果与原址都收进「详情」弹窗，避免不同活动的卡片高度不一致。
                with ui.row().classes("ah-activity-head"):
                    chk = ui.checkbox(
                        "", value=default_checked and not card.archived,
                        on_change=lambda e: persist_selection(),
                    ).props("dense").tooltip("勾选后点「开始执行」批量领取")
                    if card.archived:
                        chk.disable()
                    checks[card.code] = chk
                    with ui.element("div").classes("ah-activity-open").on(
                        "click", lambda _, c=card: open_detail(c)
                    ):
                        with ui.column().classes("ah-activity-heading"):
                            with ui.row().classes("ah-activity-tags"):
                                ui.label(card.name).classes("ah-activity-name")
                                if card.tier == "paid":
                                    ui.label("PRO").classes(
                                        "ah-badge ah-badge-paid"
                                    ).tooltip("收费活动：授权后可拉取，已下载可用到活动结束")
                                if card.one_time:
                                    ui.label("一次完成").classes(
                                        "ah-badge ah-badge-onetime"
                                    ).tooltip("奖励只需领取一次，重复运行只会跳过已领项")
                                if card.manual_notes:
                                    ui.label("需手动").classes(
                                        "ah-badge ah-badge-warning"
                                    ).tooltip(card.manual_notes)
                                if not card.available:
                                    ui.label("不可用").classes("ah-badge ah-badge-negative")
                                if card.archived and card.available:
                                    ui.label("已归档").classes("ah-badge ah-badge-warning")
                                if card.window_status == "窗口外":
                                    ui.label("窗口外").classes("ah-badge ah-badge-warning")
                                if card.window_status == "已结束":
                                    ui.label("已过期").classes("ah-badge ah-badge-negative")
                    ui.label(tag_text).classes(
                        f"ah-badge {tag_cls} ah-activity-status"
                    ).tooltip("点击查看上次领取详情")

                with ui.row().classes("ah-activity-meta"):
                    ui.icon("event", size="14px")
                    ui.label(card.window_status).classes(
                        "text-warning"
                        if card.window_status in ("窗口外", "已结束") else ""
                    )
                    if card.run_summary:
                        ui.label(card.run_summary).classes("ah-badge ah-badge-run-summary").tooltip(
                            "本活动在所有运行账号上的结果汇总"
                        )
                    ui.space()
                    ui.button(
                        "详情", icon="visibility",
                        on_click=lambda _, c=card: open_detail(c),
                    ).classes("ah-btn ah-activity-detail-btn").props("flat dense size=sm")

                with ui.row().classes("ah-activity-actions"):
                    run_btn = ui.button(
                        "运行", icon="play_arrow",
                        on_click=lambda _, c=card.code: run_one(c),
                    ).classes("ah-btn ah-activity-run").props("flat dense color=primary")
                    # 浏览器端滚动日志，不依赖后台任务的客户端上下文
                    run_btn.on("click", js_handler=_SCROLL_LOG_JS)
                    if card.archived or not card.available:
                        run_btn.disable()
                    if card.has_settings:
                        ui.button(
                            "设置", icon="settings",
                            on_click=lambda _, c=card.code: open_settings(c),
                        ).classes("ah-btn").props("flat dense").tooltip(
                            f"打开「{services.own_setting_label(card.code)}」"
                        )

        # 分上下两段：免费长期版（tier=free）在上，付费更新版（tier=paid）在下，
        # 中间一条横向淡分隔线。标记只用一行淡色小字，避免破坏卡片整体观感。
        free_cards = [c for c in active if c.tier != "paid"]
        update_cards = [c for c in active if c.tier == "paid"]

        def render_card_group(caption: str, group: list[services.ActivityCard]) -> None:
            if not group:
                return
            with ui.column().classes("ah-activity-col w-full"):
                ui.label(caption).classes("ah-activity-col-caption")
                with ui.element("div").classes("ah-activity-grid w-full"):
                    for card in group:
                        render_card(card)

        with area:
            render_card_group("长期有效 · 免费脚本", free_cards)
            if free_cards and update_cards:
                ui.element("div").classes("ah-activity-col-sep")
            render_card_group("更新脚本", update_cards)
        selectable_codes.extend(card.code for card in active)
        # 归档区独立于活动网格渲染：展开时不会再撑高正常卡片
        with archive_area:
            if archived:
                with ui.expansion(
                    f"📦 已归档 / 已过期 / 不可用活动（{len(archived)}）", icon="archive"
                ).classes("ah-form-section w-full q-mt-md"):
                    with ui.element("div").classes("ah-activity-grid w-full"):
                        for card in archived:
                            render_card(card)
        restoring["active"] = False
        update_activity_drawer_label()
        update_start_btn()

    def refresh() -> None:
        # 与全局运行账号范围对齐（他页可能通过 request_run 改了范围）
        synced = state.run_account_ids()
        if synced != run_ids:
            run_ids[:] = synced
            sel = holder.get("run_select")
            if isinstance(sel, ui.select):
                sel.value = run_ids
        render_grid()

    # ---------- 页面结构 ----------

    with ui.row().classes("w-full items-center gap-3 q-mb-sm flex-wrap"):
        ui.label("📊 工作台").classes("ah-title")
        ui.label("🔄 每 30 秒自动刷新 · 勾选对所有运行账号生效").classes("text-caption ah-muted")
        ui.space()
        ui.button(icon="refresh", on_click=refresh).classes("ah-btn").props(
            "flat dense"
        ).tooltip("刷新")

    # 登录态检测置顶：常用入口，复用账号页同一套三路只读探测
    session_check_card.render(settings)

    # 操作栏置顶：运行账号（多选）/ 全选 / 全不选 / 中止 / 开始执行
    def on_run_accounts_change(event: Any) -> None:
        value = getattr(event, "value", None)
        state.set_run_account_ids(value)
        run_ids[:] = state.run_account_ids()
        refresh()

    with ui.card().classes("ah-card q-pa-sm w-full q-mb-md"):
        with ui.row().classes("w-full items-center gap-2 flex-wrap"):
            ui.label("运行账号").classes("text-caption ah-muted")
            holder["run_select"] = ui.select(
                {a.id: f"#{a.id} {a.name}" for a in services_list_accounts()},
                value=run_ids,
                multiple=True,
                on_change=on_run_accounts_change,
            ).classes("ah-run-account-select").props("dense")
            ui.button("全选", icon="select_all", on_click=lambda: set_all(True)).classes(
                "ah-btn"
            ).props("flat size=sm")
            ui.button(
                "全不选", icon="check_box_outline_blank", on_click=lambda: set_all(False)
            ).classes("ah-btn").props("flat size=sm")
            ui.space()
            holder["stop_btn"] = ui.button("终止", icon="stop", on_click=stop).classes(
                "ah-btn"
            ).props("color=negative outline disable")
            holder["start_btn"] = ui.button(
                "开始领取（已选 0）", icon="play_arrow", on_click=lambda: start()
            ).classes("ah-btn").props("color=primary")

    # 活动列表默认展开：最常用的「有哪些活动可领」直接可见；日志区已收紧高度。
    # 面板本体在 refresh() 时不会重建，只清空内部区域，展开/收起状态可保留。
    with ui.expansion("🎴 活动列表", icon="unfold_more", value=True).classes(
        "ah-activity-drawer w-full"
    ) as activity_drawer:
        holder["activity_drawer"] = activity_drawer
        with ui.column().classes("w-full q-pa-sm gap-3"):
            holder["stats"] = ui.row().classes("w-full gap-3 flex-wrap")
            # 活动卡片按「免费长期版」（上）与「付费更新版」（下）纵向分区，中间横线分隔
            holder["area"] = ui.element("div").classes("ah-activity-columns w-full")
            holder["archive_area"] = ui.element("div").classes("w-full")

    # 一个全局详情弹窗：所有活动共用，避免每张卡片都挂一个隐藏弹窗。
    with ui.dialog() as detail_dialog, ui.card().classes("ah-card ah-detail-card q-pa-lg"):
        holder["detail_body"] = ui.column().classes("w-full gap-3")
    holder["detail_dialog"] = detail_dialog

    with ui.card().classes("ah-card ah-log-card q-pa-md w-full q-mt-md"):
        with ui.row().classes("w-full items-center flex-wrap gap-2"):
            ui.label("📜 执行日志").classes("ah-section-title q-mb-sm")
            ui.label("本次执行：成功/失败、领到什么、跳过与失败原因；明细可展开").classes(
                "text-caption ah-muted q-mb-sm"
            )
            ui.space()
            ui.button(
                icon="delete_sweep", on_click=clear_log
            ).props("flat dense size=sm").tooltip("清空日志")
        holder["log"] = ui.html("").classes("ah-terminal w-full")

    def set_all(value: bool) -> None:
        # 只切换可运行活动；归档 / 不可用活动的勾选框保持禁用与未勾选
        for code in selectable_codes:
            chk = checks.get(code)
            if chk is not None:
                chk.set_value(value)
        persist_selection()

    def consume_pending() -> None:
        code = _REQUESTS.pop("code", None)
        if not isinstance(code, str):
            return
        auto_start = _REQUESTS.pop("auto_start", True)
        if code in checks:
            checks[code].set_value(True)
        if not auto_start:
            return

        async def launch() -> None:
            await start([code])

        ui.timer(0.1, lambda: asyncio.create_task(launch()), once=True)

    state.subscribe(refresh)
    ui.timer(30, refresh)
    ui.timer(0.2, drain)
    ui.timer(0.2, consume_pending)
    refresh()


def request_run(account: int | None, code: str, *, auto_start: bool = True) -> None:
    """供其他页预填执行请求：指定账号时设为唯一运行账号，否则用当前运行范围。"""
    from app.ui import state as state_mod

    if account is not None:
        state_mod.set_run_account_ids([account])
    _pending_set(code, auto_start)


_REQUESTS: dict[str, object] = {}


def _pending_set(code: str, auto_start: bool) -> None:
    _REQUESTS["code"] = code
    _REQUESTS["auto_start"] = auto_start
