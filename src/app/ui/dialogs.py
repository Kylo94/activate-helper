"""弹窗挂载位置：避免页面局部刷新把正在打开的弹窗一并删掉。

NiceGUI 的事件回调会在「触发元素的父槽」内执行，因此从工作台活动卡片里
点「设置」直接 ``with ui.dialog()`` 创建弹窗时，弹窗会成为卡片容器
（``holder["area"]``）的子节点。工作台每 30 秒刷新或账号状态变更都会
``area.clear()`` 重建卡片，弹窗随之被销毁，表现为「窗口莫名其妙自动关闭」。

把这类弹窗挂到当前 client 的根槽（``client.layout.default_slot``），
既保留弹窗所属客户端隔离，又不受任何页面局部重绘影响。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from nicegui import context, ui


@contextmanager
def root_dialog() -> Iterator[ui.dialog]:
    """在当前客户端根槽中创建弹窗，供 ``with root_dialog() as dlg, ui.card()...`` 使用。"""
    with context.client.layout.default_slot:
        with ui.dialog() as dlg:
            yield dlg
