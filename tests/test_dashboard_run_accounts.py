"""工作台「运行账号」勾选菜单的回归测试。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from app.ui.pages import dashboard_page


def test_format_run_accounts_button_label() -> None:
    accounts = [SimpleNamespace(id=1, name="大号"), SimpleNamespace(id=2, name="小号")]
    assert dashboard_page.format_run_accounts_button([1, 2], accounts) == "运行账号 · 全部 2 个"
    assert dashboard_page.format_run_accounts_button([1], accounts) == "运行账号 · 已选 1/2"
    assert dashboard_page.format_run_accounts_button([], accounts) == "运行账号 · 已选 0/2"
    assert dashboard_page.format_run_accounts_button([1], []) == "运行账号 · 请先添加"


def test_run_accounts_use_checkbox_menu_instead_of_select() -> None:
    """运行账号点开后是带复选框的菜单，直接勾选即可，不再藏在多选下拉里。"""
    src = Path(dashboard_page.__file__).read_text(encoding="utf-8")
    assert "with ui.menu()" in src
    assert "ui.checkbox(" in src
    assert "format_run_accounts_button(" in src
    assert "ui.select(" not in src
