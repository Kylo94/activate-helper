"""UI 页签导航：让页面之间可互相跳转。"""

from __future__ import annotations

import json

from nicegui import context, ui
from nicegui.slot import Slot

_tabs: ui.tabs | None = None
_tab_values: dict[str, ui.tab] = {}
# 按 client 保存页签映射：多开浏览器或重连时，避免全局对象指向已失效的客户端
_CLIENT_TABS: dict[str, tuple[ui.tabs, dict[str, ui.tab]]] = {}


def _current_client_id() -> str | None:
    try:
        stack = Slot.get_stack()
        if not stack:
            return None
        return stack[-1].parent.client.id
    except Exception:  # noqa: BLE001 - 无客户端上下文（如单元测试）时回退全局映射
        return None


def register(tabs: ui.tabs, mapping: dict[str, ui.tab]) -> None:
    global _tabs, _tab_values
    _tabs = tabs
    _tab_values = mapping
    client_id = None
    try:
        client = context.client
        client_id = client.id
        _CLIENT_TABS[client_id] = (tabs, mapping)
        client.on_delete(lambda cid=client_id: _CLIENT_TABS.pop(cid, None))
    except Exception:  # noqa: BLE001 - 无客户端上下文时只保存全局映射
        pass


def _tabs_for_current_client() -> tuple[ui.tabs | None, dict[str, ui.tab]]:
    client_id = _current_client_id()
    if client_id is not None:
        pair = _CLIENT_TABS.get(client_id)
        if pair is not None:
            return pair
    return _tabs, _tab_values


def go(name: str) -> None:
    """切换到指定页签。name: workbench/accounts/activities/records。

    dashboard/runner 为旧名兼容，均指向工作台。
    Quasar 的 ``tabs`` 值绑定的是页签的 name（如「账号」），不能直接传
    ``ui.tab`` 元素对象，否则 ``set_value`` 不生效（「去处理」点了没反应）。
    """
    tabs, mapping = _tabs_for_current_client()
    tab = mapping.get(name)
    if tabs is None or tab is None:
        return
    value = str(getattr(tab, "_props", {}).get("name") or "")
    if not value:
        return
    tabs.set_value(value)
    # 兜底：部分页面状态下仅更新服务端 model 可能不触发前端视图切换，
    # 直接在浏览器里点击对应页签，确保「去处理」等跨页跳转稳定生效。
    label = str(getattr(tab, "_props", {}).get("label") or value)
    try:
        ui.run_javascript(
            "(() => {"
            f" const label = {json.dumps(label, ensure_ascii=False)};"
            " const tabs = Array.from(document.querySelectorAll('.ah-tabs .q-tab'));"
            " const target = tabs.find(el => (el.textContent || '').trim() === label);"
            " if (target) target.click();"
            "})();"
        )
    except Exception:  # noqa: BLE001 - 无客户端上下文（测试）时忽略
        pass
