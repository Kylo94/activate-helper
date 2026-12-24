"""活动配置：按 JSON 结构增删改查活动定义，并支持按步骤真实调试。"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from nicegui import run, ui

from app.accounts import (
    default_config_account_id,
    list_accounts,
    sort_accounts_by_priority,
)
from app.activities import definition_store as store
from app.activities.config_loader import parse_config_text
from app.activities.debugger import ActivityDebugger, StepTrace, public_variables
from app.config import Settings
from app.db import create_session
from app.runner import RunnerError, build_activity_context
from app.ui import (
    activity_settings_dialog,
    bind_phone_settings,
    chronicle_settings,
    escort_settings,
    form_editor,
    services,
)
from app.ui import state as ui_state

_STATUS_BADGE = {
    "success": ("✅ 成功", "ah-badge-positive"),
    "failed": ("❌ 失败", "ah-badge-negative"),
    "skipped": ("⏭ 跳过", "ah-badge-warning"),
    "info": ("ℹ 提示", "ah-badge-info"),
}


def use_cached_debug_config(source: str, debug_config: dict[str, Any]) -> bool:
    """只有服务端下发的只读活动才直接用缓存配置调试。

    本地脚本活动即使有 ``debug_config`` 残留，也必须走编辑器当前文本，
    保证「未保存的改动也能调试」这一既有行为不被破坏。
    """
    return source == "remote" and bool(debug_config)

# 工作台齿轮跳转：预填要选中的活动 code，render 侧 timer 消费
_FOCUS_REQUEST: dict[str, str] = {}

# 专属设置弹窗的 opener 映射：key 与 services.ACTIVITY_OWN_SETTINGS 一一对应。
# 「哪些活动有设置」由那张注册表决定；这里只负责「怎么打开」。
# 新活动加专属设置时：注册表加一行 + 这里加一个 opener。
_OWN_SETTING_OPENERS = {
    "dnf_chronicle": chronicle_settings.open_chronicle_dialog,
    "xinyue_escort": escort_settings.open_escort_dialog,
    "dnf_bind_phone": bind_phone_settings.open_bind_phone_dialog,
}


def _opener_for(code: str) -> Any | None:
    """取活动的设置弹窗 opener：静态注册优先，否则用 schema 驱动的通用弹窗。"""
    static = _OWN_SETTING_OPENERS.get(code)
    if static is not None:
        return static
    if services.activity_settings_spec(code) is None:
        return None

    def open_dynamic(
        account_id: int,
        settings: Settings,
        on_saved: Callable[[], None] | None = None,
        account_options: dict[int, str] | None = None,
    ) -> None:
        activity_settings_dialog.open_activity_settings_dialog(
            code, account_id, settings, on_saved, account_options
        )

    return open_dynamic

# 活动设置分组图标；顺序与默认展开状态由 services.SETTING_GROUPS 统一定义
_GROUP_ICONS = {"script": "edit_note", "builtin": "lock", "disabled": "archive"}


def request_focus(code: str) -> None:
    """工作台「活动设置」入口：跳转后自动选中指定活动（脚本或固定均可）。"""
    _FOCUS_REQUEST["code"] = code


def open_own_settings(
    code: str,
    account_id: int | None,
    settings: Settings,
    on_saved: Any = None,
    run_account_ids: list[int] | None = None,
) -> bool:
    """直接打开某活动的专属设置弹窗（不切页签）。

    工作台卡片齿轮与活动设置页共用此入口：是否可设置由
    ``services.ACTIVITY_OWN_SETTINGS`` 决定，这里只查 opener 并调用。
    ``run_account_ids`` 提供时作为弹窗内账号选择器的候选，让配置账号
    与执行账号解耦（仍按账号独立保存）。返回是否成功打开。
    """
    opener = _opener_for(code)
    if opener is None:
        return False
    allowed = run_account_ids if run_account_ids else None
    ordered = sort_accounts_by_priority(list_accounts())
    if allowed is not None:
        allowed_set = set(allowed)
        ordered = [a for a in ordered if a.id in allowed_set]
    options = {a.id: f"#{a.id} {a.name}" for a in ordered}
    default_id = (
        account_id
        if account_id in options
        else default_config_account_id(ordered)
    )
    if default_id is None:
        return False
    opener(default_id, settings, on_saved, account_options=options)
    return True


def render(settings: Settings) -> None:
    """构建活动配置页；函数先行定义、UI 元素用 holder 承载。"""
    accounts = list_accounts()
    account_options = ui_state.account_options()
    state: dict[str, Any] = {
        "filename": "",
        "code": "",
        "source": "script",
        "confirm_delete": "",
        "account_id": default_config_account_id(accounts),
        "busy": False,
        "mode": "form",
        "config": {},
        "debug_config": {},
        "form_text": "",
    }
    holder: dict[str, object] = {}

    # ---------- 表单 / JSON 双模式 ----------

    def sync_form_text() -> None:
        state["form_text"] = (
            json.dumps(state["config"], ensure_ascii=False, indent=2) + "\n"
        )

    def rebuild_form() -> None:
        host = holder.get("form_host")
        if isinstance(host, ui.element):
            form_editor.render_form(host, state["config"], sync_form_text)

    def switch_mode(mode: str) -> None:
        if mode == state["mode"]:
            return
        if mode == "form":
            editor = holder.get("editor")
            text = str(editor.value) if isinstance(editor, ui.codemirror) else ""
            try:
                parsed = json.loads(text)
                if not isinstance(parsed, dict):
                    raise ValueError("根节点必须是对象")
            except (json.JSONDecodeError, ValueError) as exc:
                ui.notify(f"JSON 无法解析，请先修正源码：{exc}", type="warning")
                return
            state["config"] = parsed
            rebuild_form()
        else:
            sync_form_text()
            editor = holder.get("editor")
            if isinstance(editor, ui.codemirror):
                editor.set_value(state["form_text"])
        state["mode"] = mode
        form_host = holder.get("form_host")
        json_host = holder.get("json_host")
        if isinstance(form_host, ui.element):
            form_host.set_visibility(mode == "form")
        if isinstance(json_host, ui.element):
            json_host.set_visibility(mode == "json")
        form_btn = holder.get("form_btn")
        json_btn = holder.get("json_btn")
        if isinstance(form_btn, ui.button):
            form_btn.classes(
                add="ah-mode-active" if mode == "form" else "",
                remove="" if mode == "form" else "ah-mode-active",
            )
        if isinstance(json_btn, ui.button):
            json_btn.classes(
                add="ah-mode-active" if mode == "json" else "",
                remove="" if mode == "json" else "ah-mode-active",
            )
        status = holder.get("status")
        if isinstance(status, ui.label):
            status.text = ""

    # ---------- 定义列表 ----------

    def select_definition(filename: str) -> None:
        """兼容旧入口：按文件名选中定义；固定活动请用 select_activity。"""
        item = next(
            (i for i in services.activity_setting_items() if i.filename == filename), None
        )
        if item is None:
            ui.notify(f"未找到定义: {filename}", type="negative")
            return
        select_activity(item.code)

    def _reset_delete_confirm() -> None:
        """清除删除待确认态，恢复按钮外观。"""
        state["confirm_delete"] = ""
        btn = holder.get("delete_btn")
        if isinstance(btn, ui.button):
            btn.set_text("删除")
            btn.props("outline color=negative size=sm")

    def _cancel_delete_confirm(filename: str) -> None:
        if state["confirm_delete"] == filename:
            _reset_delete_confirm()

    def select_activity(code: str) -> None:
        """统一选中：脚本活动显示 JSON 编辑区，固定活动只显示专属参数与说明。"""
        item = next(
            (i for i in services.activity_setting_items() if i.code == code), None
        )
        if item is None:
            ui.notify(f"未找到活动: {code}", type="warning")
            return
        state["filename"] = item.filename
        state["code"] = code
        state["source"] = item.source
        _reset_delete_confirm()
        # script：可编辑可调试；remote：服务端下发的 JSON，只读但可单步调试；
        # builtin：Python 适配器，无 JSON 步骤，两者都不适用。
        editable = item.source == "script"
        debuggable = item.source in ("script", "remote")
        state["debug_config"] = item.debug_config
        editor_card = holder.get("editor_card")
        debug_card = holder.get("debug_card")
        if isinstance(editor_card, ui.card):
            editor_card.set_visibility(editable)
        if isinstance(debug_card, ui.card):
            debug_card.set_visibility(debuggable)
            if not debuggable:
                _reset_debug(quiet=True)
        title = holder.get("title")
        meta = holder.get("meta")
        if item.source == "remote":
            if isinstance(title, ui.label):
                title.text = f"{item.name} · 服务端下发（只读）"
            if isinstance(meta, ui.label):
                meta.text = (
                    f"{item.code} · 由服务端下发，可单步调试；修改请在服务端活动包发布后同步"
                    + (f" · ⚠ {item.unavailable_reason}" if item.unavailable_reason else "")
                )
                meta.classes(
                    "text-caption text-negative"
                    if item.unavailable_reason else "text-caption ah-muted"
                )
            select_cached_config(item.debug_config)
        elif item.source == "builtin":
            if isinstance(title, ui.label):
                title.text = f"{item.name} · 固定活动"
            if isinstance(meta, ui.label):
                meta.text = (
                    f"{item.code} · Python 适配器实现（无 JSON 定义可编辑）"
                    + (f" · ⚠ {item.unavailable_reason}" if item.unavailable_reason else "")
                )
                meta.classes(
                    "text-caption text-negative"
                    if item.unavailable_reason else "text-caption ah-muted"
                )
        else:
            select_script_definition(item.filename)
        status = holder.get("status")
        if isinstance(status, ui.label):
            status.text = ""
        refresh_list()
        refresh_activity_settings()

    def select_script_definition(filename: str) -> None:
        """脚本活动：读取 JSON 定义并填充表单 / 源码编辑器。"""
        try:
            text = store.read_definition(filename)
        except OSError as exc:
            ui.notify(f"读取失败: {exc}", type="negative")
            return
        state["form_text"] = text
        try:
            parsed = json.loads(text)
            state["config"] = parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            state["config"] = {}
        editor = holder.get("editor")
        if isinstance(editor, ui.codemirror):
            editor.set_value(text)
        rebuild_form()
        info = store.get_definition_info(filename)
        title = holder.get("title")
        if isinstance(title, ui.label) and info:
            title.text = f"{info.name} · {filename}"
        meta = holder.get("meta")
        if isinstance(meta, ui.label) and info:
            meta.text = (
                f"{info.engine} · {info.step_count} 步骤 · {info.request_count} 请求"
                + (f" · ⚠ {info.error}" if info.error else "")
            )
            meta.classes(
                "text-caption text-negative" if info.error else "text-caption ah-muted"
            )

    def select_cached_config(config: dict[str, Any]) -> None:
        """服务端下发的配置活动：把只读配置放进调试数据源，不写回本地定义目录。

        编辑器卡片整体隐藏，但调试面板要用同一份配置；用 ``debug_config``
        作为调试输入，避免把服务端下发的配置误存进 definitions/ 破坏缓存 hash。
        """
        state["config"] = config
        state["debug_config"] = config

    def _render_def_row(item: Any) -> None:
        selected = item.code == state["code"]
        fixed = item.source == "builtin"
        icon = "code" if fixed else ("api" if item.engine == "http" else "bolt")
        archived = item.archived
        row = ui.row().classes(
            "ah-def-row" + (" is-selected" if selected else "")
            + (" ah-def-row-archived" if archived else "")
        )
        with row:
            ui.icon(icon, size="18px").classes(
                "text-primary" if not item.error else "text-negative"
            )
            with ui.column().classes("gap-0 flex-1 min-w-0"):
                ui.label(item.name or item.code).classes("text-sm font-bold ellipsis")
                suffix = "固定活动" if fixed else item.filename
                ui.label(f"{item.code} · {suffix}").classes("ah-activity-code")
            if item.error:
                ui.icon("error", color="negative", size="16px").tooltip(item.error)
            elif archived:
                ui.icon("inventory_2", color="grey", size="16px").tooltip(
                    item.unavailable_reason or "已手动禁用 / 不可用"
                )
        row.on("click", lambda _, c=item.code: select_activity(c))

    def _render_group(
        key: str,
        label: str,
        hint: str,
        default_open: bool,
        items: list[Any],
    ) -> None:
        """渲染一个可折叠分组；选中项所在组强制展开。"""
        if not items:
            return
        selected_here = any(i.code == state["code"] for i in items)
        expansion = ui.expansion(
            f"{label}（{len(items)}）",
            icon=_GROUP_ICONS.get(key, "folder"),
        ).classes("ah-def-group w-full")
        expansion.classes(add="ah-def-group-selected" if selected_here else "")
        with expansion:
            ui.label(hint).classes("ah-muted text-caption q-mb-xs")
            for item in items:
                _render_def_row(item)
        if default_open or selected_here:
            expansion.open()

    def refresh_list() -> None:
        area = holder.get("list")
        if not isinstance(area, ui.element):
            return
        area.clear()
        items = services.activity_setting_items()
        with area:
            for key, label, hint, default_open, group_items in (
                services.group_setting_items(items)
            ):
                _render_group(key, label, hint, default_open, group_items)

    def current_text() -> str:
        if state["mode"] == "form":
            return str(state["form_text"])
        editor = holder.get("editor")
        return str(editor.value) if isinstance(editor, ui.codemirror) else ""

    def validate(quiet: bool = False) -> str:
        error = store.validate_text(current_text(), state["filename"] or "新活动")
        status = holder.get("status")
        if isinstance(status, ui.label):
            status.text = ("⚠ " + error) if error else "✓ JSON 结构与步骤校验通过"
            status.classes(
                "text-caption text-negative" if error else "text-caption text-positive"
            )
        if not quiet:
            ui.notify(
                error or "配置校验通过", type="negative" if error else "positive"
            )
        return error

    def reload_activities() -> None:
        try:
            codes = store.reload_activities()
            services.invalidate_activity_cache()
            ui.notify(f"活动定义已生效，当前共 {len(codes)} 个活动", type="positive")
            refresh_list()
        except ValueError as exc:
            ui.notify(f"重载失败：{exc}", type="negative")

    def save() -> None:
        filename = state["filename"]
        if not filename:
            ui.notify("请先选择一个活动定义", type="warning")
            return
        if validate(quiet=True):
            validate()
            return
        try:
            store.save_definition(filename, current_text())
        except ValueError as exc:
            ui.notify(f"保存失败：{exc}", type="negative")
            return
        reload_activities()
        select_definition(filename)
        ui.notify("已保存并生效", type="positive")

    def remove() -> None:
        filename = state["filename"]
        if not filename:
            return
        if state["confirm_delete"] != filename:
            state["confirm_delete"] = filename
            btn = holder.get("delete_btn")
            if isinstance(btn, ui.button):
                btn.set_text("再点确认删除")
                btn.props("color=negative size=sm")
            ui.notify("5 秒内再点一次「再点确认删除」以删除该定义文件", type="warning")
            ui.timer(5.0, lambda: _cancel_delete_confirm(filename), once=True)
            return
        try:
            store.delete_definition(filename)
        except OSError as exc:
            _reset_delete_confirm()
            ui.notify(f"删除失败：{exc}", type="negative")
            return
        state["filename"] = ""
        _reset_delete_confirm()
        state["config"] = {}
        state["form_text"] = ""
        rebuild_form()
        editor = holder.get("editor")
        if isinstance(editor, ui.codemirror):
            editor.set_value("")
        reload_activities()

    def show_create_dialog() -> None:
        dialog = ui.dialog()
        with dialog, ui.card().classes("ah-card q-pa-lg"):
            ui.label("新建活动定义").classes("ah-section-title")
            code_input = ui.input("活动 code", placeholder="my_custom_activity").classes(
                "w-full"
            )
            name_input = ui.input("中文名称", placeholder="我的自定义活动").classes("w-full")
            engine_select = ui.select(
                {"http": "HTTP 请求（通用）", "ide": "腾讯 IDE 活动"}, value="http"
            ).classes("w-full")
            hint = ui.label(
                "文件名自动用 code 生成；创建后可改动全部 JSON 字段"
            ).classes("text-caption ah-muted")

            def create() -> None:
                code = str(code_input.value or "").strip()
                name = str(name_input.value or "").strip()
                if not code or not name:
                    ui.notify("请填写 code 与名称", type="warning")
                    return
                if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", code):
                    ui.notify("code 只能用小写字母、数字、下划线和连字符", type="warning")
                    return
                filename = f"{code}.json"
                text = store.template(code, name)
                if engine_select.value == "ide":
                    payload = json.loads(text)
                    payload.update(
                        engine="ide",
                        activity_id="",
                        url="https://example.com/activity",
                    )
                    payload.pop("requests", None)
                    payload["steps"] = [
                        {
                            "flow_id": "query",
                            "label": "查询活动状态",
                            "extract": {"iRet": {"path": "iRet", "type": "int"}},
                        }
                    ]
                    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
                try:
                    store.save_definition(filename, text, create=True)
                except ValueError as exc:
                    ui.notify(f"创建失败：{exc}", type="negative")
                    return
                dialog.close()
                reload_activities()
                select_definition(filename)
                hint.text = f"已创建 {filename}"

            with ui.row().classes("w-full justify-end gap-2 q-mt-md"):
                ui.button("取消", on_click=dialog.close).props("flat")
                ui.button("创建", icon="add", on_click=create).props("color=primary")
        dialog.open()

    # ---------- 单步调试 ----------

    def on_debug_account_change(event: object) -> None:
        state["account_id"] = getattr(event, "value", None)
        refresh_activity_settings()

    def append_step(step: StepTrace) -> None:
        area = holder.get("steps")
        if not isinstance(area, ui.element):
            return
        text, badge = _STATUS_BADGE.get(step.status, (step.status, "ah-badge"))
        with area:
            with ui.card().classes(f"ah-card w-full ah-step is-{step.status}"):
                with ui.row().classes("w-full items-center gap-2"):
                    ui.label(f"#{step.index}").classes("ah-step-index")
                    ui.label(step.label).classes("font-bold text-sm flex-1")
                    ui.label(step.elapsed).classes("text-caption ah-muted")
                    ui.label(text).classes(badge)
                ui.label(step.message).classes("text-caption q-mt-xs break-all")
                if step.request is not None:
                    with ui.expansion("请求详情", icon="call_received").classes("w-full q-mt-sm"):
                        ui.code(
                            json.dumps(step.request, ensure_ascii=False, indent=2)
                        ).classes("ah-debug-code")
                if step.response:
                    with ui.expansion("响应内容", icon="call_made").classes("w-full"):
                        ui.code(step.response).classes("ah-debug-code")
                with ui.expansion("变量快照", icon="data_object").classes("w-full"):
                    ui.code(
                        json.dumps(step.variables, ensure_ascii=False, indent=2)
                    ).classes("ah-debug-code")

    def _reset_debug(*, quiet: bool = False) -> None:
        debugger = holder.get("debugger")
        if isinstance(debugger, ActivityDebugger):
            debugger.ctx.close()
        holder["debugger"] = None
        area = holder.get("steps")
        if isinstance(area, ui.element):
            area.clear()
        if not quiet:
            ui.notify("调试会话已重置", type="info")

    async def debug_start() -> None:
        state["busy"] = True
        try:
            # 服务端下发的活动只读：直接用已校验的缓存配置，不经过编辑器文本。
            # 本地脚本活动仍用当前编辑器文本，支持「未保存也能调试」。
            if use_cached_debug_config(state["source"], state.get("debug_config") or {}):
                config = state["debug_config"]
            else:
                text = current_text()
                try:
                    config = parse_config_text(text, state["filename"] or "当前配置")
                except ValueError as exc:
                    ui.notify(f"配置无效，无法调试：{exc}", type="negative")
                    return
            account_id = state["account_id"]
            if not account_id:
                ui.notify("请先选择账号", type="warning")
                return
            try:
                with create_session() as db:
                    ctx = build_activity_context(
                        db, account_id, settings, activity_code=config["code"]
                    )
                    # build_activity_context 会在首次调试时生成 device_id 并 flush，
                    # 这里必须 commit 才能持久化，否则每次调试都换一个设备指纹。
                    db.commit()
            except RunnerError as exc:
                ui.notify(str(exc), type="negative")
                return
            debugger = ActivityDebugger(config, ctx)
            debugger.prepare()
            holder["debugger"] = debugger
            area = holder.get("steps")
            if isinstance(area, ui.element):
                area.clear()
            append_step(
                StepTrace(
                    index=0,
                    label="调试会话已就绪",
                    kind="info",
                    flow_id="",
                    status="info",
                    message=(
                        f"账号 #{account_id} · 活动 {config['name']} · "
                        f"共 {len(config.get('steps') or [])} 个顶层步骤。"
                        "注意：单步执行会真实调用接口，可能产生领取副作用。"
                    ),
                    variables=public_variables(debugger.variables),
                )
            )
        finally:
            state["busy"] = False

    async def debug_next() -> None:
        debugger = holder.get("debugger")
        if not isinstance(debugger, ActivityDebugger):
            ui.notify("请先点击「开始调试」", type="warning")
            return
        if state["busy"]:
            return
        state["busy"] = True
        try:
            step = await run.io_bound(debugger.next_step)
            if step is None:
                ui.notify("调试已结束", type="info")
                return
            append_step(step)
        except Exception as exc:  # noqa: BLE001
            ui.notify(f"调试异常：{exc}", type="negative")
        finally:
            state["busy"] = False

    async def debug_all() -> None:
        debugger = holder.get("debugger")
        if not isinstance(debugger, ActivityDebugger):
            ui.notify("请先点击「开始调试」", type="warning")
            return
        if state["busy"]:
            return
        state["busy"] = True
        try:
            steps = await run.io_bound(debugger.run_all)
            for step in steps:
                append_step(step)
            ui.notify(f"调试完成，共执行 {len(steps)} 步", type="positive")
        except Exception as exc:  # noqa: BLE001
            ui.notify(f"调试异常：{exc}", type="negative")
        finally:
            state["busy"] = False

    # ---------- 活动专属参数（随当前定义 + 页内配置账号联动） ----------

    def current_code() -> str:
        # 固定活动没有 JSON config，统一用选中项 code（脚本活动由 select_activity 同步）
        return str(state.get("code") or "")

    def refresh_activity_settings() -> None:
        area = holder.get("activity_settings")
        if not isinstance(area, ui.column):
            return
        area.clear()
        # 账号维度在页内自洽：用「调试账号」下拉选中的账号，不读全局选中账号
        aid = state.get("account_id")
        if aid is None:
            with area:
                ui.label("请先在下方「调试账号」里选择账号").classes("ah-muted text-caption")
            return
        code = current_code()
        with area:
            ui.label(f"配置账号：#{aid} · 活动：{code or '未选择'}").classes(
                "ah-muted text-caption q-mb-sm"
            )
            spec = services.activity_settings_spec(code or "")
            opener = _opener_for(code or "")
            if spec is not None and opener is not None:
                ui.label(spec.description).classes("ah-muted text-caption")
                ui.button(
                    spec.label, icon="tune",
                    on_click=lambda _, o=opener, a=aid: o(a, settings, refresh_activity_settings),
                ).classes("ah-btn").props("outline size=sm")
            elif state.get("source") == "builtin":
                ui.label(
                    "该固定活动由 Python 适配器实现，无需 JSON 定义；"
                    "登录态与凭证请到「账号」页补齐。"
                ).classes("ah-muted text-caption")
            else:
                ui.label("该活动暂无专属参数，全部配置都在左侧定义里。").classes(
                    "ah-muted text-caption"
                )

    def on_global_account_change() -> None:
        # 保留订阅以兼容账号增删后的刷新，但不再用全局账号覆盖页内配置账号
        refresh_activity_settings()

    # ---------- UI 构建 ----------
    with ui.row().classes("w-full gap-4 items-start flex-wrap"):
        with ui.column().classes("ah-def-list q-pa-sm"):
            with ui.row().classes("w-full items-center q-px-sm q-mb-sm"):
                ui.label("📁 活动定义").classes("ah-section-title flex-1")
                ui.button(icon="refresh", on_click=refresh_list).props(
                    "flat dense size=sm"
                ).tooltip("刷新列表")
                ui.button(icon="add", on_click=show_create_dialog).props(
                    "flat dense size=sm color=primary"
                ).tooltip("新建活动")
            holder["list"] = ui.column().classes("w-full gap-1")

        with ui.column().classes("flex-1 min-w-[420px] gap-3"):
            editor_card = ui.card().classes("ah-card q-pa-md w-full")
            holder["editor_card"] = editor_card
            with editor_card:
                with ui.row().classes("w-full items-center gap-2 flex-wrap"):
                    holder["title"] = ui.label("选择左侧活动定义").classes("ah-title flex-1")
                    holder["form_btn"] = ui.button(
                        "表单编辑", icon="edit_note", on_click=lambda: switch_mode("form")
                    ).classes("ah-btn ah-mode-active").props("flat size=sm")
                    holder["json_btn"] = ui.button(
                        "JSON 源码", icon="code", on_click=lambda: switch_mode("json")
                    ).classes("ah-btn").props("flat size=sm")
                    ui.button("校验", icon="checklist", on_click=validate).classes(
                        "ah-btn"
                    ).props("flat size=sm")
                    ui.button("保存并生效", icon="save", on_click=save).classes(
                        "ah-btn"
                    ).props("color=primary size=sm")
                    holder["delete_btn"] = ui.button(
                        "删除", icon="delete", on_click=remove
                    ).classes("ah-btn").props("color=negative outline size=sm")
                    ui.button(
                        icon="restart_alt", on_click=reload_activities
                    ).props("flat dense size=sm").tooltip("重新加载全部定义")
                holder["meta"] = ui.label("").classes("text-caption ah-muted")
                holder["status"] = ui.label("").classes("text-caption")
                form_host = ui.element("div").classes("w-full q-mt-sm")
                holder["form_host"] = form_host
                json_host = ui.element("div").classes("w-full q-mt-sm")
                json_host.set_visibility(False)
                holder["json_host"] = json_host
                with json_host:
                    holder["editor"] = ui.codemirror(
                        "", language="JSON", line_wrapping=True
                    ).classes("ah-json-editor w-full")

            with ui.card().classes("ah-card q-pa-md w-full"):
                with ui.row().classes("w-full items-center gap-2"):
                    ui.label("⚙ 活动专属参数").classes("ah-section-title flex-1")
                holder["activity_settings"] = ui.column().classes("w-full q-mt-sm")

            debug_card = ui.card().classes("ah-card q-pa-md w-full")
            holder["debug_card"] = debug_card
            with debug_card:
                with ui.row().classes("w-full items-center gap-2 flex-wrap"):
                    ui.label("🐞 按步骤调试").classes("ah-section-title flex-1")
                    ui.select(
                        account_options,
                        value=state["account_id"],
                        label="配置 / 调试账号",
                        on_change=on_debug_account_change,
                    ).classes("w-52").tooltip(
                        "专属参数按此账号保存；调试也用此账号"
                    )
                    ui.button("开始调试", icon="play_arrow", on_click=debug_start).classes(
                        "ah-btn"
                    ).props("color=primary size=sm")
                    ui.button("下一步", icon="skip_next", on_click=debug_next).classes(
                        "ah-btn"
                    ).props("size=sm")
                    ui.button("全部执行", icon="fast_forward", on_click=debug_all).classes(
                        "ah-btn"
                    ).props("size=sm outline")
                    ui.button(icon="restart_alt", on_click=lambda: _reset_debug()).props(
                        "flat dense size=sm"
                    ).tooltip("重置调试会话")
                ui.label(
                    "⚠ 调试会真实调用接口并可能产生领取副作用；请求/响应均已脱敏，"
                    "建议逐步查看后再继续。"
                ).classes("text-caption ah-muted q-mt-xs")
                holder["steps"] = ui.column().classes("w-full gap-2 q-mt-sm")

    def consume_focus() -> None:
        code = _FOCUS_REQUEST.pop("code", None)
        if isinstance(code, str) and code:
            select_activity(code)

    ui_state.subscribe(on_global_account_change)
    refresh_list()
    # 默认选中首个分组的首个活动，避免首屏就展开默认折叠的固定/禁用组
    first_group = next(
        (g for g in services.group_setting_items(services.activity_setting_items()) if g[4]),
        None,
    )
    if first_group:
        select_activity(first_group[4][0].code)
    ui.timer(0.2, consume_focus)
