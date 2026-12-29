"""工作台：活动卡片即进度载体 + 勾选执行 + 卡片明细，三合一。

执行账号范围由本页「运行账号」多选决定（默认全部），勾选是一份共享清单，
作用于所有运行账号；一次执行 = 每个运行账号 × 每个勾选活动，不同账号并行、
同账号内串行。卡片按活动聚合多账号结果，状态显示成功/失败份数。
卡片上的运行按钮对该活动在所有运行账号上跑；底部「开始」批量跑勾选活动。
执行进度与状态直接画在活动卡片上（从左到右扫满 = 结束），顶部「明细」按钮
查看本次执行的步骤结论；下方不再有独立滚动日志区。批量执行时视口自动跟随
当前正在领取的卡片滚动。
"""

from __future__ import annotations

import html
import threading
from typing import Any

from nicegui import run, ui

from app.accounts import order_accounts
from app.config import Settings
from app.ui import navigation, services, session_check_card, state
from app.ui.async_utils import spawn

_STATUS_TAG = {
    "success": ("✅ 成功", "ah-badge-positive"),
    "skipped": ("⏭ 跳过", "ah-badge-warning"),
    "failed": ("❌ 失败", "ah-badge-negative"),
    "running": ("⏳ 执行中", "ah-badge-info"),
    "blocked": ("⚠️ 警告", "ah-badge-caution"),
}
_STATUS_LOG_CLS = {
    "success": "ah-log-ok",
    "failed": "ah-log-fail",
    "error": "ah-log-fail",
    "blocked": "ah-log-warn",
    "stopped": "ah-log-warn",
    "running": "ah-log-info",
}
# 卡片运行状态 → 视觉配色与徽章
_RUN_STATE_CLS = {
    "running": "is-running",
    "success": "is-success",
    "skipped": "is-skipped",
    "failed": "is-failed",
    "error": "is-failed",
    "blocked": "is-warning",
    "stopped": "is-skipped",
}
_RUN_STATE_TAG = {
    "running": ("⏳ 领取中", "ah-badge-info"),
    "success": ("✅ 成功", "ah-badge-positive"),
    "skipped": ("⏭ 跳过", "ah-badge-warning"),
    "failed": ("❌ 失败", "ah-badge-negative"),
    "error": ("❌ 失败", "ah-badge-negative"),
    "blocked": ("⚠️ 警告", "ah-badge-caution"),
    "stopped": ("⏹ 已中止", "ah-badge-warning"),
}
_SETTLED_RUN_STATUSES = frozenset({"success", "skipped", "failed", "error", "blocked", "stopped"})


def run_progress(status: str, steps: list[dict[str, Any]]) -> int:
    """卡片进度：终态扫满 100%，执行中按已结算步骤推进并封顶 90%。"""
    if status in _SETTLED_RUN_STATUSES:
        return 100
    settled = sum(1 for s in steps if str(s.get("status", "")) in _SETTLED_STEP_STATUSES)
    return min(90, 12 + settled * 16)


def should_blur_card(status: str, *, active: bool, in_batch: bool) -> bool:
    """仅「未领取（排队等待）」的卡片高斯模糊。

    批量领取期间：本轮涉及但尚未开始的活动（idle）模糊并显示等待动画；
    当前正在领取（running）与已经领取结束（终态）的卡片保持清晰，便于区分三者。
    """
    return bool(active and in_batch and status == "idle")


def batch_tally(
    run_state: dict[str, dict[str, Any]], codes: list[str]
) -> dict[str, int]:
    """统计本轮所有「账号 × 活动」的执行结果：成功 / 跳过 / 警告 / 失败。"""
    counts = {"success": 0, "skipped": 0, "warning": 0, "failed": 0}
    for code in codes:
        runs = (run_state.get(code) or {}).get("runs") or []
        for item in runs:
            status = str(item.get("status") or "")
            if status == "success":
                counts["success"] += 1
            elif status == "skipped":
                counts["skipped"] += 1
            elif status == "blocked":
                counts["warning"] += 1
            else:
                counts["failed"] += 1
    return counts


def batch_result_text(counts: dict[str, int]) -> str:
    """完成弹窗下方统计行：成功 X · 跳过 Y · 警告 Z · 失败 W。"""
    return (
        f"成功 {int(counts.get('success', 0))} · "
        f"跳过 {int(counts.get('skipped', 0))} · "
        f"警告 {int(counts.get('warning', 0))} · "
        f"失败 {int(counts.get('failed', 0))}"
    )


def grid_signature(
    run_ids: list[int],
    account_rows: list[object],
    checked_map: dict[str, bool],
    cards_all: list[services.ActivityCard],
) -> tuple[object, ...]:
    """工作台卡片 DOM 所需数据的完整签名；不变时跳过重建，避免每 30 秒整页重绘。"""
    return (
        tuple(run_ids),
        tuple((getattr(a, "id", 0), getattr(a, "name", "")) for a in account_rows),
        tuple(sorted(checked_map.items())),
        tuple(
            (
                c.code, c.name, c.engine, c.available, c.unavailable_reason,
                c.description, c.homepage, c.window_status, c.enabled,
                c.last_status, c.last_message, c.last_time, c.archived,
                c.manual_notes, c.tier, c.has_settings, c.run_summary,
                c.requires_manual, c.session_label, c.session_tooltip, c.session_critical,
            )
            for c in cards_all
        ),
    )


def split_enabled_groups(
    cards: list[services.ActivityCard], checked: set[str]
) -> tuple[list[services.ActivityCard], list[services.ActivityCard]]:
    """按当前启用（勾选）状态拆分活动列表：已启用在前、未启用在后。"""
    return (
        [c for c in cards if c.code in checked],
        [c for c in cards if c.code not in checked],
    )


def scroll_to_card_js(code: str) -> str:
    """浏览器端滚动到指定活动卡片（后台任务无 client 上下文时的通用写法）。"""
    safe = html.escape(code, quote=True)
    return (
        "() => document.querySelector("
        f"'.ah-card-run[data-run-code=\"{safe}\"]'"
        ")?.closest('.ah-activity-card')"
        "?.scrollIntoView({behavior:'smooth', block:'center'})"
    )


def card_run_html(
    code: str, status: str, progress: int, active: bool, *, waiting: bool = False
) -> str:
    """卡片内进度覆盖层：浅色填充层 + 底部进度条，供前端跟随滚动读取。

    ``waiting=True``（本轮尚未领取、卡片被高斯模糊）时叠加等待动画，
    让用户一眼区分「未领取 / 正在领取 / 已结束」。
    """
    safe_code = html.escape(code, quote=True)
    inner = (
        f'<div class="ah-card-fill" style="width:{progress}%"></div>'
        f'<div class="ah-card-bar"><div style="width:{progress}%"></div></div>'
        if status != "idle"
        else ""
    )
    if waiting:
        inner += (
            '<div class="ah-card-wait"><span class="ah-card-spinner"></span>'
            "<span>等待领取…</span></div>"
        )
    return (
        f'<div class="ah-card-run" data-run-code="{safe_code}" '
        f'data-status="{html.escape(status)}" data-active="{1 if active else 0}" '
        f'data-progress="{progress}">{inner}</div>'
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
        return {
            "success": "领取完成",
            "failed": "领取失败",
            "skipped": "无可领取（跳过）",
            "blocked": "登录态失效（警告）",
        }.get(status, "执行完成")
    return "；".join(str(s.get("detail", "")).strip() for s in visible[:3])


def step_icon(status: str) -> str:
    return {
        "running": "⏳", "success": "✅", "skipped": "⏭",
        "failed": "❌", "pending": "⚪",
    }.get(status, "·")


def task_card_html(task: dict[str, Any], *, open_details: bool = False) -> str:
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
    open_attr = " open" if open_details else ""
    return (
        f'<details class="ah-task"{open_attr}>'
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
    # 按活动聚合本轮运行状态：进度条、颜色与「明细」按钮都从这里同步
    run_state: dict[str, dict[str, Any]] = {}
    card_els: dict[str, dict[str, Any]] = {}
    # 本轮领取涉及的活动：未跑完的卡片高斯模糊，跑完一张亮起一张
    batch_codes: set[str] = set()
    active_code = ""
    # 定时刷新/状态订阅触发的签名：数据没变就完全不重建 DOM
    grid_state: dict[str, object] = {"sig": None, "rendered": False}

    def _sync_card(code: str) -> None:
        """把某活动的最新运行态同步到卡片 DOM（进度、配色、徽章、模糊、明细按钮）。"""
        refs = card_els.get(code)
        if refs is None:
            return
        st = run_state.get(code)
        status = str(st["status"]) if st else "idle"
        runs: list[dict[str, Any]] = st["runs"] if st else []
        last_steps = runs[-1].get("steps", []) if runs else []
        progress = run_progress(status, last_steps)
        active = bool(st and status == "running" and code == active_code)
        blurred = should_blur_card(
            status, active=running["active"], in_batch=code in batch_codes
        )
        refs["run"].classes(
            replace="ah-card-run-host" + (" is-waiting" if blurred else "")
        )
        refs["run"].content = card_run_html(
            code, status, progress, active, waiting=blurred
        )
        state_cls = _RUN_STATE_CLS.get(status, "is-off")
        refs["card"].classes(
            replace=f"{refs['base']} {state_cls}"
            + (" is-run-blurred" if blurred else "")
        )
        tag_text, tag_cls = _RUN_STATE_TAG.get(status, ("— 未运行", "ah-badge"))
        refs["badge"].set_text(tag_text)
        refs["badge"].classes(replace=f"ah-badge {tag_cls} ah-activity-status")
        visible_n = sum(len(user_visible_steps(r.get("steps", []))) for r in runs)
        refs["detail_btn"].set_text(f"明细 {visible_n}" if visible_n else "明细")
        refs["detail_btn"].classes(
            replace="ah-btn ah-activity-detail-btn"
            + (" ah-detail-ready" if visible_n else "")
        )

    def open_run_detail(code: str) -> None:
        """卡片顶部「明细」按钮：展示该活动本轮各账号的执行结论与步骤。"""
        body = holder.get("run_detail_body")
        dialog = holder.get("run_detail_dialog")
        if not isinstance(body, ui.column) or not isinstance(dialog, ui.dialog):
            return
        body.clear()
        st = run_state.get(code, {})
        runs: list[dict[str, Any]] = st.get("runs", [])
        with body:
            ui.label(f"📋 {services.activity_name(code)} · 本次执行明细").classes("ah-title")
            if not runs:
                ui.label("尚未执行；点击卡片「运行」或顶部「开始领取」后，这里会显示步骤明细。").classes(
                    "ah-muted"
                )
            else:
                for run in runs:
                    ui.html(task_card_html(run)).classes("w-full")
            with ui.row().classes("w-full justify-end q-mt-sm"):
                ui.button("关闭", on_click=dialog.close).classes("ah-btn").props("flat dense")
        dialog.open()

    def on_event(event: services.RunEvent) -> None:
        with event_queue_lock:
            event_queue.append(event)

    def drain() -> None:
        nonlocal active_code
        with event_queue_lock:
            if not event_queue:
                return
            batch = list(event_queue)
            event_queue.clear()
        prev_active = active_code
        changed_codes: set[str] = set()
        for event in batch:
            if (
                event.kind == "system"
                or not event.task_id
                or not event.code
                or event.code == "全部活动"
            ):
                continue
            code = event.code
            st = run_state.setdefault(
                code, {"status": "idle", "runs": [], "active_task_id": ""}
            )
            if event.kind == "step":
                run = next((r for r in st["runs"] if r["id"] == event.task_id), None)
                if run is None:
                    continue
                steps: list[dict[str, Any]] = run["steps"]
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
                changed_codes.add(code)
                continue
            if event.status == "running":
                st["runs"].append(
                    {
                        "id": event.task_id,
                        "name": event.name or services.activity_name(code),
                        "account": event.account,
                        "status": "running",
                        "message": event.message,
                        "elapsed": event.elapsed,
                        "steps": [],
                    }
                )
                st["active_task_id"] = event.task_id
                st["status"] = "running"
                active_code = code
            else:
                run = next((r for r in st["runs"] if r["id"] == event.task_id), None)
                if run is None:
                    run = {
                        "id": event.task_id,
                        "name": event.name or services.activity_name(code),
                        "account": event.account,
                        "status": event.status,
                        "message": event.message,
                        "elapsed": event.elapsed,
                        "steps": [],
                    }
                    st["runs"].append(run)
                else:
                    run.update(
                        status=event.status, message=event.message, elapsed=event.elapsed
                    )
                    if event.name:
                        run["name"] = event.name
                if st["active_task_id"] == event.task_id:
                    st["active_task_id"] = ""
                still_running = any(r["status"] == "running" for r in st["runs"])
                st["status"] = "running" if still_running else event.status
                if not still_running and active_code == code:
                    active_code = ""
            changed_codes.add(code)
        for code in changed_codes | {prev_active, active_code}:
            if code:
                _sync_card(code)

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

    regroup_pending = {"value": False}

    def schedule_regroup() -> None:
        """勾选变化后合并重绘一次，让卡片在「已启用 / 未启用」两组间归位。"""
        if regroup_pending["value"]:
            return
        regroup_pending["value"] = True

        def do_regroup() -> None:
            # 执行中不重建卡片 DOM，避免打断进度条与滚动跟随；结束后补一次归位
            if running["active"]:
                return
            regroup_pending["value"] = False
            render_grid()

        ui.timer(0.05, do_regroup, once=True)

    def persist_selection() -> None:
        if restoring["active"]:
            return
        codes = checked_codes()
        state.remember_activities_shared(codes)
        # 共享勾选同时写回数据库启用表，定时任务/CLI 与工作台读同一份活动清单
        services.sync_enabled_activities(codes)
        update_activity_drawer_label()
        update_start_btn()
        schedule_regroup()

    def checked_codes() -> list[str]:
        # 归档 / 不可用活动即使被脚本置为勾选，也不得进入批量执行
        values = {code: bool(chk.value) for code, chk in checks.items()}
        return selectable_checked(selectable_codes, values)

    # ---------- 卡片与执行 ----------

    def stop() -> None:
        stop_flag.set()
        ui.notify("已请求中止，当前活动结束后停止", type="warning")

    async def start(codes: list[str] | None = None) -> None:
        nonlocal active_code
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
        # 清空上一轮卡片进度与明细，让本轮从 0 开始逐张扫过；
        # 本轮涉及的活动全部先模糊，跑完一张去掉一张的模糊
        run_state.clear()
        batch_codes.clear()
        batch_codes.update(selected)
        active_code = ""
        for code in selected:
            _sync_card(code)
        # 先把首张待执行卡片带到视野中央，之后由前端 observer 跟随当前卡片
        try:
            await ui.run_javascript(f"({scroll_to_card_js(selected[0])})()")
        except RuntimeError:
            pass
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
        active_code = ""
        running["active"] = False
        batch_codes.clear()
        # 本轮所有勾选活动都要重绘一次，确保异常/无事件的活动不残留模糊
        for code in set(run_state) | set(selected):
            _sync_card(code)
        if regroup_pending["value"]:
            regroup_pending["value"] = False
            render_grid()
        if isinstance(start_btn, ui.button):
            start_btn.enable()
        if isinstance(stop_btn, ui.button):
            stop_btn.disable()
        show_batch_result(batch_tally(run_state, selected))

    def services_list_accounts() -> list[Any]:
        from app.accounts import list_accounts

        return list_accounts()

    def run_one(code: str) -> None:
        async def launch() -> None:
            await start([code])

        spawn(launch())

    def open_settings(code: str) -> None:
        """卡片设置齿轮：直接弹对应专属设置窗，不切到活动设置页。

        有专属设置的活动才显示齿轮（见 ActivityCard.has_settings）；这里直接
        打开弹窗，省去"跳转后再点一次"的额外步骤。若账号未选或 opener 缺失，
        才降级为跳转活动设置页并选中该活动，保证入口不会失效。
        """
        from app.ui.pages import activities_page

        # 弹窗账号选择器按「大号优先、否则创建顺序」排序并取首个作为默认配置账号
        if activities_page.open_own_settings(
            code, None, settings, run_account_ids=run_ids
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
                if card.session_label:
                    session_cls = (
                        "ah-badge-session-critical"
                        if card.session_critical
                        else "ah-badge-session"
                    )
                    ui.label(card.session_label).classes(
                        f"ah-badge {session_cls}"
                    ).tooltip(card.session_tooltip or card.session_label)
                if card.requires_manual:
                    ui.label("需手动").classes("ah-badge ah-badge-warning").tooltip(
                        card.manual_notes or "部分步骤需用户手动完成"
                    )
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
                    ui.label("补充说明与前置条件").classes("ah-detail-label")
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
                run_btn.on("click", js_handler=scroll_to_card_js(card.code))
                if card.archived or not card.available:
                    run_btn.disable()
                if card.has_settings:
                    ui.button(
                        "设置", icon="settings",
                        on_click=lambda _, c=card.code: open_settings(c),
                    ).classes("ah-btn ah-activity-settings").props("flat dense").tooltip(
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
        # 多账号聚合成一份共享活动清单（一次批量 SQL 取最新记录）；
        # 勾选一次对所有运行账号生效
        cards_all = services.activity_cards_merged(run_ids, settings) if run_ids else []
        active = [c for c in cards_all if not c.archived]
        archived = [c for c in cards_all if c.archived]

        remembered = state.remembered_activities_shared()
        has_selection = state.has_shared_selection()
        if run_ids and has_selection:
            # 已保存的共享勾选回填到数据库：老用户升级后无需重新勾选，
            # 定时任务/CLI 也能立即拿到与工作台一致的启用活动。
            services.sync_enabled_activities(
                [
                    c.code
                    for c in active
                    if c.available and c.code in remembered
                ]
            )
        # 分组与勾选严格同源：勾选即启用，取消勾选即归入未启用；
        # 用户主动全不选时 remembered=[] 必须尊重，只有首次进入才用活动默认启用状态。
        checked_map = {
            c.code: ((c.code in remembered) if has_selection else c.enabled)
            and not c.archived
            for c in active
        }
        signature = grid_signature(run_ids, account_rows, checked_map, cards_all)
        if grid_state["rendered"] and grid_state["sig"] == signature:
            return
        grid_state["sig"] = signature
        grid_state["rendered"] = True

        restoring["active"] = True
        area.clear()
        stats_row.clear()
        if isinstance(archive_area, ui.element):
            archive_area.clear()
        checks.clear()
        card_els.clear()
        selectable_codes.clear()
        if not run_ids:
            with area:
                ui.label("请先在运行账号里选择账号，或到「账号」页添加").classes(
                    "ah-muted q-pa-md"
                )
            update_activity_drawer_label()
            return
        cards[:] = cards_all

        enabled_n = sum(1 for v in checked_map.values() if v)
        ok_n = sum(1 for c in active if c.last_status == "success")
        skip_n = sum(1 for c in active if c.last_status == "skipped")
        warn_n = sum(1 for c in active if c.last_status == "blocked")
        fail_n = sum(1 for c in active if c.last_status == "failed")
        with stats_row:
            for value, label, cls in (
                (len(active), "可运行活动", "ah-stat-primary"),
                (enabled_n, "已启用", "ah-stat-positive"),
                (ok_n, "最近成功", "ah-stat-positive"),
                (skip_n, "最近跳过", "ah-stat-warning"),
                (warn_n, "最近警告", "ah-stat-warning"),
                (fail_n, "最近失败", "ah-stat-negative"),
                (len(archived), "已归档", "ah-stat-primary"),
            ):
                with ui.element("div").classes(f"ah-stat {cls}"):
                    ui.label(str(value)).classes("ah-stat-value")
                    ui.label(label).classes("ah-stat-label")

        def render_card(card: services.ActivityCard) -> None:
            tag_text, tag_cls = _STATUS_TAG.get(card.last_status, ("— 未运行", "ah-badge"))
            state_cls = (
                "is-success" if card.last_status == "success"
                else "is-failed" if card.last_status == "failed"
                else "is-off"
            )
            grey = " ah-archived" if card.archived else ""
            base_cls = f"ah-card ah-activity-card{grey}"
            with ui.card().classes(f"{base_cls} {state_cls}") as card_el:
                # 进度覆盖层：从左到右扫满卡片即本活动执行结束；兼作滚动跟随锚点
                run_host = ui.html("").classes("ah-card-run-host")
                # 统一紧凑卡片：勾选 + 名称/状态 + 说明一行；说明全文、人工条件、
                # 上次结果与原址都收进「详情」弹窗，避免不同活动的卡片高度不一致。
                with ui.row().classes("ah-activity-head"):
                    chk = ui.checkbox(
                        "", value=checked_map.get(card.code, False),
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
                                if card.session_label:
                                    session_cls = (
                                        "ah-badge-session-critical"
                                        if card.session_critical
                                        else "ah-badge-session"
                                    )
                                    ui.label(card.session_label).classes(
                                        f"ah-badge {session_cls}"
                                    ).tooltip(
                                        card.session_tooltip or card.session_label
                                    )
                                if card.requires_manual:
                                    ui.label("需手动").classes(
                                        "ah-badge ah-badge-warning"
                                    ).tooltip(
                                        card.manual_notes or "部分步骤需用户手动完成"
                                    )
                                if not card.available:
                                    ui.label("不可用").classes("ah-badge ah-badge-negative")
                                if card.archived and card.available:
                                    ui.label("已归档").classes("ah-badge ah-badge-warning")
                                if card.window_status == "窗口外":
                                    ui.label("窗口外").classes("ah-badge ah-badge-warning")
                                if card.window_status == "已结束":
                                    ui.label("已过期").classes("ah-badge ah-badge-negative")
                    with ui.column().classes("ah-activity-head-right"):
                        status_badge = ui.label(tag_text).classes(
                            f"ah-badge {tag_cls} ah-activity-status"
                        ).tooltip("点击查看上次领取详情")
                        detail_btn = ui.button(
                            "明细", icon="list_alt",
                            on_click=lambda _, c=card.code: open_run_detail(c),
                        ).classes("ah-btn ah-activity-detail-btn").props(
                            "flat dense size=sm"
                        ).tooltip("查看本次执行的步骤明细")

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
                    if card.archived or not card.available:
                        run_btn.disable()
                    if card.has_settings:
                        ui.button(
                            "设置", icon="settings",
                            on_click=lambda _, c=card.code: open_settings(c),
                        ).classes("ah-btn ah-activity-settings").props("flat dense").tooltip(
                            f"打开「{services.own_setting_label(card.code)}」"
                        )
                card_els[card.code] = {
                    "card": card_el,
                    "run": run_host,
                    "badge": status_badge,
                    "detail_btn": detail_btn,
                    "base": base_cls,
                }
                _sync_card(card.code)

        # 分上下两段：已启用（勾选）在上、未启用在下，中间一条横向淡分隔线；
        # 标记只用一行淡色小字，避免破坏卡片整体观感。分组与「开始领取」范围一致。
        enabled_cards, disabled_cards = split_enabled_groups(
            active, {code for code, checked in checked_map.items() if checked}
        )

        def render_card_group(caption: str, group: list[services.ActivityCard]) -> None:
            if not group:
                return
            with ui.column().classes("ah-activity-col w-full"):
                ui.label(caption).classes("ah-activity-col-caption")
                with ui.element("div").classes("ah-activity-grid w-full"):
                    for card in group:
                        render_card(card)

        with area:
            render_card_group("已启用", enabled_cards)
            if enabled_cards and disabled_cards:
                ui.element("div").classes("ah-activity-col-sep")
            render_card_group("未启用", disabled_cards)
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
        new_rows = order_accounts(services_list_accounts())
        if (
            [(a.id, a.name) for a in new_rows] != [(a.id, a.name) for a in account_rows]
            or not isinstance(holder.get("run_account_checks"), dict)
        ):
            account_rows[:] = new_rows
            render_run_account_checks()
        else:
            sync_run_account_checks()
        render_grid()

    # ---------- 页面结构 ----------

    with ui.row().classes("w-full items-center gap-3 q-mb-sm flex-wrap"):
        ui.label("📊 工作台").classes("ah-title")
        ui.label("🔄 每 30 秒自动刷新 · 勾选对所有运行账号生效").classes("text-caption ah-muted")
        ui.space()
        ui.button(icon="refresh", on_click=refresh).classes("ah-btn").props(
            "flat dense"
        ).tooltip("刷新")

    # 登录态检测置顶：常用入口，复用账号页同一套只读探测
    session_check_card.render(settings)

    # 操作栏置顶：执行账号勾选（内联复选框）/ 全选 / 全不选 / 中止 / 开始执行
    # 与账号页拖拽保存的顺序一致
    account_rows = order_accounts(services_list_accounts())
    syncing_run_accounts = {"active": False}

    def apply_run_accounts(value: list[int]) -> None:
        state.set_run_account_ids(value)
        run_ids[:] = state.run_account_ids()
        refresh()

    def sync_run_account_checks() -> None:
        checks = holder.get("run_account_checks")
        if not isinstance(checks, dict):
            return
        syncing_run_accounts["active"] = True
        try:
            for aid, chk in checks.items():
                if isinstance(chk, ui.checkbox):
                    chk.value = aid in run_ids
        finally:
            syncing_run_accounts["active"] = False

    def render_run_account_checks() -> None:
        area = holder.get("run_account_area")
        if not isinstance(area, ui.element):
            return
        area.clear()
        run_checks: dict[int, ui.checkbox] = {}
        syncing_run_accounts["active"] = True
        try:
            with area:
                if not account_rows:
                    ui.label("还没有账号，请先到「账号」页添加").classes(
                        "text-caption ah-muted"
                    )
                for account in account_rows:
                    with ui.element("div").classes("ah-run-account-chip"):
                        run_checks[account.id] = ui.checkbox(
                            f"{account.name} #{account.id}",
                            value=account.id in run_ids,
                            on_change=lambda e, aid=account.id: on_run_check(
                                aid, bool(e.value)
                            ),
                        ).props("dense").tooltip(
                            f"勾选后下方「开始领取」会给「{account.name}」执行；可多选"
                        )
        finally:
            syncing_run_accounts["active"] = False
        holder["run_account_checks"] = run_checks

    def on_run_check(aid: int, checked: bool) -> None:
        if syncing_run_accounts["active"]:
            return
        chosen = [i for i in run_ids if i != aid]
        if checked:
            chosen.insert(0, aid)
        apply_run_accounts(chosen)

    with ui.card().classes("ah-card q-pa-sm w-full q-mb-md"):
        with ui.row().classes("w-full items-center gap-2 flex-wrap"):
            ui.label("执行账号").classes("text-sm font-bold")
            ui.label("勾选后下方「开始领取」只对选中的账号执行").classes(
                "text-caption ah-muted"
            )
        holder["run_account_area"] = ui.element("div").classes(
            "ah-run-account-list w-full q-mt-xs"
        )
        with ui.row().classes("w-full items-center gap-2 flex-wrap q-mt-sm"):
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

    # 活动列表默认展开：最常用的「有哪些活动可领」直接可见；进度与结果都在卡片上。
    # 面板本体在 refresh() 时不会重建，只清空内部区域，展开/收起状态可保留。
    with ui.expansion("🎴 活动列表", icon="unfold_more", value=True).classes(
        "ah-activity-drawer w-full"
    ) as activity_drawer:
        holder["activity_drawer"] = activity_drawer
        with ui.column().classes("w-full q-pa-sm gap-3"):
            holder["stats"] = ui.row().classes("w-full gap-3 flex-wrap")
            # 活动卡片按「已启用」（上）与「未启用」（下）纵向分区，中间横线分隔
            holder["area"] = ui.element("div").classes("ah-activity-columns w-full")
            holder["archive_area"] = ui.element("div").classes("w-full")

    # 一个全局详情弹窗：所有活动共用，避免每张卡片都挂一个隐藏弹窗。
    with ui.dialog() as detail_dialog, ui.card().classes("ah-card ah-detail-card q-pa-lg"):
        holder["detail_body"] = ui.column().classes("w-full gap-3")
    holder["detail_dialog"] = detail_dialog

    # 明细弹窗：卡片顶部「明细」按钮按需打开，取代原来的全局日志区
    with ui.dialog() as run_detail_dialog, ui.card().classes(
        "ah-card ah-detail-card q-pa-lg"
    ).style("max-width:760px"):
        holder["run_detail_body"] = ui.column().classes("w-full gap-2")
    holder["run_detail_dialog"] = run_detail_dialog

    # 领取完成弹窗：所有勾选活动执行完毕后统一提示成功/跳过/失败数量
    with ui.dialog() as result_dialog, ui.card().classes(
        "ah-card ah-result-card q-pa-lg"
    ).style("min-width:min(360px, 88vw)"):
        ui.label("所有都已经完成").classes("ah-detail-title")
        holder["result_stats"] = ui.label("").classes("ah-result-stats")
        with ui.row().classes("w-full justify-end q-mt-sm"):
            ui.button("知道了", on_click=result_dialog.close).classes("ah-btn").props(
                "flat dense"
            )
    holder["result_dialog"] = result_dialog

    def show_batch_result(counts: dict[str, int]) -> None:
        """弹出本轮领取完成汇总（成功 / 跳过 / 失败）。"""
        dialog = holder.get("result_dialog")
        stats = holder.get("result_stats")
        if not isinstance(dialog, ui.dialog):
            return
        if isinstance(stats, ui.label):
            stats.set_text(batch_result_text(counts))
        dialog.open()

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

        ui.timer(0.1, launch, once=True)

    state.subscribe(refresh)
    ui.timer(30, refresh)
    ui.timer(0.4, drain)
    ui.timer(0.4, consume_pending)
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
