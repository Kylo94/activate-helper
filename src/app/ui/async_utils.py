"""NiceGUI 后台任务调度：把当前 client / slot 上下文带进新任务。

``asyncio.create_task`` 创建的新任务不会继承 NiceGUI 按 asyncio task 维护的
slot 栈；任务里一旦创建元素（如 ``.tooltip()``）或调用 ``ui.notify`` 就会抛
``RuntimeError: The current slot cannot be determined because the slot stack
for this task is empty``。这里统一用 ``background_tasks.create_or_defer`` 把
当前上下文带进新任务；必须在有 NiceGUI 上下文的回调里调用（事件回调、
timer 回调、``client.safe_invoke`` 或已带上下文的异步任务内）。
"""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Any

from nicegui import background_tasks, context


def spawn(
    coro: Awaitable[Any], *, name: str = "ui-task", anchor: Any = None
) -> None:
    """在当前 NiceGUI 上下文里后台执行协程，保留 slot/client 上下文。

    ``anchor`` 可指定稳定的容器元素或 slot：若任务会重绘发起点击的控件所在
    容器（如列表卡片被 clear 重建），必须传外层稳定容器，避免任务结束时
    原控件的 slot 已被删除，后续 ``ui.notify`` 等操作抛 RuntimeError。
    """
    slot = anchor if anchor is not None else context.slot
    background_tasks.create_or_defer(coro, name=name, context=slot)
