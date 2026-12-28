"""工作台「执行账号」内联勾选的回归测试。"""

from __future__ import annotations

from pathlib import Path

from app.ui.pages import dashboard_page


def test_dashboard_run_accounts_are_inline_checkboxes_without_popup() -> None:
    """运行账号直接以复选框平铺在操作栏，不再点按钮弹出菜单再勾选。"""
    src = Path(dashboard_page.__file__).read_text(encoding="utf-8")
    assert "with ui.menu()" not in src
    assert "ah-run-account-btn" not in src
    assert 'holder["run_account_area"]' in src
    assert "def render_run_account_checks()" in src
    assert "for account in account_rows:" in src
    assert "ui.checkbox(" in src
    assert "on_change=lambda e, aid=account.id: on_run_check(" in src
    assert "ah-run-account-chip" in src
