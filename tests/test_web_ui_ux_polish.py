"""Web 页面体验打磨回归：P0 明确缺陷 + P1/P2 用户习惯修复。"""

from __future__ import annotations

from pathlib import Path

from app.ui import app as ui_app
from app.ui import theme
from app.ui.pages import (
    accounts_page,
    activities_page,
    dashboard_page,
    license_page,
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


def test_license_copy_matches_v2_model_and_localizes_expiry() -> None:
    """授权文案按 v2 模型（2 台机器、QQ 不限、无截止），到期时间本地化。"""
    src = _src(license_page)
    assert "一码最多可用于 2 台机器" in src
    assert "5 个 QQ" not in src
    assert "_format_expiry" in src
    assert license_page._format_expiry("2126-11-27T10:12:21+00:00", "Asia/Shanghai") == (
        "2126-11-27 18:12"
    )
    long_left = license_page._format_remaining(
        "2126-11-27T10:12:21+00:00", "36496 天"
    )
    assert long_left.startswith("约 ") and long_left.endswith(" 年")
    assert "36496 天" not in long_left
    short_left = license_page._format_remaining("2026-12-30T10:12:21+00:00", "5 天")
    assert short_left == "5 天"


def test_dashboard_expands_activities_and_labels_start_button() -> None:
    """活动列表默认展开；开始按钮写明已选数量，未选时自动展开定位。"""
    src = _src(dashboard_page)
    assert 'ui.expansion("🎴 活动列表", icon="unfold_more", value=True)' in src
    assert 'f"开始领取（已选 {len(checked_codes())}）"' in src
    assert "drawer.value = True" in src
    assert ".ah-activity-drawer" in src


def test_tabs_put_advanced_definition_editor_last() -> None:
    """一级页签末位为「活动定义 / 调试」，与工作台卡片「设置」区分。"""
    lines = _src(ui_app).splitlines()
    tabs = [line for line in lines if "ui.tab(" in line]
    assert len(tabs) == 5
    assert 'ui.tab("活动定义 / 调试", icon="tune")' in tabs[-1]
    assert 'ui.tab("活动设置"' not in "\n".join(tabs)


def test_records_toolbar_precedes_table_and_ai_button_is_conditionally_shown() -> None:
    src = _src(records_page)
    assert src.index('ui.label("🕘 运行记录")') < src.index("table = ui.table(")
    assert 'v-if="props.value && props.value.ai"' in src
    assert 'ui.button(icon="auto_awesome"' in src


def test_accounts_single_account_compact_and_rescan_label() -> None:
    src = _src(accounts_page)
    assert 'q-mb-sm self-start max-w-full' in src
    assert 'action_label = "重新扫码"' in src


def test_delete_definition_has_visual_confirmation_and_timeout() -> None:
    src = _src(activities_page)
    assert 'holder["delete_btn"]' in src
    assert 'btn.set_text("再点确认删除")' in src
    assert "ui.timer(5.0, lambda: _cancel_delete_confirm(filename), once=True)" in src
