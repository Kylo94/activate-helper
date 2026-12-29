"""工作台操作区：账号勾选移入登录态卡片、动作栏并入操作区的回归测试。"""

from __future__ import annotations

from pathlib import Path

from app.ui import session_check_card
from app.ui.pages import dashboard_page


def test_dashboard_removes_separate_run_account_bar() -> None:
    src = Path(dashboard_page.__file__).read_text(encoding="utf-8")
    assert "执行账号" not in src
    assert "run_account_area" not in src
    assert "render_run_account_checks" not in src
    assert "with ui.menu()" not in src


def test_session_tiles_carry_run_account_checkboxes() -> None:
    src = Path(session_check_card.__file__).read_text(encoding="utf-8")
    assert "account_selected" in src
    assert "on_account_toggle" in src
    assert "ui.checkbox(" in src
    assert "勾选后「开始领取」会执行该账号" in src


def test_operations_panel_holds_actions_and_blocks_start_during_check() -> None:
    src = Path(dashboard_page.__file__).read_text(encoding="utf-8")
    assert "def render_actions() -> None:" in src
    for label in ("终止", "开始领取"):
        assert label in src
    # 活动全选已移入活动列表顶部工具条，不再出现在操作区动作栏
    actions_block = src[src.index("def render_actions"):src.index("def on_checking_change")]
    assert "全选" not in actions_block
    assert "全不选" not in actions_block
    drawer_block = src[src.index("activity_drawer_text") : src.index("def render(settings")]
    assert "ah-activity-toolbar" in drawer_block or "ah-activity-toolbar" in src
    assert '"全选"' in src and '"全不选"' in src
    assert "ah-select-group" in src
    assert "def sync_start_enabled() -> None:" in src
    assert "running[\"active\"] or checking[\"value\"]" in src
    assert "def on_checking_change(active: bool) -> None:" in src
