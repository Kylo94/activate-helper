"""活动配置：按 JSON 结构增删改查活动定义，并支持按步骤真实调试。"""

from __future__ import annotations

import json
import queue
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
from app.activities.platform.flow import describe_flow
from app.config import Settings
from app.db import create_session
from app.runner import RunnerError, build_activity_context
from app.ui import (
    activity_settings_dialog,
    activity_wizard_dialog,
    escort_settings,
    form_editor,
    script_guide,
    services,
)
from app.ui import state as ui_state
from app.ui.dialogs import root_dialog

_STATUS_BADGE = {
    "success": ("✅ 成功", "ah-badge-positive"),
    "failed": ("❌ 失败", "ah-badge-negative"),
    "skipped": ("⏭ 跳过", "ah-badge-warning"),
    "info": ("ℹ 提示", "ah-badge-info"),
}
_FLOW_STATUS_BADGE = {
    "pending": ("待执行", "ah-badge"),
    "running": ("⏳ 进行中", "ah-badge-info"),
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
# 「哪些活动有设置」由注册表（静态表 + 活动 schema）决定；这里只负责「怎么打开」。
# 未在表里的活动统一走 schema 驱动的通用设置弹窗（见 ui/activity_settings_dialog.py）。
_OWN_SETTING_OPENERS = {
    "xinyue_escort": escort_settings.open_escort_dialog,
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
        "query": "",
    }
    holder: dict[str, object] = {}

    # ---------- 表单 / JSON 双模式 ----------

    def sync_form_text() -> None:
        state["form_text"] = (
            json.dumps(state["config"], ensure_ascii=False, indent=2) + "\n"
        )
        refresh_flow(state["config"])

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
        refresh_editor_view()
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

    # ---------- 完整流程预览 / 实时状态 ----------

    def refresh_flow(config: dict[str, Any] | None = None) -> None:
        """按当前配置重绘「完整流程」：每个流程节点是独立可折叠项。"""
        area = holder.get("flow")
        if not isinstance(area, ui.element):
            return
        if config is None:
            try:
                config = json.loads(current_text())
            except (ValueError, json.JSONDecodeError):
                config = {}
        try:
            nodes = describe_flow(config if isinstance(config, dict) else {})
        except Exception:  # noqa: BLE001  配置编辑中的半成品不打断编辑
            nodes = []
        rows: list[dict[str, Any]] = []
        area.clear()
        with area:
            if not nodes:
                ui.label("解析配置后，这里会按顺序列出脚本的完整流程").classes(
                    "ah-muted text-caption q-pa-xs"
                )
            for node in nodes:
                order = str(node["order"])
                base = str(node["label"])
                depth = max(0, min(int(node.get("depth") or 0), 2))
                kind = str(node["kind"])
                icon = "bolt" if kind in ("op", "query") else "settings"
                with ui.expansion(
                    f"{order}  {base}", icon=icon, value=False
                ).classes("ah-flow-row w-full").props(
                    f'data-depth="{depth}"'
                ) as row:
                    with ui.row().classes("w-full items-center gap-2 flex-wrap q-mb-xs"):
                        if kind not in ("op", "query"):
                            access_text = "本地处理"
                        else:
                            access_text = "只读" if node["readonly"] else "写操作"
                        ui.label(access_text).classes("ah-badge")
                        badge = ui.label("待执行").classes("ah-badge")
                        detail = f"类型：{kind}"
                        if node.get("flow_id"):
                            detail += f" · 流程 ID：{node['flow_id']}"
                        ui.label(detail).classes("text-caption ah-muted")
                    ui.label(
                        "展开/收起此流程；执行时实时显示状态，调试步骤详情见下方记录。"
                    ).classes("text-caption ah-muted")
                rows.append(
                    {
                        "base": base,
                        "order": order,
                        "title_el": row,
                        "badge": badge,
                        "row": row,
                        "status": "pending",
                    }
                )
        holder["flow_rows"] = rows

    def _apply_flow_status(row: dict[str, Any], status: str) -> None:
        base = row["base"]
        order = str(row.get("order") or "")
        title_el = row["title_el"]
        if status == "running":
            shown = base if base.startswith("正在") else f"正在{base}"
        else:
            shown = base
        title_el.set_text(f"{order}  {shown}" if order else shown)
        text, badge_cls = _FLOW_STATUS_BADGE.get(status, (status, "ah-badge"))
        badge = row["badge"]
        badge.text = text
        badge.classes(replace=f"ah-badge {badge_cls}")
        row["status"] = status
        row["row"].classes(
            remove="is-running is-success is-failed is-skipped is-info is-pending",
            add=f"is-{status}",
        )

    def mark_flow(label: str, status: str) -> None:
        """把流程里对应步骤标记为进行中/完成/跳过/失败（按标签匹配）。"""
        rows = holder.get("flow_rows")
        if not isinstance(rows, list):
            return
        target: dict[str, Any] | None = None
        if status == "running":
            for row in rows:
                if row["base"] == label and row["status"] in ("pending", "running"):
                    target = row
                    break
        else:
            for row in rows:
                if row["base"] == label and row["status"] == "running":
                    target = row
                    break
            if target is None:
                for row in rows:
                    if row["base"] == label and row["status"] == "pending":
                        target = row
                        break
        if target is not None:
            _apply_flow_status(target, status)

    def reset_flow_status() -> None:
        rows = holder.get("flow_rows")
        if isinstance(rows, list):
            for row in rows:
                _apply_flow_status(row, "pending")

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

    def _set_visible(key: str, visible: bool) -> None:
        el = holder.get(key)
        if isinstance(el, ui.element):
            el.set_visibility(visible)

    def refresh_editor_view() -> None:
        """按脚本来源与编辑模式切换编辑区与操作按钮，不同来源只露出可用操作。"""
        source = str(state.get("source") or "script")
        editable = source == "script"
        debuggable = source in ("script", "remote")
        _set_visible("form_host", editable and state["mode"] == "form")
        _set_visible("json_host", source in ("script", "remote"))
        _set_visible("info_host", source == "builtin")
        _set_visible("mode_seg", editable)
        _set_visible("validate_btn", editable)
        _set_visible("save_btn", editable)
        _set_visible("delete_btn", editable)
        _set_visible("duplicate_btn", source in ("script", "remote"))
        dup = holder.get("duplicate_btn")
        if isinstance(dup, ui.button):
            dup.set_text("另存为副本" if source == "script" else "复制到本地脚本")
        _set_visible("debug_card", debuggable)
        editor = holder.get("editor")
        if isinstance(editor, ui.codemirror):
            if editable:
                editor.enable()
            else:
                editor.disable()

    def select_activity(code: str) -> None:
        """统一选中：脚本可编辑可调试；服务端下发只读可复制；固定活动只读说明。"""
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
        state["debug_config"] = item.debug_config
        state["mode"] = "form" if item.source == "script" else "json"
        badge = holder.get("source_badge")
        if isinstance(badge, ui.label):
            if item.source == "script":
                badge.text = "本地脚本"
                badge.classes(replace="ah-badge ah-badge-primary")
            elif item.source == "remote":
                badge.text = "服务端下发 · 只读"
                badge.classes(replace="ah-badge ah-badge-info")
            else:
                badge.text = "固定活动 · Python"
                badge.classes(replace="ah-badge")
        title = holder.get("title")
        meta = holder.get("meta")
        if item.source == "remote":
            select_cached_config(item.debug_config)
            if isinstance(title, ui.label):
                title.text = item.name or item.code
            if isinstance(meta, ui.label):
                meta.text = (
                    f"{item.code} · 服务端下发，可单步调试；点「复制到本地脚本」可改后另存"
                    + (f" · ⚠ {item.unavailable_reason}" if item.unavailable_reason else "")
                )
                meta.classes(
                    "text-caption text-negative"
                    if item.unavailable_reason
                    else "text-caption ah-muted"
                )
        elif item.source == "builtin":
            if isinstance(title, ui.label):
                title.text = item.name or item.code
            if isinstance(meta, ui.label):
                meta.text = (
                    f"{item.code} · Python 适配器实现，无 JSON 定义可编辑"
                    + (f" · ⚠ {item.unavailable_reason}" if item.unavailable_reason else "")
                )
                meta.classes(
                    "text-caption text-negative"
                    if item.unavailable_reason
                    else "text-caption ah-muted"
                )
        else:
            select_script_definition(item.filename)
        refresh_editor_view()
        _reset_debug(quiet=True)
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
        refresh_flow(state["config"])
        editor = holder.get("editor")
        if isinstance(editor, ui.codemirror):
            editor.enable()
            editor.set_value(text)
        rebuild_form()
        info = store.get_definition_info(filename)
        title = holder.get("title")
        if isinstance(title, ui.label) and info:
            title.text = info.name or filename
        meta = holder.get("meta")
        if isinstance(meta, ui.label) and info:
            meta.text = (
                f"{filename} · {info.engine} · {info.step_count} 步骤 · {info.request_count} 请求"
                + (f" · ⚠ {info.error}" if info.error else "")
            )
            meta.classes(
                "text-caption text-negative" if info.error else "text-caption ah-muted"
            )

    def select_cached_config(config: dict[str, Any]) -> None:
        """服务端下发的配置活动：只读放进 JSON 编辑器与调试数据源，不写回本地定义目录。

        避免把服务端下发的配置误存进 definitions/ 破坏缓存 hash；用户想改就点
        「复制到本地脚本」，另存为本地脚本后再编辑保存。
        """
        state["config"] = config
        state["debug_config"] = config
        refresh_flow(config)
        editor = holder.get("editor")
        if isinstance(editor, ui.codemirror):
            editor.disable()
            editor.set_value(json.dumps(config, ensure_ascii=False, indent=2) + "\n")

    def duplicate_current() -> None:
        """把当前脚本另存为本地副本（服务端下发脚本则复制到本地），改起最省事。"""
        source = str(state.get("source") or "")
        if source == "builtin":
            return
        try:
            if source == "remote":
                data = dict(state.get("debug_config") or {})
            else:
                parsed = json.loads(current_text())
                if not isinstance(parsed, dict):
                    raise ValueError("根节点必须是对象")
                data = parsed
            if not data.get("code"):
                raise ValueError("缺少 code 字段")
        except (ValueError, json.JSONDecodeError) as exc:
            ui.notify(f"无法复制：{exc}", type="negative")
            return
        taken = {item.code for item in services.activity_setting_items()}
        base = f"{data['code']}_copy"
        code = base
        serial = 2
        while code in taken:
            code = f"{base}{serial}"
            serial += 1
        data["code"] = code
        base_name = str(data.get("name") or data["code"]).strip() or code
        data["name"] = f"{base_name}（副本）"
        text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        filename = f"{code}.json"
        try:
            store.save_definition(filename, text, create=True)
        except ValueError as exc:
            ui.notify(f"复制失败：{exc}", type="negative")
            return
        reload_activities()
        select_definition(filename)
        ui.notify(f"已创建本地脚本 {filename}，改完记得「保存并生效」", type="positive")

    def _render_def_row(item: Any) -> None:
        selected = item.code == state["code"]
        fixed = item.source == "builtin"
        icon = "lock" if fixed else ("api" if item.engine == "http" else "bolt")
        archived = item.archived
        row_cls = "ah-def-row"
        if selected:
            row_cls += " is-selected"
        if archived:
            row_cls += " ah-def-row-archived"
        if item.error:
            row_cls += " ah-def-row-error"
        row = ui.row().classes(row_cls)
        with row:
            with ui.element("span").classes("ah-def-icon"):
                ui.icon(icon, size="16px")
            with ui.column().classes("gap-0 flex-1 min-w-0"):
                ui.label(item.name or item.code).classes("text-sm font-bold ellipsis")
                suffix = "固定活动" if fixed else (item.filename or item.code)
                ui.label(suffix).classes("ah-activity-code ellipsis")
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

    def on_search(text: str) -> None:
        state["query"] = text.strip().lower()
        refresh_list()

    def refresh_list() -> None:
        area = holder.get("list")
        if not isinstance(area, ui.element):
            return
        area.clear()
        items = services.activity_setting_items()
        query = str(state.get("query") or "")
        if query:
            items = [
                item
                for item in items
                if query in f"{item.name} {item.code} {item.filename} {item.engine}".lower()
            ]
        with area:
            rendered = 0
            for key, label, hint, default_open, group_items in (
                services.group_setting_items(items)
            ):
                if not group_items:
                    continue
                rendered += 1
                _render_group(key, label, hint, default_open, group_items)
            if rendered == 0:
                ui.label("没有匹配的脚本，换个关键词或新建一个").classes(
                    "ah-muted text-caption q-pa-sm"
                )

    def current_text() -> str:
        if state["mode"] == "form":
            return str(state["form_text"])
        editor = holder.get("editor")
        return str(editor.value) if isinstance(editor, ui.codemirror) else ""

    def validate(quiet: bool = False) -> str:
        text = current_text()
        try:
            refresh_flow(json.loads(text))
        except (ValueError, json.JSONDecodeError):
            refresh_flow({})
        error = store.validate_text(text, state["filename"] or "新活动")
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

    def on_wizard_saved(filename: str) -> None:
        """实验向导保存了本地脚本：重载定义并选中新脚本。"""
        reload_activities()
        select_definition(filename)

    def show_create_dialog() -> None:
        with root_dialog() as dialog, ui.card().classes("ah-card q-pa-lg").style(
            "min-width:min(440px, 92vw)"
        ):
            ui.label("新建脚本").classes("ah-title q-mb-xs")
            ui.label(
                "先填两个名字，会按模板生成一份最小可运行的 HTTP 脚本；"
                "创建后可对照「编写指南」改请求与步骤。"
            ).classes("text-caption ah-muted q-mb-sm")
            code_input = ui.input("活动 code", placeholder="my_custom_activity").classes(
                "w-full"
            ).props("dense")
            name_input = ui.input("中文名称", placeholder="我的自定义活动").classes(
                "w-full"
            ).props("dense")
            engine_select = ui.select(
                {"http": "HTTP 请求（通用，推荐）", "ide": "腾讯 IDE 活动"}, value="http"
            ).classes("w-full").props("dense")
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
                ui.button("取消", on_click=dialog.close).classes("ah-btn").props("flat")
                ui.button("创建", icon="add", on_click=create).classes("ah-btn").props(
                    "color=primary"
                )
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

    def _show_steps_empty() -> None:
        area = holder.get("steps")
        if isinstance(area, ui.element):
            area.clear()
            with area:
                ui.label(
                    "还没有调试记录：点「开始调试」准备会话，再用「下一步」逐步执行或「全部执行」。"
                ).classes("ah-empty-hint text-caption ah-muted w-full")

    def _reset_debug(*, quiet: bool = False) -> None:
        debugger = holder.get("debugger")
        if isinstance(debugger, ActivityDebugger):
            debugger.ctx.close()
        holder["debugger"] = None
        _show_steps_empty()
        reset_flow_status()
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
            refresh_flow(config)
            reset_flow_status()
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
            mark_flow(step.label, step.status)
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
        events: queue.Queue[tuple[str, Any, Any]] = queue.Queue()
        debugger.on_start = lambda label, kind: events.put(("start", label, None))
        debugger.on_trace = lambda trace: events.put(("trace", trace, None))

        def drain() -> None:
            while True:
                try:
                    kind, payload, _ = events.get_nowait()
                except queue.Empty:
                    return
                if kind == "start":
                    mark_flow(str(payload), "running")
                elif kind == "trace":
                    trace = payload
                    append_step(trace)
                    mark_flow(trace.label, trace.status)

        timer = ui.timer(0.08, drain)
        try:
            steps = await run.io_bound(debugger.run_all)
            drain()
            ui.notify(f"调试完成，共执行 {len(steps)} 步", type="positive")
        except Exception as exc:  # noqa: BLE001
            ui.notify(f"调试异常：{exc}", type="negative")
        finally:
            try:
                timer.cancel()
            except Exception:  # noqa: BLE001
                timer.active = False
            debugger.on_start = None
            debugger.on_trace = None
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
        card = holder.get("settings_card")
        # 账号维度在页内自洽：用「调试账号」下拉选中的账号，不读全局选中账号
        aid = state.get("account_id")
        code = current_code()
        spec = services.activity_settings_spec(code or "")
        opener = _opener_for(code or "")
        # 没有专属参数的活动整张卡片隐藏，把版面留给编辑与调试
        visible = aid is not None and spec is not None and opener is not None
        if isinstance(card, ui.card):
            card.set_visibility(visible)
        if not visible or spec is None or opener is None or aid is None:
            return
        with area:
            ui.label(f"配置账号：#{aid} · 活动：{code}").classes(
                "ah-muted text-caption"
            )
            ui.label(spec.description).classes("ah-muted text-caption")
            ui.button(
                spec.label, icon="tune",
                on_click=lambda _, o=opener, a=aid: o(a, settings, refresh_activity_settings),
            ).classes("ah-btn").props("outline size=sm")

    def on_global_account_change() -> None:
        # 保留订阅以兼容账号增删后的刷新，但不再用全局账号覆盖页内配置账号
        refresh_activity_settings()

    # ---------- UI 构建 ----------
    with ui.column().classes("w-full gap-3 ah-scripts-page"):
        with ui.row().classes("w-full items-center gap-3 flex-wrap"):
            ui.label("🧩 活动脚本").classes("ah-title")
            ui.label("用 JSON 描述请求与步骤：校验 → 调试 → 保存生效").classes(
                "text-caption ah-muted"
            )
            ui.space()
            ui.button(
                "编写指南",
                icon="menu_book",
                on_click=lambda: script_guide.open_guide_dialog(on_create=show_create_dialog),
            ).classes("ah-btn").props("outline size=sm")
            ui.button("新建脚本", icon="add", on_click=show_create_dialog).classes(
                "ah-btn"
            ).props("color=primary size=sm")
            ui.button(
                "从录制生成",
                icon="auto_fix_high",
                on_click=lambda: activity_wizard_dialog.open_activity_wizard_dialog(
                    on_saved=on_wizard_saved
                ),
            ).classes("ah-btn").props("outline size=sm").tooltip(
                "实验：导入浏览器 HAR 录制生成活动定义草稿（只读试跑，不发出真实请求）"
            )

        with ui.row().classes("ah-scripts-body w-full gap-4 items-stretch flex-nowrap"):
            with ui.column().classes("ah-def-list"):
                with ui.row().classes("w-full items-center gap-1 q-mb-xs"):
                    ui.label("脚本列表").classes("ah-section-title flex-1")
                    ui.button(icon="refresh", on_click=refresh_list).props(
                        "flat dense size=sm"
                    ).tooltip("刷新列表")
                ui.input(
                    placeholder="搜索名称 / code / 文件名",
                    on_change=lambda e: on_search(str(e.value or "")),
                ).props("dense clearable borderless").classes(
                    "ah-def-search w-full q-mb-sm"
                )
                holder["list"] = ui.column().classes("w-full gap-1")

            with ui.column().classes("ah-scripts-main flex-1 min-w-0 gap-3"):
                editor_card = ui.card().classes("ah-card ah-editor-card q-pa-none w-full")
                holder["editor_card"] = editor_card
                with editor_card:
                    with ui.row().classes("ah-editor-head w-full items-center gap-3 flex-wrap"):
                        with ui.column().classes("gap-0 min-w-0 flex-1"):
                            with ui.row().classes("items-center gap-2 flex-wrap"):
                                holder["title"] = ui.label("选择一个脚本开始").classes("ah-title")
                                holder["source_badge"] = ui.label("").classes("ah-badge")
                            holder["meta"] = ui.label("").classes("text-caption ah-muted")
                        with ui.row().classes("ah-editor-actions items-center flex-wrap"):
                            mode_seg = ui.element("div").classes("ah-seg")
                            holder["mode_seg"] = mode_seg
                            with mode_seg:
                                holder["form_btn"] = ui.button(
                                    "表单",
                                    icon="edit_note",
                                    on_click=lambda: switch_mode("form"),
                                ).classes("ah-seg-btn ah-mode-active").props("flat dense no-caps")
                                holder["json_btn"] = ui.button(
                                    "JSON",
                                    icon="code",
                                    on_click=lambda: switch_mode("json"),
                                ).classes("ah-seg-btn").props("flat dense no-caps")
                            holder["validate_btn"] = ui.button(
                                "校验", icon="checklist", on_click=lambda: validate()
                            ).classes("ah-btn").props("flat dense size=sm")
                            holder["duplicate_btn"] = ui.button(
                                "另存为副本",
                                icon="content_copy",
                                on_click=duplicate_current,
                            ).classes("ah-btn").props("flat dense size=sm")
                            holder["delete_btn"] = ui.button(
                                "删除", icon="delete", on_click=remove
                            ).classes("ah-btn").props("outline color=negative size=sm")
                            ui.button(icon="restart_alt", on_click=reload_activities).props(
                                "flat dense size=sm"
                            ).tooltip("重新加载全部定义")
                            holder["save_btn"] = ui.button(
                                "保存并生效", icon="save", on_click=save
                            ).classes("ah-btn").props("color=primary size=sm")
                    ui.separator().classes("ah-divider")
                    with ui.column().classes("ah-editor-body w-full gap-3"):
                        holder["status"] = ui.label("").classes("text-caption")

                        form_host = ui.element("div").classes("w-full")
                        holder["form_host"] = form_host

                        json_host = ui.element("div").classes("w-full")
                        json_host.set_visibility(False)
                        holder["json_host"] = json_host
                        with json_host:
                            holder["editor"] = ui.codemirror(
                                "", language="JSON", line_wrapping=True
                            ).classes("ah-json-editor w-full")

                        info_host = ui.element("div").classes("w-full")
                        info_host.set_visibility(False)
                        holder["info_host"] = info_host
                        with info_host:
                            with ui.element("div").classes("ah-info-block w-full"):
                                ui.icon("lock", size="22px").classes("ah-muted")
                                with ui.column().classes("gap-0 flex-1"):
                                    ui.label("固定活动没有 JSON 定义").classes(
                                        "text-sm font-bold"
                                    )
                                    ui.label(
                                        "由客户端内置 Python 代码实现，不能在这里编辑或单步调试；"
                                        "登录态与凭证请到「账号」页补齐。"
                                    ).classes("text-caption ah-muted")

                settings_card = ui.card().classes("ah-card q-pa-md w-full")
                settings_card.set_visibility(False)
                holder["settings_card"] = settings_card
                with settings_card:
                    ui.label("⚙ 活动专属参数").classes("ah-section-title")
                    holder["activity_settings"] = ui.column().classes("w-full q-mt-sm")

                debug_card = ui.card().classes("ah-card q-pa-md w-full")
                holder["debug_card"] = debug_card
                with debug_card:
                    with ui.row().classes("w-full items-center gap-2 flex-wrap"):
                        ui.label("🐞 按步骤调试").classes("ah-section-title")
                        ui.space()
                        ui.select(
                            account_options,
                            value=state["account_id"],
                            label="调试账号",
                            on_change=on_debug_account_change,
                        ).classes("w-52").tooltip("专属参数按此账号保存；调试也用此账号")
                        ui.button(
                            "开始调试", icon="play_arrow", on_click=debug_start
                        ).classes("ah-btn").props("color=primary size=sm")
                        ui.button("下一步", icon="skip_next", on_click=debug_next).classes(
                            "ah-btn"
                        ).props("size=sm")
                        ui.button(
                            "全部执行", icon="fast_forward", on_click=debug_all
                        ).classes("ah-btn").props("size=sm outline")
                        ui.button(
                            icon="restart_alt", on_click=lambda: _reset_debug()
                        ).props("flat dense size=sm").tooltip("重置调试会话")
                    ui.label(
                        "调试使用编辑器当前内容（未保存也会生效）；按「下一步」逐条执行或「全部执行」。"
                        "⚠ 会真实调用接口，可能产生领取副作用。"
                    ).classes("text-caption ah-muted q-mt-xs")
                    with ui.row().classes("w-full items-center gap-2 q-mt-sm"):
                        ui.label("📋 完整流程").classes("ah-section-title")
                        ui.space()
                        ui.label("执行时实时显示：正在… → 成功 / 跳过 / 失败").classes(
                            "text-caption ah-muted"
                        )
                    holder["flow"] = ui.column().classes("ah-flow w-full gap-1 q-mt-xs")
                    ui.separator().classes("ah-divider q-my-sm")
                    holder["steps"] = ui.column().classes("w-full")

    def consume_focus() -> None:
        code = _FOCUS_REQUEST.pop("code", None)
        if isinstance(code, str) and code:
            select_activity(code)

    ui_state.subscribe(on_global_account_change)
    refresh_list()
    # 默认选中首个分组的首个脚本，首屏直接给出可编辑与调试的完整界面
    first_group = next(
        (
            g
            for g in services.group_setting_items(services.activity_setting_items())
            if g[0] == "script" and g[4]
        ),
        None,
    )
    if first_group is None:
        first_group = next(
            (g for g in services.group_setting_items(services.activity_setting_items()) if g[4]),
            None,
        )
    if first_group:
        select_activity(first_group[4][0].code)
    else:
        _show_steps_empty()
    ui.timer(0.2, consume_focus)
