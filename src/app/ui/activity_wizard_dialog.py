"""活动生成向导弹窗（实验）：HAR 导入 → 勾选接口 → 生成定义 → 只读试跑 → 保存脚本。

入口在「活动脚本」页标题栏的「从录制生成（实验）」按钮。整个流程只使用录制
样本做离线回放，不会向真实接口发出请求；保存时才把定义写入本地脚本目录。
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from nicegui import ui

from app.activities import definition_store as store
from app.activities.config_loader import validate_config_data
from app.activities.platform import har as har_mod
from app.activities.platform import inpage_capture, wizard
from app.activities.platform.connectors import detect
from app.activities.platform.replay import ReplayResult, replay_activity
from app.ui.dialogs import root_dialog

_CODE_RE = re.compile(r"[a-z0-9][a-z0-9_-]*")


def _default_label(role: str) -> str:
    return "查询活动状态" if role == "query" else "领取奖励"


def _call_title(call: wizard.ObservedCall) -> str:
    return f"{call.method} {call.url.split('://', 1)[-1]}"


def _default_extract_paths(call: wizard.ObservedCall) -> list[str]:
    inferred = wizard.infer_extract(call.response)
    return [str(spec.get("path") or "") for spec in inferred.values() if spec.get("path")]


def _render_result(holder: dict[str, Any], result: ReplayResult) -> None:
    area = holder.get("result")
    if not isinstance(area, ui.element):
        return
    area.clear()
    badge = "ah-badge-positive" if result.ok else "ah-badge-negative"
    if result.ok and result.skipped:
        badge = "ah-badge-warning"
    with area:
        with ui.row().classes("w-full items-center gap-2"):
            ui.label("只读试跑通过" if result.ok else "只读试跑失败").classes(
                f"ah-badge {badge}"
            )
            ui.label(result.message).classes("text-caption ah-muted flex-1")
        for detail in result.details:
            ui.label(f"· {detail}").classes("text-caption")
        if result.trace:
            flows = "、".join(
                str(item.get("flow_id") or item.get("label") or "") for item in result.trace
            )
            ui.label(f"实际执行请求：{flows}").classes("text-caption ah-muted")


def open_activity_wizard_dialog(
    on_saved: Callable[[str], None] | None = None,
) -> None:
    """打开活动生成向导弹窗；``on_saved`` 在保存本地脚本成功后收到文件名。"""
    state: dict[str, Any] = {"import": None, "rows": [], "fixture": None}
    holder: dict[str, Any] = {}

    def _refresh_summary() -> None:
        label = holder.get("summary")
        imported = state.get("import")
        if not isinstance(label, ui.label) or imported is None:
            return
        connector = detect(imported.calls[0].url) if imported.calls else None
        platform = connector.label if connector else "未知"
        page = f"；页面：{imported.page_url}" if imported.page_url else ""
        label.text = (
            f"识别平台：{platform}；候选接口 {len(imported.calls)} 条，"
            f"过滤 {imported.skipped} 条静态/失败/重复请求{page}"
        )

    def toggle_path(row: dict[str, Any], path: str, checked: bool) -> None:
        paths = [str(item) for item in (row.get("extract_paths") or [])]
        if checked and path not in paths:
            paths.append(path)
        elif not checked and path in paths:
            paths = [item for item in paths if item != path]
        row["extract_paths"] = paths

    def set_role(row: dict[str, Any], role: str) -> None:
        row["role"] = role
        if role == "query" and not row.get("extract_paths"):
            row["extract_paths"] = _default_extract_paths(row["call"])
        render_candidates()

    def render_candidates() -> None:
        area = holder.get("candidates")
        if not isinstance(area, ui.element):
            return
        area.clear()
        _refresh_summary()
        with area:
            for row in state["rows"]:
                call = row["call"]
                with ui.card().classes("ah-card w-full q-pa-sm"):
                    with ui.row().classes("w-full items-center gap-2 flex-wrap"):
                        ui.checkbox(
                            value=True,
                            on_change=lambda e, r=row: r.__setitem__(
                                "include", bool(e.value)
                            ),
                        ).props("dense").tooltip("勾选后写入生成的请求定义")
                        ui.label(_call_title(call)).classes(
                            "text-sm font-mono flex-1 break-all"
                        )
                        ok = wizard.infer_success(call.response)
                        if ok:
                            ui.label(f"成功判定 {ok['ok_field']}").classes(
                                "text-caption ah-muted"
                            )
                        else:
                            ui.label("成功判定未识别，可在 JSON 里补 ok_field").classes(
                                "text-caption ah-muted"
                            )
                    with ui.row().classes("w-full items-center gap-2 flex-wrap"):
                        ui.select(
                            {"query": "只读查询 query", "claim": "写入领取 claim"},
                            value=row["role"],
                            on_change=lambda e, r=row: set_role(
                                r, str(e.value or "query")
                            ),
                        ).classes("w-44").props("dense")
                        ui.input(
                            "步骤名称",
                            value=row["label"],
                            on_change=lambda e, r=row: r.__setitem__(
                                "label", str(e.value or "")
                            ),
                        ).classes("flex-1 min-w-[160px]").props("dense")
                    if row["role"] == "query":
                        _render_extract_picker(row, call)
                    else:
                        ui.label("领取请求：保存时生成 op 步骤并按 expect_done 判定").classes(
                            "text-caption ah-muted"
                        )

    def _render_extract_picker(row: dict[str, Any], call: wizard.ObservedCall) -> None:
        paths = wizard.list_response_paths(call.response, limit=36)
        if not paths:
            kind = "文本" if isinstance(call.response, str) else "非对象"
            ui.label(f"{kind}响应：不自动抽取字段，按 ok_field 判定成功").classes(
                "text-caption ah-muted"
            )
            return
        selected = set(row.get("extract_paths") or [])
        with ui.expansion(
            f"抽取字段（已选 {len(selected)} / 候选 {len(paths)}）",
            icon="data_object",
        ).classes("w-full"):
            for path, kind in paths:
                ui.checkbox(
                    f"{path} ({kind})",
                    value=path in selected,
                    on_change=lambda e, r=row, p=path: toggle_path(r, p, bool(e.value)),
                ).props("dense")

    def copy_capture_js() -> None:
        ui.clipboard.write(inpage_capture.build_capture_js())
        ui.notify("已复制采集脚本，粘贴到活动页控制台执行即可", type="positive")

    def apply_har(text: str) -> None:
        raw = inpage_capture.extract_har_text(text).strip()
        if not raw:
            ui.notify("请先导入 HAR 文件或粘贴采集结果", type="warning")
            return
        try:
            imported = har_mod.parse_har(raw)
        except har_mod.HarError as exc:
            ui.notify(f"HAR 解析失败：{exc}", type="negative")
            return
        if not imported.calls:
            ui.notify(
                f"HAR 中没有可用接口请求（共 {imported.total} 条，已过滤静态/失败/重复）",
                type="warning",
            )
            return
        state["import"] = imported
        state["fixture"] = imported.to_fixture()
        state["rows"] = []
        for call in imported.calls:
            role = wizard.classify_role(call)
            state["rows"].append(
                {
                    "call": call,
                    "include": True,
                    "role": role,
                    "label": call.label or _default_label(role),
                    "extract_paths": _default_extract_paths(call) if role == "query" else [],
                }
            )
        if not str(code_input.value or "").strip():
            code_input.set_value("har_activity")
        if not str(name_input.value or "").strip():
            name_input.set_value("录制活动")
        preview_card = holder.get("preview_card")
        if isinstance(preview_card, ui.element):
            preview_card.set_visibility(False)
        editor = holder.get("editor")
        if isinstance(editor, ui.codemirror):
            editor.set_value("")
        render_candidates()
        ui.notify(f"已解析 {len(imported.calls)} 条候选接口", type="info")

    async def handle_upload(event: Any) -> None:
        try:
            text = await event.file.text()
        except Exception as exc:  # noqa: BLE001
            ui.notify(f"读取 HAR 文件失败：{exc}", type="negative")
            return
        apply_har(str(text or ""))

    def collect_calls() -> list[wizard.ObservedCall]:
        selected: list[wizard.ObservedCall] = []
        for row in state["rows"]:
            if not row.get("include", True):
                continue
            role = str(row.get("role") or "query")
            paths = (
                [str(item) for item in (row.get("extract_paths") or [])]
                if role == "query"
                else []
            )
            selected.append(
                replace(
                    row["call"],
                    role=role,
                    label=str(row.get("label") or "").strip(),
                    extract_paths=paths,
                )
            )
        return selected

    def generate() -> None:
        code = str(code_input.value or "").strip()
        name = str(name_input.value or "").strip()
        if not code or not name:
            ui.notify("请填写活动 code 与名称", type="warning")
            return
        if not _CODE_RE.fullmatch(code):
            ui.notify("code 只能用小写字母、数字、下划线和连字符", type="warning")
            return
        calls = collect_calls()
        if not calls:
            ui.notify("至少勾选一条候选接口", type="warning")
            return
        imported = state.get("import")
        page_url = str(getattr(imported, "page_url", "") or "")
        try:
            draft = wizard.build_draft(code, name, calls, page_url=page_url)
            resolved = validate_config_data(copy.deepcopy(draft), "向导草稿")
        except ValueError as exc:
            ui.notify(f"生成失败：{exc}", type="negative")
            return
        holder["draft"] = draft
        editor = holder.get("editor")
        if isinstance(editor, ui.codemirror):
            editor.set_value(json.dumps(draft, ensure_ascii=False, indent=2) + "\n")
        credentials = "、".join(resolved.get("required_credentials") or []) or "无"
        info = holder.get("preview_info")
        if isinstance(info, ui.label):
            info.text = (
                f"模板 {draft.get('extends')} · {len(resolved.get('requests') or {})} 个请求 / "
                f"{len(resolved.get('steps') or [])} 个步骤 · 凭证：{credentials}"
            )
        preview_card = holder.get("preview_card")
        if isinstance(preview_card, ui.element):
            preview_card.set_visibility(True)
        result_area = holder.get("result")
        if isinstance(result_area, ui.element):
            result_area.clear()
        ui.notify(
            f"已生成草稿：{len(draft['requests'])} 个请求 / {len(draft['steps'])} 个步骤",
            type="positive",
        )

    def current_config() -> dict[str, Any] | None:
        editor = holder.get("editor")
        text = str(editor.value) if isinstance(editor, ui.codemirror) else ""
        if not text.strip():
            ui.notify("请先点「生成定义」", type="warning")
            return None
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            ui.notify(f"JSON 无法解析：{exc}", type="negative")
            return None
        if not isinstance(parsed, dict):
            ui.notify("草稿根节点必须是 JSON 对象", type="negative")
            return None
        return parsed

    def run_trial() -> None:
        config = current_config()
        if config is None:
            return
        fixture = state.get("fixture") or {}
        try:
            result = replay_activity(config, fixture, readonly_only=True)
        except ValueError as exc:
            ui.notify(f"配置无效：{exc}", type="negative")
            return
        _render_result(holder, result)
        if result.ok:
            ui.notify("只读试跑通过（跳过写操作，未发真实请求）", type="positive")
        else:
            ui.notify(f"只读试跑失败：{result.message}", type="negative")

    def save_script() -> None:
        config = current_config()
        if config is None:
            return
        code = str(config.get("code") or "").strip()
        if not _CODE_RE.fullmatch(code):
            ui.notify("草稿缺少合法的 code 字段", type="warning")
            return
        filename = f"{code}.json"
        text = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
        try:
            store.save_definition(filename, text, create=True)
        except ValueError as exc:
            ui.notify(f"保存失败：{exc}", type="negative")
            return
        ui.notify(f"已保存本地脚本 {filename}", type="positive")
        dlg.close()
        if on_saved is not None:
            on_saved(filename)

    with root_dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style(
        "width:min(980px, 94vw); max-width:94vw"
    ):
        with ui.row().classes("w-full items-center gap-2"):
            ui.label("活动生成向导").classes("ah-title")
            ui.label("实验").classes("ah-badge ah-badge-info")
            ui.space()
            ui.button(icon="close", on_click=dlg.close).props("flat dense round")
        ui.label(
            "可用内置采集器在活动页控制台录制，或在「网络」面板另存 HAR 导入；"
            "勾选接口与抽取字段即可生成草稿，只读试跑使用录制响应离线回放，不发出真实请求。"
        ).classes("text-caption ah-muted")
        with ui.expansion("内置采集器（无需另存 HAR）", icon="terminal").classes(
            "w-full q-mt-xs"
        ):
            ui.label(inpage_capture.CAPTURE_GUIDE).classes(
                "text-caption whitespace-pre-line"
            )
            ui.button(
                "复制控制台采集脚本",
                icon="content_copy",
                on_click=copy_capture_js,
            ).classes("ah-btn q-mt-xs").props("outline color=primary size=sm")
            ui.label(
                "脚本只在当前页面拦截 fetch / XMLHttpRequest 并在本地生成 HAR，不上传任何数据。"
            ).classes("text-caption ah-muted")
        with ui.row().classes("w-full gap-2 q-mt-sm"):
            code_input = ui.input("活动 code", placeholder="har_activity").classes(
                "flex-1"
            ).props("dense")
            name_input = ui.input("活动名称", placeholder="录制活动").classes(
                "flex-1"
            ).props("dense")
        with ui.row().classes("w-full items-center gap-2 q-mt-xs"):
            ui.upload(
                label="导入 HAR 文件",
                on_upload=handle_upload,
                auto_upload=True,
            ).props('accept=".har,.json" flat dense').classes("ah-wizard-upload")
            ui.label("或在下方粘贴 HAR 文本后解析").classes("text-caption ah-muted")
        paste_input = ui.textarea(
            placeholder="粘贴 HAR JSON，或 __dnfDumpHar() 的控制台输出…"
        ).classes("w-full").props("dense autogrow").style(
            "max-height:120px; overflow:auto"
        )
        with ui.row().classes("w-full gap-2 items-center"):
            ui.button(
                "导入采集结果",
                icon="travel_explore",
                on_click=lambda: apply_har(str(paste_input.value or "")),
            ).classes("ah-btn").props("outline size=sm")
            holder["summary"] = ui.label("").classes("text-caption ah-muted flex-1")
        with ui.element("div").classes("w-full").style("max-height:300px; overflow:auto"):
            holder["candidates"] = ui.column().classes("w-full gap-2")
        preview_card = ui.card().classes("ah-card w-full q-pa-sm")
        preview_card.set_visibility(False)
        holder["preview_card"] = preview_card
        with preview_card:
            with ui.row().classes("w-full items-center gap-2"):
                ui.label("定义草稿").classes("ah-section-title")
                holder["preview_info"] = ui.label("").classes(
                    "text-caption ah-muted flex-1"
                )
            holder["editor"] = ui.codemirror("", language="JSON", line_wrapping=True).classes(
                "ah-json-editor w-full"
            )
            with ui.row().classes("w-full items-center gap-2"):
                ui.button("只读试跑", icon="play_arrow", on_click=run_trial).classes(
                    "ah-btn"
                ).props("color=primary size=sm")
                ui.button("保存为本地脚本", icon="save", on_click=save_script).classes(
                    "ah-btn"
                ).props("size=sm")
                ui.label("只读试跑跳过写操作，可先试跑再保存").classes(
                    "text-caption ah-muted"
                )
            holder["result"] = ui.column().classes("w-full gap-1")
        with ui.row().classes("w-full justify-end gap-2 q-mt-sm"):
            ui.button("关闭", on_click=dlg.close).classes("ah-btn").props("flat")
            ui.button("生成定义", icon="auto_fix_high", on_click=generate).classes(
                "ah-btn"
            ).props("color=primary")
    dlg.open()
