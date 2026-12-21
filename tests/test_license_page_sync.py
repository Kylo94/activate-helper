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


def test_account_qq_rejects_empty_and_prefix_only() -> None:
    """空 uin / 纯字母前缀 / 全 0 不得被当成 QQ（否则客户端兜底成 '0' 去激活）。"""
    from app.accounts import GameAccount
    from app.ui.pages.license_page import _account_qq

    def acc(uin: str) -> GameAccount:
        return GameAccount(id=1, name="t", uin=uin)

    assert _account_qq(None) == ""
    assert _account_qq(acc("")) == ""
    assert _account_qq(acc("oOdD")) == ""
    assert _account_qq(acc("000")) == ""
    assert _account_qq(acc("0903467977")) == "903467977"
    assert _account_qq(acc("123456")) == "123456"


def test_default_account_prefers_licensed() -> None:
    """默认授权账号优先落在「有 QQ 且已授权」的号，让已有激活状态立刻可见。"""
    from types import SimpleNamespace

    from app.ui.pages import license_page

    accounts = [
        SimpleNamespace(id=1, name="新号未填QQ", uin=""),
        SimpleNamespace(id=2, name="已授权", uin="123456"),
        SimpleNamespace(id=3, name="另一个号", uin="654321"),
    ]
    # 只有 id=2 已授权
    license_page.list_accounts = lambda: accounts  # type: ignore[assignment]
    license_page.get_machine_id = lambda: "M1"  # type: ignore[assignment]
    import app.license as lic

    lic.license_status = lambda qq, settings, machine_id=None: SimpleNamespace(  # type: ignore[assignment]
        valid=(qq == "123456")
    )

    try:
        assert license_page.pick_default_account(object()) == 2  # type: ignore[arg-type]
    finally:
        import importlib

        importlib.reload(license_page)
        importlib.reload(lic)


def test_support_group_button_copies_group_number() -> None:
    """授权页「一键加群」按钮：复制群号到剪贴板 + 反馈提示，群号走公共常量。"""
    from app.core.constants import SUPPORT_QQ_GROUP

    assert SUPPORT_QQ_GROUP == "1109838425"
    src = inspect.getsource(license_page.render)
    assert "一键加群" in src
    assert "copy_group_and_notify" in src
    assert "navigator.clipboard.writeText" in src
    assert "SUPPORT_QQ_GROUP" in src
    assert "私聊群主" in src


def test_reread_notice_button_opens_readonly_dialog() -> None:
    """授权页「重新阅读使用须知」按钮：复用 usage_notice 的只读弹窗，不重走门槛。"""
    from app.ui import usage_notice

    assert "open_notice_dialog" in usage_notice.__all__
    src = inspect.getsource(license_page.render)
    assert "重新阅读使用须知" in src
    assert "usage_notice.open_notice_dialog" in src
    # 只读弹窗复用同一份正文，不含倒计时/同意门槛，已同意用户也能随时看
    dlg_src = inspect.getsource(usage_notice.open_notice_dialog)
    assert "_render_notice_body()" in dlg_src
    assert "AGREEMENT_DELAY_SECONDS" not in dlg_src
    assert "mark_agreed" not in dlg_src


def test_no_blank_qq_activation_and_global_sync() -> None:
    """授权页：空 QQ 拦截激活、账号独立、同步走全局已授权账号。"""
    src = inspect.getsource(license_page.render)
    # 空 QQ 不再兜底 '0' 去查/激活，而是提示补录
    assert "未填写 QQ 号，请先到「账号」页补录" in src
    assert "无法激活" in src
    assert "_account_qq(account)" in src
    # 账号选择器独立于全局 selected_account_id
    assert 'label="授权账号"' in src
    assert "selected_id" in src
    # 同步不再绑死选中账号的 qq
    assert "remote.sync_on_start" in src
    assert "on_progress=on_progress" in src
