"""UI 页签导航：让页面之间可互相跳转。"""

from __future__ import annotations

from nicegui import ui

_tabs: ui.tabs | None = None
_tab_values: dict[str, ui.tab] = {}


def register(tabs: ui.tabs, mapping: dict[str, ui.tab]) -> None:
    global _tabs, _tab_values
    _tabs = tabs
    _tab_values = mapping


def go(name: str) -> None:
    """切换到指定页签。name: workbench/accounts/activities/records。

    dashboard/runner 为旧名兼容，均指向工作台。
    Quasar 的 ``tabs`` 值绑定的是页签的 name（如「账号」），不能直接传
    ``ui.tab`` 元素对象，否则 ``set_value`` 不生效（「去处理」点了没反应）。
    """
    tab = _tab_values.get(name)
    if _tabs is None or tab is None:
        return
    value = str(getattr(tab, "_props", {}).get("name") or "")
    if not value:
        return
    _tabs.set_value(value)
