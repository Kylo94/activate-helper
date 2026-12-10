"""授权页同步反馈：成功文案与同步后主动刷新活动列表。"""

from __future__ import annotations

import inspect

from app.ui.pages import license_page


def test_sync_success_message_and_refresh() -> None:
    src = inspect.getsource(license_page.render)
    assert "活动已更新到最新" in src
    assert "收费活动已更新" not in src
    # 同步成功后必须通知各页面重读活动注册表，否则要等 30 秒定时刷新
    assert "ui_state.notify_account_changed()" in src
    assert "result.updated" in src
