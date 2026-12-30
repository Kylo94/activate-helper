"""通用活动专属设置弹窗：按活动声明的 ``settings_schema`` 自动渲染表单。

设计目的：新活动（尤其服务端下发的付费插件）只需在活动类上声明
``settings_schema`` / ``settings_meta``，客户端即可自动出现「设置」入口并渲染
对应控件，**改设置项或新增设置只发布活动包，不用发新版客户端**。字段值按
「账号 × 活动」写入活动额外配置（``ActivitySetting.extra_json``），运行时由
runner 合并为 ``activity_extra.<key>`` 注入 ``ctx.credentials``，不同活动互不覆盖；
仅在读取时兼容旧版全局凭证 ``activity_extra.<key>``。

支持字段类型：

- ``select``：下拉单选，``options=[{"value","label"}]``，``default`` 为默认值；
- ``switch``：开关，保存为 ``"1"`` / ``"0"``；
- ``checkboxes``：多选，可拖动选项调整顺序；保存为逗号分隔的选中值（按当前列表顺序，
  即自动兑换/处理的优先级），全不选回落默认；
- ``number``：整数输入；
- ``text``：单行文本。

可选 ``enabled_when={"key": "另一字段 key", "equals": "值"}``：仅当条件满足时控件可用。

绝大多数活动的专属设置都走本模块渲染；心悦战场（本地组队状态/一键绑定）
仍保留自定义弹窗，由静态 opener 注册并优先于本模块。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from nicegui import ui

from app.config import Settings
from app.ui import services
from app.ui.dialogs import root_dialog

FIELD_TYPES = frozenset({"select", "switch", "checkboxes", "number", "text"})
_OFF_VALUES = frozenset({"0", "false", "no", "off", ""})
KNOWN_OPTION_SELECT = frozenset({"select", "checkboxes"})


def credential_key(key: str) -> str:
    """字段 key → 账号凭证键（活动运行时读取的同一命名）。"""
    return f"activity_extra.{key}"


def normalize_schema(raw: object) -> list[dict[str, Any]]:
    """清洗外部声明的 schema：丢弃非法字段，保证渲染层拿到统一结构。"""
    if not isinstance(raw, (list, tuple)):
        return []
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").strip()
        kind = str(item.get("type") or "").strip()
        if not key or kind not in FIELD_TYPES or key in seen:
            continue
        options: list[dict[str, str]] = []
        raw_options = item.get("options")
        if isinstance(raw_options, (list, tuple)):
            for opt in raw_options:
                if not isinstance(opt, dict):
                    continue
                value = str(opt.get("value", "") or "").strip()
                if value:
                    options.append(
                        {
                            "value": value,
                            "label": str(opt.get("label") or value),
                        }
                    )
        if kind in KNOWN_OPTION_SELECT and not options:
            continue
        entry: dict[str, Any] = {
            "key": key,
            "type": kind,
            "label": str(item.get("label") or key),
            "hint": str(item.get("hint") or ""),
            "default": item.get("default"),
            "options": options,
        }
        cond = item.get("enabled_when")
        if isinstance(cond, dict) and str(cond.get("key") or "").strip():
            entry["enabled_when"] = {
                "key": str(cond["key"]).strip(),
                "equals": str(cond.get("equals", "")),
            }
        seen.add(key)
        result.append(entry)
    return result


def _parse_bool_text(raw: object, default: bool) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    text = str(raw).strip().lower()
    if not text:
        return default
    return text not in _OFF_VALUES


def _parse_ids(raw: object) -> list[str]:
    text = str(raw or "")
    result: list[str] = []
    for part in text.replace("，", ",").split(","):
        value = part.strip()
        if value and value not in result:
            result.append(value)
    return result


def initial_values(
    schema: list[dict[str, Any]], creds: dict[str, str]
) -> dict[str, Any]:
    """从账号凭证还原表单初值；凭证缺省时回落到 schema 声明的 default。"""
    values: dict[str, Any] = {}
    for field in schema:
        key = str(field["key"])
        kind = str(field["type"])
        stored = creds.get(credential_key(key), "")
        default = field.get("default")
        if kind == "select":
            option_values = [str(o["value"]) for o in field["options"]]
            candidate = str(stored or "").strip()
            if candidate in option_values:
                values[key] = candidate
            elif str(default or "").strip() in option_values:
                values[key] = str(default).strip()
            else:
                values[key] = option_values[0]
        elif kind == "switch":
            values[key] = _parse_bool_text(
                stored if str(stored).strip() else None, bool(default)
            )
        elif kind == "checkboxes":
            known = [str(o["value"]) for o in field["options"]]
            picked = [v for v in _parse_ids(stored) if v in known]
            if not picked and not str(stored).strip() and isinstance(default, list):
                picked = [str(v) for v in default if str(v) in known]
            values[key] = picked
        elif kind == "number":
            raw = str(stored).strip() or str(default if default is not None else "0")
            try:
                values[key] = int(float(raw))
            except ValueError:
                values[key] = 0
        else:  # text
            values[key] = str(stored) if str(stored).strip() else str(default or "")
    return values


def values_to_extra(
    schema: list[dict[str, Any]], values: dict[str, Any]
) -> dict[str, str]:
    """表单值 → 活动级 extra 表（键为 schema 的 key，值均为字符串）。

    未填写/未勾选的字段写空串而不是省略键：显式覆盖旧版全局凭证，同时让
    运行时 ``setting_variables`` 按空值回落活动默认行为。
    """
    extra: dict[str, str] = {}
    for field in schema:
        key = str(field["key"])
        kind = str(field["type"])
        value = values.get(key)
        if kind == "select":
            extra[key] = str(value or "").strip()
        elif kind == "switch":
            extra[key] = "1" if bool(value) else "0"
        elif kind == "checkboxes":
            known = {str(o["value"]) for o in field["options"]}
            ordered: list[str] = []
            for raw in value or []:
                item = str(raw)
                if item in known and item not in ordered:
                    ordered.append(item)
            extra[key] = ",".join(ordered)
        elif kind == "number":
            try:
                number = int(float(str(value)))
            except (TypeError, ValueError):
                number = 0
            extra[key] = str(number)
        else:  # text
            extra[key] = str(value or "").strip()
    return extra


def values_to_fields(
    schema: list[dict[str, Any]], values: dict[str, Any]
) -> dict[str, str | None]:
    """表单值 → 兼容视图（键为 ``activity_extra.<key>``；空串记作 None）。"""
    extra = values_to_extra(schema, values)
    return {
        credential_key(key): (value or None) for key, value in extra.items()
    }


def load_activity_values(
    account_id: int,
    code: str,
    schema: list[dict[str, Any]],
    settings: Settings,
) -> dict[str, str]:
    """读取某账号某活动的已保存设置。

    优先读取该活动独立的 extra 配置；仅当该键在 extra 中不存在时，才回落到
    旧版按账号全局保存的 ``activity_extra.<key>`` 凭证（只读兼容历史数据）。
    """
    extra = services.get_activity_extra_values(account_id, code)
    legacy = services.list_credential_values(account_id, settings)
    stored: dict[str, str] = {}
    for field in schema:
        key = str(field["key"])
        cred_key = credential_key(key)
        if key in extra:
            raw = extra[key]
            stored[cred_key] = "" if raw is None else str(raw)
        elif cred_key in legacy:
            stored[cred_key] = legacy[cred_key]
    return stored


def save_activity_values(
    account_id: int,
    code: str,
    schema: list[dict[str, Any]],
    values: dict[str, Any],
) -> None:
    """把表单值按「账号 × 活动」写入 extra 配置，保留该活动其他自定义键。"""
    extra = dict(services.get_activity_extra_values(account_id, code))
    extra.update(values_to_extra(schema, values))
    services.set_activity_extra_values(account_id, code, extra)


def field_enabled(field: dict[str, Any], values: dict[str, Any]) -> bool:
    """按 enabled_when 判断控件当前是否可用；无条件的字段恒可用。"""
    cond = field.get("enabled_when")
    if not isinstance(cond, dict):
        return True
    dep_key = str(cond.get("key") or "")
    expected = str(cond.get("equals", ""))
    current = values.get(dep_key)
    if isinstance(current, bool):
        current_text = "1" if current else "0"
    elif isinstance(current, list):
        current_text = ",".join(str(v) for v in current)
    else:
        current_text = str(current if current is not None else "")
    return current_text == expected


def validate_values(schema: list[dict[str, Any]], values: dict[str, Any]) -> str | None:
    """保存前校验：当前启用的多选字段至少选一项，否则返回提示文案。"""
    for field in schema:
        if not field_enabled(field, values):
            continue
        if field["type"] == "checkboxes" and not (values.get(field["key"]) or []):
            return f"「{field['label']}」至少勾选一项"
    return None


def _activity_class(code: str) -> type[Any] | None:
    from app.activities.registry import get_activity

    try:
        return type(get_activity(code))
    except ValueError:
        return None


def schema_for_code(code: str) -> list[dict[str, Any]]:
    """读取活动类声明的 settings_schema（无声明返回空列表）。"""
    cls = _activity_class(code)
    if cls is None:
        return []
    return normalize_schema(getattr(cls, "settings_schema", None))


def meta_for_code(code: str) -> dict[str, str]:
    """读取设置弹窗文案（settings_meta），缺省按活动名生成。"""
    cls = _activity_class(code)
    activity_name = str(getattr(cls, "name", "") or code) if cls is not None else code
    raw_meta = getattr(cls, "settings_meta", None) if cls is not None else None
    meta = raw_meta if isinstance(raw_meta, dict) else {}
    label = str(meta.get("label") or "").strip() or f"{activity_name}设置"
    description = str(meta.get("description") or "").strip() or str(
        getattr(cls, "description", "") or ""
    )
    hint = str(meta.get("hint") or "").strip() or f"打开「{label}」"
    return {
        "label": label,
        "description": description,
        "hint": hint,
        "activity_name": activity_name,
    }


def _bind_select(widget: Any) -> tuple[Callable[[], Any], Callable[[bool], None]]:
    return (lambda: str(widget.value or "")), (lambda ok: widget.set_enabled(ok))


def _bind_switch(widget: Any) -> tuple[Callable[[], Any], Callable[[bool], None]]:
    return (lambda: bool(widget.value)), (lambda ok: widget.set_enabled(ok))


def _attr_escape(raw: str) -> str:
    """HTML 属性转义，避免选项值里的引号/反斜杠破坏拖拽载荷。"""
    return (
        raw.replace("&", "&amp;")
        .replace('"', "&quot;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\\", "&#92;")
    )


def ordered_options(
    field: dict[str, Any], picked: list[str]
) -> list[dict[str, str]]:
    """多选字段展示顺序：已勾选项按保存顺序在前，其余项按 schema 顺序在后。"""
    by_value = {str(o["value"]): o for o in field["options"]}
    ordered: list[dict[str, str]] = []
    seen: set[str] = set()
    candidates = [str(v) for v in picked] + [str(o["value"]) for o in field["options"]]
    for value in candidates:
        if value in by_value and value not in seen:
            ordered.append(by_value[value])
            seen.add(value)
    return ordered


def partition_checked(order: list[str], checked: set[str]) -> list[str]:
    """已勾选项稳定前置，未勾选项保持原相对顺序在后。"""
    return [v for v in order if v in checked] + [
        v for v in order if v not in checked
    ]


def _sort_reorder_js(list_key: str, order: list[str]) -> str:
    """按给定顺序把前端多选列表的节点重新排好（DOM 与后端状态保持一致）。"""
    return (
        "(() => {"
        f" const key = {json.dumps(list_key)};"
        f" const order = {json.dumps(order)};"
        " let list = null;"
        " document.querySelectorAll('.ah-sort-list').forEach(function (el) {"
        " if (el.getAttribute('data-sort-key') === key) list = el; });"
        " if (!list) return;"
        " const items = {};"
        " list.querySelectorAll('.ah-sort-item').forEach(function (el) {"
        " items[el.getAttribute('data-sort-value')] = el; });"
        " order.forEach(function (v) { if (items[v]) list.appendChild(items[v]); });"
        " })()"
    )


def _bind_auto_sort(
    state: list[str], boxes: dict[str, Any], list_key: str
) -> Callable[[Any], None]:
    """勾选/取消时自动把已勾选项聚到前面（免去勾选后再手动往上拖）。"""

    def on_change(_evt: Any) -> None:
        checked = {value for value, box in boxes.items() if box.value}
        reordered = partition_checked(state, checked)
        if reordered == list(state):
            return
        state[:] = reordered
        ui.run_javascript(_sort_reorder_js(list_key, list(state)))

    return on_change


def _bind_boxes(
    boxes: dict[str, Any],
    handles: dict[str, Any],
    order: list[str],
) -> tuple[Callable[[], Any], Callable[[bool], None]]:
    def getter() -> Any:
        return [value for value in order if value in boxes and boxes[value].value]

    def enabler(ok: bool) -> None:
        for box in boxes.values():
            box.set_enabled(ok)
        for handle in handles.values():
            if ok:
                handle.classes(remove="is-disabled")
            else:
                handle.classes(add="is-disabled")

    return getter, enabler


# ---- 多选排序拖拽（HTML5 DnD）：拖动左侧手柄调整优先级 ----
def _sort_drag_start_js() -> str:
    return (
        "(e) => {"
        " const item = e.target && e.target.closest"
        " ? e.target.closest('.ah-sort-item') : null;"
        " if (!item) return;"
        " if (e.dataTransfer) {"
        " e.dataTransfer.effectAllowed = 'move';"
        " e.dataTransfer.setData('text/plain', item.getAttribute('data-sort-value') || '');"
        " try { e.dataTransfer.setDragImage(item, 24, 16); } catch (err) {}"
        " }"
        " item.classList.add('is-dragging');"
        " }"
    )


def _sort_drag_end_js() -> str:
    return (
        "(e) => {"
        " const item = e.target && e.target.closest"
        " ? e.target.closest('.ah-sort-item') : null;"
        " const list = item ? item.closest('.ah-sort-list') : null;"
        " if (item) item.classList.remove('is-dragging');"
        " if (list) list.querySelectorAll('.ah-sort-item').forEach(function (el) {"
        " el.classList.remove('is-dragging'); el.classList.remove('is-drop-target'); });"
        " }"
    )


def _sort_drag_over_js() -> str:
    return (
        "(e) => {"
        " const item = e.target && e.target.closest"
        " ? e.target.closest('.ah-sort-item') : null;"
        " if (!item || item.classList.contains('is-dragging')) return;"
        " e.preventDefault();"
        " if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';"
        " item.classList.add('is-drop-target');"
        " }"
    )


def _sort_drag_leave_js() -> str:
    return (
        "(e) => {"
        " const item = e.target && e.target.closest"
        " ? e.target.closest('.ah-sort-item') : null;"
        " if (item && !(e.relatedTarget && item.contains(e.relatedTarget)))"
        " item.classList.remove('is-drop-target');"
        " }"
    )


def _sort_drop_js() -> str:
    return (
        "(e) => {"
        " e.preventDefault();"
        " const target = e.target && e.target.closest"
        " ? e.target.closest('.ah-sort-item') : null;"
        " if (!target) return;"
        " const list = target.closest('.ah-sort-list');"
        " if (!list) return;"
        " const raw = e.dataTransfer ? e.dataTransfer.getData('text/plain') : '';"
        " let dragged = null;"
        " list.querySelectorAll('.ah-sort-item').forEach(function (el) {"
        " if (el.getAttribute('data-sort-value') === raw) dragged = el; });"
        " if (dragged && dragged !== target) {"
        " const rect = target.getBoundingClientRect();"
        " const after = e.clientY > rect.top + rect.height / 2;"
        " target.parentNode.insertBefore(dragged, after ? target.nextSibling : target);"
        " }"
        " const order = [];"
        " list.querySelectorAll('.ah-sort-item').forEach(function (el) {"
        " el.classList.remove('is-dragging'); el.classList.remove('is-drop-target');"
        " const v = el.getAttribute('data-sort-value'); if (v) order.push(v); });"
        " emit({ order: order });"
        " }"
    )


def _bind_number(widget: Any) -> tuple[Callable[[], Any], Callable[[bool], None]]:
    return (
        lambda: int(round(float(str(widget.value or 0)))),
        lambda ok: widget.set_enabled(ok),
    )


def _bind_text(widget: Any) -> tuple[Callable[[], Any], Callable[[bool], None]]:
    return (lambda: str(widget.value or "")), (lambda ok: widget.set_enabled(ok))


def open_activity_settings_dialog(
    code: str,
    account_id: int,
    settings: Settings,
    on_saved: Callable[[], None] | None = None,
    account_options: dict[int, str] | None = None,
) -> None:
    """按活动声明的 schema 渲染通用设置弹窗；保存写入账号凭证。"""
    schema = schema_for_code(code)
    if not schema:
        ui.notify("该活动没有声明可配置项", type="warning")
        return
    meta = meta_for_code(code)
    creds = load_activity_values(account_id, code, schema, settings)
    values = initial_values(schema, creds)

    with root_dialog() as dlg, ui.card().classes("ah-card q-pa-lg").style(
        "width:min(680px,94vw); max-width:94vw; max-height:92vh;"
        " display:flex; flex-direction:column; overflow:hidden"
    ):
        ui.label(f"{meta['activity_name']} · {meta['label']}").classes("ah-title q-mb-sm")
        batch_select: Any = None
        apply_all = False
        if account_options and len(account_options) > 1:
            def switch_account(e: object) -> None:
                nonlocal apply_all
                new_id = getattr(e, "value", None)
                if new_id == "__all__":
                    apply_all = True
                    return
                apply_all = False
                if new_id is None or int(new_id) == account_id:
                    return
                dlg.close()
                open_activity_settings_dialog(
                    code, int(new_id), settings, on_saved, account_options
                )

            batch_select = ui.select(
                {"__all__": "全部", **account_options},
                value=account_id,
                label="配置账号",
                on_change=switch_account,
            ).classes("w-full").props("dense").tooltip(
                "选择「全部」：把当前设置同时保存到所有账号；选择单个账号：编辑该账号的设置"
            )
        # 控件注册表：field key → 读值/写值/启用函数
        getters: dict[str, Callable[[], Any]] = {}
        enablers: dict[str, Callable[[bool], None]] = {}
        text_widgets: dict[str, Any] = {}
        change_widgets: list[Any] = []

        def bind_local_partners() -> None:
            from app.services import chronicle_partner

            pairs, written = chronicle_partner.bind_local_partners(
                settings, apply=True
            )
            if not pairs:
                ui.notify(
                    "本机没有两个及以上导入助手 userId 的账号，无法自动互绑",
                    type="warning",
                )
                return
            widget = text_widgets.get("partner_user_id")
            if widget is not None:
                status = {
                    item.account_id: item
                    for item in chronicle_partner.chronicle_partner_status(settings)
                }
                current = status.get(account_id)
                if current is not None:
                    widget.set_value(current.partner_user_id)
            ui.notify(
                f"已互绑 {len(pairs)} 对本地账号（写入 {written} 条）",
                type="positive",
            )

        with ui.column().classes("w-full gap-2 ah-settings-fields").style(
            "flex:1 1 auto; min-height:0; display:flex; flex-direction:column"
        ):
            for field in schema:
                key = str(field["key"])
                kind = str(field["type"])
                label = str(field["label"])
                if kind == "select":
                    option_map = {
                        str(o["value"]): str(o["label"]) for o in field["options"]
                    }
                    select_widget = ui.select(
                        option_map, value=values[key], label=label
                    ).classes("w-full")
                    getters[key], enablers[key] = _bind_select(select_widget)
                    change_widgets.append(select_widget)
                elif kind == "switch":
                    switch_widget = ui.switch(label, value=bool(values[key]))
                    getters[key], enablers[key] = _bind_switch(switch_widget)
                    change_widgets.append(switch_widget)
                elif kind == "checkboxes":
                    ui.label(label).classes("text-caption ah-muted q-mt-sm")
                    picked = [str(v) for v in values[key]]
                    ordered = ordered_options(field, picked)
                    order_state = [str(o["value"]) for o in ordered]
                    boxes: dict[str, Any] = {}
                    handles: dict[str, Any] = {}

                    def make_drop_handler(
                        state: list[str] = order_state,
                    ) -> Callable[[Any], None]:
                        def on_drop(evt: Any) -> None:
                            args = getattr(evt, "args", None)
                            order = args.get("order") if isinstance(args, dict) else None
                            if not isinstance(order, list):
                                return
                            known = set(state)
                            reordered: list[str] = []
                            for raw in order:
                                item_value = str(raw)
                                if (
                                    item_value in known
                                    and item_value not in reordered
                                ):
                                    reordered.append(item_value)
                            if len(reordered) == len(state):
                                state[:] = reordered

                        return on_drop

                    # 必须显式 overflow-y:auto：只设 max-height 时列会按 220px 占位，
                    # 但选项内容仍向下溢出，叠住后面的输入框/开关，看起来像「被遮挡」
                    sort_list = ui.element("div").classes("w-full ah-sort-list")
                    sort_list.props(f'data-sort-key="{_attr_escape(key)}"')
                    with sort_list:
                        for opt in ordered:
                            opt_value = str(opt["value"])
                            item = ui.element("div").classes("ah-sort-item")
                            item.props(
                                f'data-sort-value="{_attr_escape(opt_value)}"'
                            )
                            item.on("dragover", js_handler=_sort_drag_over_js())
                            item.on("dragleave", js_handler=_sort_drag_leave_js())
                            item.on(
                                "drop",
                                make_drop_handler(),
                                js_handler=_sort_drop_js(),
                            )
                            with item:
                                handle = ui.element("div").classes(
                                    "ah-sort-handle"
                                ).props('draggable="true"')
                                handle.tooltip("按住拖动调整优先级")
                                handle.on("dragstart", js_handler=_sort_drag_start_js())
                                handle.on("dragend", js_handler=_sort_drag_end_js())
                                with handle:
                                    ui.icon("drag_indicator", size="18px")
                                box = ui.checkbox(
                                    str(opt["label"]), value=opt_value in picked
                                ).classes("text-caption").style(
                                    "white-space:normal; align-items:flex-start; "
                                    "flex:1; min-width:0"
                                )
                            boxes[opt_value] = box
                            handles[opt_value] = handle
                    ui.label(
                        "拖动左侧手柄排序，越靠上优先级越高"
                    ).classes("ah-muted text-caption")
                    getters[key], enablers[key] = _bind_boxes(
                        boxes, handles, order_state
                    )
                    for box in boxes.values():
                        box.on_value_change(
                            _bind_auto_sort(order_state, boxes, key)
                        )
                    change_widgets.extend(boxes.values())
                elif kind == "number":
                    number_widget = ui.number(
                        label, value=values[key], precision=0
                    ).classes("w-full")
                    getters[key], enablers[key] = _bind_number(number_widget)
                    change_widgets.append(number_widget)
                else:  # text
                    if code == "dnf_chronicle" and key == "partner_user_id":
                        with ui.row().classes(
                            "w-full items-end gap-2 no-wrap"
                        ):
                            input_widget = ui.input(
                                label,
                                value=str(values[key]),
                                placeholder="对方助手 userId",
                            ).classes("col-grow")
                            ui.button(
                                "本地账号互绑搭档",
                                icon="link",
                                on_click=bind_local_partners,
                            ).classes("ah-btn").props(
                                "outline color=primary"
                            ).tooltip("两两互填对方 userId")
                    else:
                        input_widget = ui.input(
                            label, value=str(values[key])
                        ).classes("w-full")
                    getters[key], enablers[key] = _bind_text(input_widget)
                    text_widgets[key] = input_widget
                    change_widgets.append(input_widget)
                if str(field.get("hint") or ""):
                    ui.label(str(field["hint"])).classes("ah-muted text-caption")

        def collect() -> dict[str, Any]:
            return {key: getter() for key, getter in getters.items()}

        def refresh_enabled() -> None:
            current = collect()
            for field in schema:
                key = str(field["key"])
                enabler = enablers.get(key)
                if enabler is not None:
                    enabler(field_enabled(field, current))

        # 任一字段变化都重算启用状态（如选择「只兑勾选档位」后档位列表才可勾）
        for widget in change_widgets:
            widget.on_value_change(lambda _e: refresh_enabled())
        refresh_enabled()

        def do_save() -> None:
            current = collect()
            error = validate_values(schema, current)
            if error:
                ui.notify(error, type="warning")
                refresh_enabled()
                return
            if apply_all and batch_select is not None and account_options:
                target_ids = [int(aid) for aid in account_options]
            else:
                target_ids = [account_id]
            try:
                for target_id in target_ids:
                    save_activity_values(target_id, code, schema, current)
                if len(target_ids) > 1:
                    ui.notify(
                        f"{meta['label']}已保存到 {len(target_ids)} 个账号",
                        type="positive",
                    )
                else:
                    ui.notify(f"{meta['label']}已保存", type="positive")
                dlg.close()
                if on_saved is not None:
                    on_saved()
            except Exception as exc:  # noqa: BLE001
                ui.notify(f"保存失败：{exc}", type="negative")

        with ui.row().classes("w-full justify-end q-mt-md gap-2").style(
            "flex:0 0 auto"
        ):
            ui.button("取消", on_click=dlg.close).classes("ah-btn").props("flat")
            ui.button("保存", icon="save", on_click=do_save).classes("ah-btn").props(
                "color=primary"
            )
    dlg.open()
