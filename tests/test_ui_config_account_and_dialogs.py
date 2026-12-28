"""账号页「当前配置账号」标识/对号同步，以及设置弹窗不被局部刷新关闭。"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).parents[1] / "src" / "app" / "ui"


def _src(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_accounts_page_refreshes_tabs_on_account_switch() -> None:
    """点账号标签经 state 通知 sync_selected，必须同步重绘选中态。"""
    src = _src("pages/accounts_page.py")
    sync_fn = src.split("def sync_selected() -> None:", 1)[1].split("\n    def ", 1)[0]
    assert "refresh_accounts()" in sync_fn
    assert 'item_cls = "ah-account-tab" + (" is-selected" if is_sel else "")' in src
    assert 'ui.label(a.name).classes("ah-account-item-name")' in src


def test_accounts_page_marks_current_config_account() -> None:
    """页头与标签栏都明确标出「当前配置账号」，避免多账号分不清。"""
    src = _src("pages/accounts_page.py")
    assert "当前配置账号：#{aid} {name}" in src
    assert 'ui.label("配置账号").classes("ah-section-title")' in src
    assert "点账号标签切换" in src
    assert "拖拽标签左侧的手柄可调整顺序" in src
    assert 'holder["account_meta"]' in src


def test_accounts_page_uses_browser_style_account_tabs() -> None:
    """账号选择改为浏览器标签样式：选中标签高亮并与下方登录渠道面板相连。"""
    page = _src("pages/accounts_page.py")
    css = _src("theme.py")
    assert 'holder["account_area"] = ui.element("div").classes("w-full ah-account-tabbar")' in page
    assert 'with ui.card().classes("ah-card ah-account-panel q-pa-md w-full q-mb-md"):' in page
    assert ".ah-account-tabbar" in css
    assert ".ah-account-tab.is-selected" in css
    assert ".ah-account-tab.is-selected::after" in css
    assert ".ah-account-panel" in css


def test_root_dialog_attaches_to_client_default_slot() -> None:
    """弹窗挂 client 根槽，工作台 30s 刷新清空卡片容器时不会删掉弹窗。"""
    src = _src("dialogs.py")
    assert "context.client.layout.default_slot" in src
    assert "with ui.dialog() as dlg:" in src


def test_settings_dialogs_use_root_dialog() -> None:
    """从工作台卡片打开的四类设置弹窗统一挂根槽。"""
    for rel in (
        "escort_settings.py",
        "activity_settings_dialog.py",
    ):
        src = _src(rel)
        assert "from app.ui.dialogs import root_dialog" in src
        assert "with root_dialog() as dlg" in src
        assert "with ui.dialog() as dlg" not in src
