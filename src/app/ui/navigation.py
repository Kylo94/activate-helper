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
    """
    tab = _tab_values.get(name)
    if _tabs is not None and tab is not None:
        _tabs.set_value(tab)
