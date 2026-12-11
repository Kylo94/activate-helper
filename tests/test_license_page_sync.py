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


def test_activate_confirms_when_already_licensed() -> None:
    """已激活的 QQ 再激活必须二次确认，确认后才提交，不能静默直接提交。"""
    src = inspect.getsource(license_page.render)
    # 先查当前授权状态，已授权才走确认分支
    assert "license_status(qq, settings" in src
    assert "if not current.valid:" in src
    assert "submit_activate(code, qq)" in src
    # 确认框给出到期时间与续期语义（同码叠加、换码覆盖），且取消与确认分开
    assert "确认再次激活" in src
    assert "current.expires_at" in src
    assert "current.remaining_text" in src
    assert "叠加" in src
    assert "覆盖当前授权" in src
    assert "on_click=confirm_dlg.close" in src
    assert 'on_click=confirm' in src
