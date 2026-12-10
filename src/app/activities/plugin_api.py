"""授权服务端下发的 Python 活动插件的注册入口。

插件源码里写 ``from app.activities.plugin_api import register_activity``
并用 ``@register_activity`` 装饰活动类。插件与内置活动同名 code 时按
「修复覆盖」语义处理：替换内置实现并标记为 paid，使免费活动也能热修复。
"""

from __future__ import annotations

from app.activities import registry
from app.activities.base import Activity

__all__ = ["register_activity"]


def register_activity(activity_cls: type[Activity]) -> type[Activity]:
    """注册服务端下发的活动插件；同 code 覆盖内置，用于 bug 修复。"""
    return registry.register_paid(activity_cls, replace=True)
