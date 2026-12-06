"""执行日志父节点文案：有子步骤时不重复打印详情。"""

from __future__ import annotations

from app.ui.pages.runner_page import brief_task_message


def test_brief_message_with_steps() -> None:
    full = "编年史处理完成｜使用角色：东北一区-Kylo；任务 001 已领取；领取经验 0 项"
    assert brief_task_message(full, has_steps=True) == "编年史处理完成"


def test_brief_message_without_steps() -> None:
    full = "聚豆余额 162｜当前余额：162 聚豆；历史累计获取：937 聚豆"
    assert brief_task_message(full, has_steps=False) == full
