"""Web 页面体验打磨回归：P0 明确缺陷 + P1/P2 用户习惯修复。"""

from __future__ import annotations

from pathlib import Path

from app.ui import app as ui_app
from app.ui import theme
from app.ui.pages import (
    accounts_page,
    activities_page,
    dashboard_page,
    records_page,
)


def _src(module: object) -> str:
    return Path(module.__file__).read_text(encoding="utf-8")  # type: ignore[arg-type]


def test_dark_theme_selector_matches_nicegui_body_class() -> None:
    """暗色变量必须挂在 body.body--dark 上，否则 Quasar 暗色与浅色变量错位。"""
    css = theme._CSS
    assert "body.body--dark" in css
    assert "--ah-surface: #191E33" in css.split("body.body--dark")[1]
    # Web 主色与桌面启动器一致
    assert theme.PRIMARY == "#2563EB"
    assert "--ah-primary: #2563EB" in css


def test_dashboard_expands_activities_and_labels_start_button() -> None:
    """活动列表默认展开；开始按钮写明已选数量，未选时自动展开定位。"""
    src = _src(dashboard_page)
    assert 'ui.expansion("🎴 活动列表", icon="unfold_more", value=True)' in src
    assert 'f"开始领取（已选 {len(checked_codes())}）"' in src
    assert "drawer.value = True" in src
    assert ".ah-activity-drawer" in src


def test_tabs_put_advanced_definition_editor_last() -> None:
    """一级页签末位为「活动脚本」，与工作台卡片「设置」区分。"""
    lines = _src(ui_app).splitlines()
    tabs = [line for line in lines if "ui.tab(" in line]
    assert len(tabs) == 4
    assert 'ui.tab("活动脚本", icon="code")' in tabs[-1]
    assert 'ui.tab("活动设置"' not in "\n".join(tabs)


def test_records_toolbar_precedes_table_and_detail_button_available() -> None:
    src = _src(records_page)
    assert src.index('ui.label("🕘 运行记录")') < src.index("table = ui.table(")
    assert 'ui.button(icon="list_alt")' in src
    assert "auto_awesome" not in src


def test_accounts_single_account_compact_and_rescan_label() -> None:
    src = _src(accounts_page)
    assert 'with ui.card().classes("ah-card ah-account-panel q-pa-md w-full q-mb-md"):' in src
    assert 'holder["account_area"] = ui.element("div")' in src
    assert 'classes("w-full ah-account-tabbar")' in src
    assert 'action_label = "重新扫码"' in src


def test_delete_definition_has_visual_confirmation_and_timeout() -> None:
    src = _src(activities_page)
    assert 'holder["delete_btn"]' in src
    assert 'btn.set_text("再点确认删除")' in src
    assert "ui.timer(5.0, lambda: _cancel_delete_confirm(filename), once=True)" in src


def test_records_message_column_cannot_push_detail_button_offscreen() -> None:
    """结果说明列吃剩余宽度并省略截断；明细按钮列固定，不因长文本被顶出可视区。"""
    css = theme._CSS
    assert ".ah-table table { table-layout: fixed; width: 100%; }" in css
    msg_block = css.split(".ah-record-message {", 1)[1].split("}", 1)[0]
    # 截断宽度不能绑定 vw：页面有 max-width，全屏时 vw 放大反而挤掉最右列
    assert "vw" not in msg_block
    assert "max-width: 100%" in msg_block

    src = _src(records_page)
    assert src.index('"name": "message"') < src.index('"name": "detail"')
    msg_section = src.split('"name": "message"', 1)[1].split("},", 1)[0]
    assert "min-width" not in msg_section
    assert "width" not in msg_section
    detail_section = src.split('"name": "detail"', 1)[1].split("},", 1)[0]
    assert '"style": "width:64px"' in detail_section
    assert '"headerStyle": "width:64px"' in detail_section



def test_dashboard_persists_shared_selection_to_activity_settings() -> None:
    """工作台勾选同时写数据库启用表，避免定时任务读不到活动而空跑。"""
    src = _src(dashboard_page)
    assert "services.sync_enabled_activities(codes)" in src
    assert "services.sync_enabled_activities(" in src
    # 打开工作台时也要把已保存的共享勾选回填给数据库
    assert "if run_ids and has_selection:" in src
