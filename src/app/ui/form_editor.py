# ruff: noqa: E501 —— UI 控件链式调用与表单结构较长，折行会显著降低可读性
"""表单式活动编辑器：把 activity definition JSON 渲染成动态可折叠表单。

设计要点：
- 直接读写传入的 config dict（单一数据源），每次改动后调用 changed() 同步到 JSON 文本。
- 标量字段原地更新，不重建控件；结构变化（增删项、改键名）只重建对应的小区域，
  避免整页重建导致输入焦点与折叠状态丢失。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from nicegui import ui

Change = Callable[[], None]

KINDS = {
    "op": "领取 op",
    "query": "查询 query",
    "skip": "跳过 skip",
    "repeat": "循环 repeat",
    "foreach": "遍历 foreach",
    "branch": "分支 branch",
    "set": "计算 set",
    "assert": "断言 assert",
    "while": "条件循环 while",
    "browser": "浏览器 browser",
    "emit": "事件 emit",
}
BROWSER_STEP_ACTIONS = {
    "goto": "打开页面 goto",
    "wait": "等待 wait",
    "wait_selector": "等待元素 wait_selector",
    "click": "点击 click",
    "click_text": "按文案点击 click_text",
    "fill": "填表 fill",
    "press": "按键 press",
    "eval": "执行脚本 eval",
    "text": "读取文本 text",
    "title": "读取标题 title",
    "url": "读取地址 url",
    "expect_response_click": "点击并等待响应 expect_response_click",
    "screenshot": "截图 screenshot",
}
ENGINES = {"ide": "腾讯 IDE 网关", "http": "HTTP 请求"}
METHODS = {m: m for m in ["GET", "GET_TEXT", "POST_FORM", "POST_FORM_TEXT", "POST_JSON"]}
AUTHS = {
    "none": "无",
    "skey": "skey",
    "qc": "道聚城 QC",
    "djc_sign": "道聚城 + 签名",
    "xinyue": "心悦票据",
    "wpe": "心悦 WPE（兼容）",
    "milo": "Milo / AMS",
    "start": "START 云游戏",
    "helper_hmac": "助手 HMAC 签名",
}
TEXT_MODES = {m: m for m in ["json", "jsonp", "regex", "raw"]}
OPS = {o: o for o in ["eq", "ne", "gt", "gte", "lt", "lte", "in", "exists"]}
EXTRACT_TYPES = {t: t for t in ["str", "int", "float", "bool", "list", "dict", "any"]}


def as_text(value: Any) -> str:
    """把任意配置值转成可编辑的文本。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def parse_value(raw: str) -> Any:
    """条件值/默认值：尽量还原成 JSON 数字/布尔/数组，否则按字符串。"""
    text = (raw or "").strip()
    if not text:
        return ""
    try:
        value = json.loads(text)
    except (ValueError, TypeError):
        return raw
    if isinstance(value, (int, float, bool, list, dict)):
        return value
    return raw


def put(target: dict[str, Any], key: str, value: Any, changed: Change) -> None:
    target[key] = value
    changed()


def ensure_dict(target: dict[str, Any], key: str) -> dict[str, Any]:
    """取配置里的对象字段，类型不对时替换为空对象并返回。"""
    value = target.get(key)
    if isinstance(value, dict):
        return value
    result: dict[str, Any] = {}
    target[key] = result
    return result


def _options(current: Any, base: dict[str, str]) -> dict[str, str]:
    """确保当前值在下拉选项里，避免配置里的历史值导致控件报错。"""
    options = dict(base)
    key = as_text(current)
    if key and key not in options:
        options[key] = key
    return options


def kv_editor(host: ui.element, data: dict[str, Any], changed: Change) -> None:
    """渲染 key-value 编辑器；直接修改 data。"""

    def remove_key(key: str) -> None:
        data.pop(key, None)
        changed()
        rebuild()

    def add_row() -> None:
        index = 1
        while f"key{index}" in data:
            index += 1
        data[f"key{index}"] = ""
        changed()
        rebuild()

    def rebuild() -> None:
        host.clear()
        with host:
            for key in list(data):
                with ui.row().classes("ah-kv-row w-full items-center gap-2"):
                    key_input = ui.input("键", value=key).classes("ah-kv-key")
                    val_input = ui.input("值", value=as_text(data[key])).classes("ah-kv-val")

                    def on_key(e: Any, old: str = key) -> None:
                        new = str(e.value or "").strip()
                        if not new or new == old:
                            return
                        if new in data:
                            ui.notify(f"键名「{new}」已存在", type="warning")
                            return
                        data[new] = data.pop(old)
                        changed()
                        rebuild()

                    def on_val(e: Any, current: str = key) -> None:
                        data[current] = e.value
                        changed()

                    key_input.on_value_change(on_key)
                    val_input.on_value_change(on_val)
                    ui.button(
                        icon="delete",
                        on_click=lambda _, k=key: remove_key(k),
                    ).props("flat dense round size=sm color=negative").tooltip("删除这一行")
            ui.button("＋ 添加一行", icon="add", on_click=add_row).props(
                "flat dense size=sm color=primary"
            )

    rebuild()


def string_list_editor(host: ui.element, data: list[Any], changed: Change, label: str) -> None:
    """用逗号分隔文本框编辑字符串/数字列表。"""

    def on_change(e: Any) -> None:
        data[:] = [parse_value(part) for part in str(e.value or "").split(",") if part.strip()]
        changed()

    with host:
        ui.input(label, value=", ".join(as_text(item) for item in data)).classes(
            "w-full"
        ).on_value_change(on_change)


def when_editor(host: ui.element, step: dict[str, Any], changed: Change) -> None:
    """编辑步骤的 when 条件（简写 dict 会被展开成完整条件列表）。"""

    def items() -> list[dict[str, Any]]:
        raw = step.get("when")
        if isinstance(raw, dict):
            return [{"var": key, "op": "eq", "value": value} for key, value in raw.items()]
        if isinstance(raw, list):
            return [item for item in raw if isinstance(item, dict)]
        return []

    def write(values: list[dict[str, Any]]) -> None:
        step["when"] = values
        changed()
        rebuild()

    def add_condition() -> None:
        write(items() + [{"var": "", "op": "eq", "value": ""}])

    def rebuild() -> None:
        host.clear()
        with host:
            for index, condition in enumerate(items()):
                with ui.row().classes("ah-kv-row w-full items-center gap-2"):
                    var_input = ui.input("变量名", value=as_text(condition.get("var", "")))
                    op_select = ui.select(
                        _options(condition.get("op", "eq"), OPS),
                        value=as_text(condition.get("op", "eq")),
                        label="判断",
                    )
                    val_input = ui.input("值", value=as_text(condition.get("value", "")))

                    def on_var(e: Any, i: int = index) -> None:
                        all_items = items()
                        if i < len(all_items):
                            all_items[i]["var"] = e.value
                            step["when"] = all_items
                            changed()

                    def on_op(e: Any, i: int = index) -> None:
                        all_items = items()
                        if i < len(all_items):
                            all_items[i]["op"] = e.value
                            step["when"] = all_items
                            changed()

                    def on_val(e: Any, i: int = index) -> None:
                        all_items = items()
                        if i < len(all_items):
                            all_items[i]["value"] = parse_value(e.value)
                            step["when"] = all_items
                            changed()

                    def remove(i: int = index) -> None:
                        all_items = items()
                        if i < len(all_items):
                            all_items.pop(i)
                            write(all_items)

                    var_input.on_value_change(on_var)
                    op_select.on_value_change(on_op)
                    val_input.on_value_change(on_val)
                    ui.button(
                        icon="delete", on_click=lambda _, i=index: remove(i)
                    ).props("flat dense round size=sm color=negative").tooltip("删除条件")
            ui.button("＋ 添加条件", icon="add", on_click=add_condition).props(
                "flat dense size=sm color=primary"
            )
            ui.label("条件之间为「且」，全部满足才执行该步骤").classes(
                "text-caption ah-muted"
            )

    rebuild()


def extract_editor(host: ui.element, step: dict[str, Any], changed: Change) -> None:
    """编辑 query 步骤的 extract 规则（变量名 → path/type/default）。"""

    def data() -> dict[str, Any]:
        raw = step.get("extract")
        return dict(raw) if isinstance(raw, dict) else {}

    def save(values: dict[str, Any]) -> None:
        step["extract"] = values
        changed()
        rebuild()

    def add_row() -> None:
        values = data()
        index = 1
        while f"var{index}" in values:
            index += 1
        values[f"var{index}"] = {"path": "", "type": "str"}
        save(values)

    def rebuild() -> None:
        host.clear()
        with host:
            for name, rule in data().items():
                rule = rule if isinstance(rule, dict) else {}
                with ui.card().classes("ah-kv-card w-full q-pa-sm"):
                    with ui.row().classes("w-full items-center gap-2"):
                        name_input = ui.input("变量名", value=name).classes("flex-1")

                        def on_name(e: Any, old: str = name) -> None:
                            new = str(e.value or "").strip()
                            if not new or new == old:
                                return
                            values = data()
                            if new in values:
                                ui.notify(f"变量名「{new}」已存在", type="warning")
                                return
                            values[new] = values.pop(old)
                            save(values)

                        def remove(old: str = name) -> None:
                            values = data()
                            values.pop(old, None)
                            save(values)

                        name_input.on_value_change(on_name)
                        ui.button(
                            icon="delete", on_click=lambda _, o=name: remove(o)
                        ).props("flat dense round size=sm color=negative").tooltip("删除变量")
                    with ui.row().classes("w-full items-center gap-2"):
                        path_input = ui.input("字段路径", value=as_text(rule.get("path", "")))
                        type_select = ui.select(
                            _options(rule.get("type", "str"), EXTRACT_TYPES),
                            value=as_text(rule.get("type", "str")),
                            label="类型",
                        )

                        def on_path(e: Any, var: str = name) -> None:
                            values = data()
                            target = values.get(var)
                            if isinstance(target, dict):
                                target["path"] = e.value
                                save(values)

                        def on_type(e: Any, var: str = name) -> None:
                            values = data()
                            target = values.get(var)
                            if isinstance(target, dict):
                                target["type"] = e.value
                                save(values)

                        path_input.on_value_change(on_path)
                        type_select.on_value_change(on_type)
                    default_input = ui.input(
                        "默认值（留空表示不设）",
                        value=as_text(rule.get("default", "")),
                    )

                    def on_default(e: Any, var: str = name) -> None:
                        values = data()
                        target = values.get(var)
                        if isinstance(target, dict):
                            text = str(e.value or "").strip()
                            if text:
                                target["default"] = parse_value(text)
                            else:
                                target.pop("default", None)
                            save(values)

                    default_input.on_value_change(on_default)
            ui.button("＋ 添加抽取变量", icon="add", on_click=add_row).props(
                "flat dense size=sm color=primary"
            )

    rebuild()


def step_fields(
    host: ui.element,
    step: dict[str, Any],
    changed: Change,
    rebuild_list: Callable[[], None],
) -> None:
    """渲染单个步骤的字段表单。"""

    def on_kind(e: Any) -> None:
        step["kind"] = e.value
        changed()
        # rebuild_list 会重建整个列表项（含本步骤的字段区），无需再操作旧 host
        rebuild_list()

    host.clear()
    with host:
        with ui.row().classes("ah-form-grid w-full"):
            ui.input("步骤名称", value=as_text(step.get("label", ""))).on_value_change(
                lambda e: put(step, "label", e.value, changed)
            )
            ui.select(
                _options(step.get("kind", "op"), KINDS),
                value=as_text(step.get("kind", "op")),
                label="步骤类型",
            ).on_value_change(on_kind)
            ui.number(
                "延时（秒）", value=float(step.get("delay") or 0), min=0, step=0.5
            ).on_value_change(lambda e: put(step, "delay", e.value, changed))

        kind = as_text(step.get("kind", "op"))
        if kind in {"op", "query"}:
            ui.input(
                "flow_id / 请求名", value=as_text(step.get("flow_id", ""))
            ).on_value_change(lambda e: put(step, "flow_id", e.value, changed))

        if kind == "op":
            ui.switch(
                "已领取视为跳过", value=step.get("expect_done") is True
            ).on_value_change(lambda e: put(step, "expect_done", e.value, changed))
            with ui.row().classes("ah-form-grid w-full"):
                ui.input("完成提示", value=as_text(step.get("done_detail", ""))).on_value_change(
                    lambda e: put(step, "done_detail", e.value, changed)
                )
                ui.input("已领取提示", value=as_text(step.get("already_detail", ""))).on_value_change(
                    lambda e: put(step, "already_detail", e.value, changed)
                )

        if kind == "query":
            ui.input("抽取后详情", value=as_text(step.get("detail", ""))).on_value_change(
                lambda e: put(step, "detail", e.value, changed)
            )
            ui.label("📤 从响应抽取变量").classes("ah-form-subtitle")
            extract_editor(ui.element("div").classes("w-full"), step, changed)

        if kind == "skip":
            ui.input("跳过提示", value=as_text(step.get("message", ""))).on_value_change(
                lambda e: put(step, "message", e.value, changed)
            )

        if kind == "repeat":
            with ui.row().classes("ah-form-grid w-full"):
                ui.number(
                    "固定次数", value=float(step.get("count") or 0), min=0
                ).on_value_change(lambda e: put(step, "count", int(e.value), changed))
                ui.input("次数变量名", value=as_text(step.get("count_var", ""))).on_value_change(
                    lambda e: put(step, "count_var", e.value, changed)
                )
                ui.input("序号变量名", value=as_text(step.get("index_var", "index"))).on_value_change(
                    lambda e: put(step, "index_var", e.value, changed)
                )
            ui.input("提前结束提示", value=as_text(step.get("break_detail", ""))).on_value_change(
                lambda e: put(step, "break_detail", e.value, changed)
            )
            string_list_editor(
                ui.element("div").classes("w-full"),
                step.setdefault("break_codes", []),
                changed,
                "提前结束关键词（逗号分隔，响应文案命中即跳出循环）",
            )

        if kind == "foreach":
            with ui.row().classes("ah-form-grid w-full"):
                ui.input("列表变量名", value=as_text(step.get("list_var", ""))).on_value_change(
                    lambda e: put(step, "list_var", e.value, changed)
                )
                ui.input("元素变量名", value=as_text(step.get("item_var", "item"))).on_value_change(
                    lambda e: put(step, "item_var", e.value, changed)
                )
                ui.input("序号变量名", value=as_text(step.get("index_var", "index"))).on_value_change(
                    lambda e: put(step, "index_var", e.value, changed)
                )
            ui.input("提前结束提示", value=as_text(step.get("break_detail", ""))).on_value_change(
                lambda e: put(step, "break_detail", e.value, changed)
            )

        if kind == "branch":
            ui.label("条件成立时 then").classes("ah-form-subtitle")
            render_steps(
                ui.element("div").classes("ah-substeps w-full"),
                step.setdefault("then", []),
                changed,
                depth=1,
            )
            ui.label("条件不成立时 else").classes("ah-form-subtitle")
            render_steps(
                ui.element("div").classes("ah-substeps w-full"),
                step.setdefault("else", []),
                changed,
                depth=1,
            )

        if kind == "set":
            ui.label("🧮 变量计算 set").classes("ah-form-subtitle")
            kv_editor(ui.element("div").classes("w-full"), ensure_dict(step, "set"), changed)

        if kind == "assert":
            ui.input("断言失败提示", value=as_text(step.get("message", ""))).on_value_change(
                lambda e: put(step, "message", e.value, changed)
            )

        if kind == "while":
            ui.number(
                "最大迭代次数", value=float(step.get("max_iterations") or 10), min=1, max=100
            ).on_value_change(
                lambda e: put(step, "max_iterations", int(e.value or 1), changed)
            )

        if kind == "browser":
            action = as_text(step.get("action", ""))

            def text_field(key: str, label: str) -> None:
                ui.input(label, value=as_text(step.get(key, ""))).on_value_change(
                    lambda e: put(step, key, e.value, changed)
                )

            def number_field(key: str, label: str, minimum: float = 0) -> None:
                current = step.get(key)
                ui.number(
                    label,
                    value=float(current) if isinstance(current, (int, float)) else 0,
                    min=minimum,
                    step=100,
                ).on_value_change(lambda e: put(step, key, int(e.value or 0), changed))

            def on_action(e: Any) -> None:
                put(step, "action", e.value, changed)
                rebuild_list()

            ui.select(
                _options(action, BROWSER_STEP_ACTIONS),
                value=action,
                label="浏览器动作",
            ).on_value_change(on_action)
            if action == "goto":
                text_field("url", "目标地址 url")
                text_field("wait_until", "等待时机 wait_until（默认 domcontentloaded）")
                number_field("wait_ms", "打开后额外等待（毫秒）")
            elif action == "wait":
                number_field("ms", "等待时长（毫秒）", 500)
            elif action == "wait_selector":
                text_field("selector", "元素选择器 selector")
                number_field("timeout_ms", "超时（毫秒）")
            elif action == "click":
                text_field("selector", "元素选择器 selector")
                number_field("timeout_ms", "超时（毫秒）")
            elif action == "click_text":
                text_field("text", "按钮/链接文案 text")
            elif action == "fill":
                text_field("selector", "输入框选择器 selector")
                text_field("value", "填入内容 value")
                number_field("timeout_ms", "超时（毫秒）")
            elif action == "press":
                text_field("selector", "元素选择器 selector")
                text_field("key", "按键 key（如 Enter）")
            elif action == "eval":
                text_field("script", "脚本 script")
            elif action == "text":
                text_field("selector", "元素选择器 selector（默认 body）")
                number_field("timeout_ms", "超时（毫秒）")
            elif action == "expect_response_click":
                text_field("url_contains", "响应地址包含 url_contains")
                text_field("selector", "点击元素 selector")
                text_field("text", "或按文案点击 text")
                text_field("script", "或脚本点击 script")
                number_field("timeout_ms", "超时（毫秒）")
            elif action == "screenshot":
                text_field("path", "保存路径 path")
            text_field("var", "结果变量名 var")
            text_field("detail", "成功后详情 detail")

        ui.label("🔀 执行条件 when").classes("ah-form-subtitle")
        when_editor(ui.element("div").classes("w-full"), step, changed)

        with ui.row().classes("ah-form-grid w-full"):
            with ui.column().classes("ah-form-col"):
                ui.label("步骤级变量 vars").classes("ah-muted text-caption")
                kv_editor(
                    ui.element("div").classes("w-full"),
                    ensure_dict(step, "vars"),
                    changed,
                )
            if kind != "browser":
                with ui.column().classes("ah-form-col"):
                    ui.label("请求参数 params").classes("ah-muted text-caption")
                    kv_editor(
                        ui.element("div").classes("w-full"),
                        ensure_dict(step, "params"),
                        changed,
                    )
        ui.label("🛡 错误软跳过 on_error（关键词 → 提示）").classes("ah-form-subtitle")
        kv_editor(
            ui.element("div").classes("w-full"),
            ensure_dict(step, "on_error"),
            changed,
        )
        ui.input("条件不满足时的说明", value=as_text(step.get("else_detail", ""))).on_value_change(
            lambda e: put(step, "else_detail", e.value, changed)
        )

        if kind in ("repeat", "foreach", "while"):
            ui.label("↻ 循环体子步骤").classes("ah-form-subtitle")
            render_steps(
                ui.element("div").classes("ah-substeps w-full"),
                step.setdefault("steps", []),
                changed,
                depth=1,
            )


def render_steps(
    host: ui.element,
    steps: list[dict[str, Any]],
    changed: Change,
    *,
    depth: int = 0,
) -> None:
    """渲染步骤列表，支持增删、上下移动与折叠。"""

    def move(index: int, delta: int) -> None:
        target = index + delta
        if 0 <= target < len(steps):
            steps[index], steps[target] = steps[target], steps[index]
            changed()
            rebuild()

    def remove(index: int) -> None:
        steps.pop(index)
        changed()
        rebuild()

    def add() -> None:
        steps.append({"kind": "op", "label": "新步骤", "flow_id": "new_flow"})
        changed()
        rebuild()

    def rebuild() -> None:
        host.clear()
        with host:
            for index, step in enumerate(steps):
                kind = as_text(step.get("kind", "op"))
                title = f"#{index + 1} [{kind}] {as_text(step.get('label', '未命名'))}"
                expansion = ui.expansion(title, icon="tune", value=depth > 0).classes(
                    "ah-list-item w-full"
                )
                with expansion:
                    with ui.row().classes("w-full justify-end gap-1 q-mb-xs"):
                        ui.button(
                            icon="arrow_upward", on_click=lambda _, i=index: move(i, -1)
                        ).props("flat dense round size=xs").tooltip("上移")
                        ui.button(
                            icon="arrow_downward", on_click=lambda _, i=index: move(i, 1)
                        ).props("flat dense round size=xs").tooltip("下移")
                        ui.button(
                            icon="delete", on_click=lambda _, i=index: remove(i)
                        ).props("flat dense round size=xs color=negative").tooltip("删除步骤")
                    fields = ui.element("div").classes("w-full")
                    step_fields(fields, step, changed, rebuild)
            ui.button("＋ 添加步骤", icon="add", on_click=add).props(
                "flat dense size=sm color=primary"
            )

    rebuild()


def render_requests(host: ui.element, requests: dict[str, Any], changed: Change) -> None:
    """渲染 HTTP 引擎的请求定义表。"""

    def save(values: dict[str, Any]) -> None:
        requests.clear()
        requests.update(values)
        changed()
        rebuild()

    def add() -> None:
        values = dict(requests)
        index = 1
        while f"request{index}" in values:
            index += 1
        values[f"request{index}"] = {
            "url": "https://example.com/api",
            "method": "GET",
            "params": {},
            "ok_field": "iRet",
            "ok_values": [0],
        }
        save(values)

    def rebuild() -> None:
        host.clear()
        with host:
            for name, spec in requests.items():
                spec = spec if isinstance(spec, dict) else {}
                title = f"{name} · {as_text(spec.get('method', 'GET'))} · {as_text(spec.get('url', ''))}"
                expansion = ui.expansion(title, icon="http").classes("ah-list-item w-full")
                with expansion:
                    with ui.row().classes("w-full items-center gap-2 q-mb-xs"):
                        name_input = ui.input("请求名（flow_id）", value=name).classes("flex-1")

                        def on_name(e: Any, old: str = name) -> None:
                            new = str(e.value or "").strip()
                            if not new or new == old:
                                return
                            values = dict(requests)
                            if new in values:
                                ui.notify(f"请求名「{new}」已存在", type="warning")
                                return
                            values[new] = values.pop(old)
                            save(values)

                        def remove(old: str = name) -> None:
                            values = dict(requests)
                            values.pop(old, None)
                            save(values)

                        name_input.on_value_change(on_name)
                        ui.button(
                            icon="delete", on_click=lambda _, o=name: remove(o)
                        ).props("flat dense round size=sm color=negative").tooltip("删除请求")

                    with ui.row().classes("ah-form-grid w-full"):
                        ui.input("URL", value=as_text(spec.get("url", ""))).on_value_change(
                            lambda e, s=spec: put(s, "url", e.value, changed)
                        )
                        ui.select(
                            _options(spec.get("method", "GET"), METHODS),
                            value=as_text(spec.get("method", "GET")),
                            label="方法",
                        ).on_value_change(lambda e, s=spec: put(s, "method", e.value, changed))
                        ui.select(
                            _options(spec.get("auth", "none"), AUTHS),
                            value=as_text(spec.get("auth", "none")),
                            label="认证",
                        ).on_value_change(lambda e, s=spec: put(s, "auth", e.value, changed))

                    ui.input("JSON 请求体 body", value=as_text(spec.get("body", ""))).on_value_change(
                        lambda e, s=spec: put(s, "body", e.value, changed)
                    )
                    with ui.row().classes("ah-form-grid w-full"):
                        with ui.column().classes("ah-form-col"):
                            ui.label("请求参数 params").classes("ah-muted text-caption")
                            kv_editor(
                                ui.element("div").classes("w-full"),
                                ensure_dict(spec, "params"),
                                changed,
                            )
                        with ui.column().classes("ah-form-col"):
                            ui.label("额外请求头 headers").classes("ah-muted text-caption")
                            kv_editor(
                                ui.element("div").classes("w-full"),
                                ensure_dict(spec, "headers"),
                                changed,
                            )
                    with ui.row().classes("ah-form-grid w-full"):
                        ui.input("成功字段", value=as_text(spec.get("ok_field", ""))).on_value_change(
                            lambda e, s=spec: put(s, "ok_field", e.value, changed)
                        )
                        ui.input("状态码字段", value=as_text(spec.get("code_field", ""))).on_value_change(
                            lambda e, s=spec: put(s, "code_field", e.value, changed)
                        )
                        ui.select(
                            _options(spec.get("text_mode", "json"), TEXT_MODES),
                            value=as_text(spec.get("text_mode", "json")),
                            label="文本解析",
                        ).on_value_change(
                            lambda e, s=spec: put(s, "text_mode", e.value, changed)
                        )
                    string_list_editor(
                        ui.element("div").classes("w-full"),
                        spec.setdefault("ok_values", []),
                        changed,
                        "成功值（逗号分隔，__nonempty__ 表示非空）",
                    )
                    string_list_editor(
                        ui.element("div").classes("w-full"),
                        spec.setdefault("bad_values", []),
                        changed,
                        "失败值（逗号分隔）",
                    )
                    string_list_editor(
                        ui.element("div").classes("w-full"),
                        spec.setdefault("done_tokens", []),
                        changed,
                        "已达成关键词（逗号分隔）",
                    )
                    ui.input("失败字段名", value=as_text(spec.get("bad_field", ""))).on_value_change(
                        lambda e, s=spec: put(s, "bad_field", e.value, changed)
                    )
                    ui.label("正则提取 regex").classes("ah-form-subtitle")
                    kv_editor(
                        ui.element("div").classes("w-full"),
                        ensure_dict(spec, "regex"),
                        changed,
                    )
            ui.button("＋ 添加请求", icon="add", on_click=add).props(
                "flat dense size=sm color=primary"
            )

    rebuild()


def render_time_windows(
    host: ui.element, windows: list[dict[str, Any]], changed: Change
) -> None:
    """渲染时间窗口列表。"""

    def move(index: int, delta: int) -> None:
        target = index + delta
        if 0 <= target < len(windows):
            windows[index], windows[target] = windows[target], windows[index]
            changed()
            rebuild()

    def remove(index: int) -> None:
        windows.pop(index)
        changed()
        rebuild()

    def add() -> None:
        windows.append({"start": "2026-01-01T00:00:00", "end": "2026-12-31T23:59:59", "vars": {}})
        changed()
        rebuild()

    def rebuild() -> None:
        host.clear()
        with host:
            for index, window in enumerate(windows):
                with ui.card().classes("ah-form-item w-full q-pa-sm"):
                    with ui.row().classes("w-full items-center gap-2"):
                        ui.label(f"窗口 {index + 1}").classes("ah-muted text-caption flex-1")
                        ui.button(
                            icon="arrow_upward", on_click=lambda _, i=index: move(i, -1)
                        ).props("flat dense round size=xs").tooltip("上移")
                        ui.button(
                            icon="arrow_downward", on_click=lambda _, i=index: move(i, 1)
                        ).props("flat dense round size=xs").tooltip("下移")
                        ui.button(
                            icon="delete", on_click=lambda _, i=index: remove(i)
                        ).props("flat dense round size=xs color=negative").tooltip("删除窗口")
                    with ui.row().classes("ah-form-grid w-full"):
                        ui.input("开始时间", value=as_text(window.get("start", ""))).on_value_change(
                            lambda e, w=window: put(w, "start", e.value, changed)
                        )
                        ui.input("结束时间", value=as_text(window.get("end", ""))).on_value_change(
                            lambda e, w=window: put(w, "end", e.value, changed)
                        )
                    ui.label("命中时注入的变量").classes("ah-muted text-caption")
                    kv_editor(
                        ui.element("div").classes("w-full"),
                        ensure_dict(window, "vars"),
                        changed,
                    )
            ui.button("＋ 添加时间窗口", icon="add", on_click=add).props(
                "flat dense size=sm color=primary"
            )

    rebuild()


def render_form(host: ui.element, config: dict[str, Any], changed: Change) -> None:
    """在 host 中渲染完整表单；config 会被原地修改。"""
    holder: dict[str, ui.element] = {}

    def rebuild_engine_fields() -> None:
        area = holder["engine"]
        area.clear()
        with area:
            if as_text(config.get("engine")) == "ide":
                with ui.row().classes("ah-form-grid w-full"):
                    ui.input("activity_id", value=as_text(config.get("activity_id", ""))).on_value_change(
                        lambda e: put(config, "activity_id", e.value, changed)
                    )
                    ui.input("活动页 URL", value=as_text(config.get("url", ""))).on_value_change(
                        lambda e: put(config, "url", e.value, changed)
                    )
                ui.switch(
                    "执行前自动绑定角色", value=config.get("role_binding") is True
                ).on_value_change(lambda e: put(config, "role_binding", e.value, changed))
            else:
                ui.input("活动页 URL", value=as_text(config.get("url", ""))).on_value_change(
                    lambda e: put(config, "url", e.value, changed)
                )
                ui.switch(
                    "先读取道聚城角色", value=config.get("require_role") is True
                ).on_value_change(lambda e: put(config, "require_role", e.value, changed))
                string_list_editor(
                    ui.element("div").classes("w-full"),
                    config.setdefault("required_credentials", []),
                    changed,
                    "必需凭证 key（逗号分隔，缺失则跳过）",
                )

    def on_engine(e: Any) -> None:
        config["engine"] = e.value
        changed()
        rebuild_engine_fields()

    host.clear()
    with host:
        with ui.card().classes("ah-card q-pa-md w-full"):
            ui.label("📝 基础信息").classes("ah-section-title")
            with ui.row().classes("ah-form-grid w-full"):
                ui.input("活动 code", value=as_text(config.get("code", ""))).on_value_change(
                    lambda e: put(config, "code", e.value, changed)
                )
                ui.input("中文名称", value=as_text(config.get("name", ""))).on_value_change(
                    lambda e: put(config, "name", e.value, changed)
                )
                ui.select(
                    _options(config.get("engine", "http"), ENGINES),
                    value=as_text(config.get("engine", "http")),
                    label="引擎",
                ).on_value_change(on_engine)
            ui.input("活动说明", value=as_text(config.get("description", ""))).on_value_change(
                lambda e: put(config, "description", e.value, changed)
            )
            ui.switch(
                "一次完成（奖励只需领一次；仅作元数据，不在卡片打标签）",
                value=config.get("one_time") is True,
            ).on_value_change(lambda e: put(config, "one_time", bool(e.value), changed))
            ui.switch(
                "需手动条件（核心领取必须用户先动手，如短信绑定/预约；卡片显示「需手动」标签）",
                value=config.get("manual_required") is True,
            ).on_value_change(
                lambda e: put(config, "manual_required", bool(e.value), changed)
            )
            ui.input(
                "补充说明与前置条件（手动前提、设置说明、凭证要求等，详情弹窗展示）",
                value=as_text(config.get("manual_notes", "")),
            ).on_value_change(lambda e: put(config, "manual_notes", e.value, changed))
            holder["engine"] = ui.element("div").classes("w-full")

            def on_disabled_change(e: Any) -> None:
                # 开关统一表达「是否禁用」：既有 disabled 字段，也有 unavailable_reason。
                # 打开 → 记录 disabled=true；关闭 → 同时清空两者，确保真正恢复启用。
                if e.value:
                    put(config, "disabled", True, changed)
                else:
                    put(config, "disabled", False, changed)
                    put(config, "unavailable_reason", "", changed)
                    reason = holder.get("reason_input")
                    if isinstance(reason, ui.input):
                        reason.value = ""

            reason_input: ui.input = ui.input(
                "不可用原因（非空则标记不可用，看板显示原因）",
                value=as_text(config.get("unavailable_reason", "")),
            )
            holder["reason_input"] = reason_input

            def on_reason_change(e: Any) -> None:
                put(config, "unavailable_reason", e.value, changed)
                # 原因非空即视为禁用，同步开关 UI；清空原因但 disabled 仍为 true 时保持禁用
                switch = holder.get("disabled_switch")
                if isinstance(switch, ui.switch):
                    switch.value = bool(e.value) or config.get("disabled") is True

            reason_input.on_value_change(on_reason_change)
            with ui.row().classes("w-full items-center gap-4 q-mt-sm"):
                holder["disabled_switch"] = ui.switch(
                    "禁用此活动（看板归档、执行前拦截）",
                    value=config.get("disabled") is True
                    or bool(config.get("unavailable_reason")),
                ).on_value_change(on_disabled_change)
                ui.label("与「不可用原因」任一生效即禁用；时间窗全部结束后看板自动归档").classes(
                    "ah-muted text-caption"
                )

        with ui.expansion("⏰ 时间窗口（不填表示长期有效）", icon="schedule").classes(
            "ah-form-section w-full"
        ):
            render_time_windows(
                ui.element("div").classes("w-full"),
                config.setdefault("time_windows", []),
                changed,
            )

        if as_text(config.get("engine")) == "http":
            with ui.expansion("🌐 请求定义 requests", icon="http").classes(
                "ah-form-section w-full"
            ):
                render_requests(
                    ui.element("div").classes("w-full"),
                    config.setdefault("requests", {}),
                    changed,
                )

        with ui.expansion("⚡ 执行步骤 steps", icon="list_alt", value=True).classes(
            "ah-form-section w-full"
        ):
            render_steps(
                ui.element("div").classes("w-full"),
                config.setdefault("steps", []),
                changed,
            )

    rebuild_engine_fields()
