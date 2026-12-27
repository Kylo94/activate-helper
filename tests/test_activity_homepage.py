"""活动卡片原活动网页外链：homepage 属性与卡片数据/渲染。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from app.activities.base import Activity
from app.activities.registry import all_activities
from app.ui import services


def test_base_activity_homepage_defaults_empty() -> None:
    """基类 homepage 默认为空，常驻活动不显示外链按钮。"""
    assert Activity.homepage == ""


def test_python_activities_have_expected_homepage() -> None:
    """有官方活动页的活动在卡片上展示真实 URL；常驻入口留空。"""
    settings = SimpleNamespace(timezone="Asia/Shanghai", secret_key="x")  # type: ignore[arg-type]
    by_code = {
        c.code: c for c in services.activity_cards(None, settings)  # type: ignore[arg-type]
    }
    assert by_code["dnf_column_subscribe"].homepage.startswith("https://dzhu.qq.com/")
    assert by_code["start_dnf_cloud_welfare"].homepage.startswith("https://my.start.qq.com/")
    assert by_code["djc_balance"].homepage.startswith("https://daoju.qq.com/")
    assert by_code["djc_daily_sign"].homepage.startswith("https://daoju.qq.com/")


def test_activity_cards_homepage_from_python_and_json() -> None:
    """卡片 homepage：Python 活动取类属性，JSON 活动回退配置顶层 url。"""
    settings = SimpleNamespace(timezone="Asia/Shanghai", secret_key="x")  # type: ignore[arg-type]
    cards = {c.code: c for c in services.activity_cards(None, settings)}  # type: ignore[arg-type]

    # JSON 活动：从配置顶层 url 回退为活动主页
    assert cards["dnf_column_subscribe"].homepage.startswith("https://dzhu.qq.com/")
    assert cards["dnf_bind_phone"].homepage == "https://dnf.qq.com/cp/a20230817info/"
    assert cards["dnf_recall_guide"].homepage.startswith("https://dnf.qq.com/")
    assert cards["djc_balance"].homepage.startswith("https://daoju.qq.com/")


def test_dashboard_renders_external_link() -> None:
    """看板卡片用带文字的 <a target=_blank> 外链，homepage 为空时不渲染。"""
    src = Path("src/app/ui/pages/dashboard_page.py").read_text(encoding="utf-8")
    assert "if card.homepage:" in src
    assert "target=card.homepage" in src
    assert "new_tab=True" in src
    assert '"活动原址 ↗"' in src
    assert 'ui.icon("open_in_new")' not in src


def test_activity_card_metadata_defaults() -> None:
    """没有一次性/手动条件的活动保持静默，不往卡片上塞噪音。"""
    assert Activity.one_time is False
    assert Activity.manual_notes == ""


def test_activity_card_metadata_values() -> None:
    """一次性奖励与无法自动化的条件必须有明确标注，JSON 活动也要透传。"""
    by_code = {cls.code: cls for cls in all_activities()}
    assert {code for code, cls in by_code.items() if cls.one_time} == {
        "dnf_column_subscribe",
        "dnf_recall_guide",
    }
    assert "固定搭档" in by_code["dnf_chronicle"].manual_notes
    assert "兑换默认不开启" in by_code["dnf_chronicle"].manual_notes
    assert "队伍 ID" in by_code["xinyue_escort"].manual_notes
    assert "start_token" in by_code["start_dnf_cloud_welfare"].manual_notes
    assert "手机绑定" in by_code["dnf_bind_phone"].manual_notes


def test_activity_cards_expose_metadata() -> None:
    settings = SimpleNamespace(timezone="Asia/Shanghai", secret_key="x")  # type: ignore[arg-type]
    cards = {c.code: c for c in services.activity_cards(None, settings)}  # type: ignore[arg-type]
    assert cards["dnf_column_subscribe"].one_time is True
    assert "兑换默认不开启" in cards["dnf_chronicle"].manual_notes
    assert "设置菜单" in cards["dnf_chronicle"].manual_notes
    assert cards["djc_daily_sign"].one_time is False
    assert "道聚城 QC" in cards["djc_daily_sign"].manual_notes


def test_dashboard_card_hides_engine_code_and_log() -> None:
    """卡片只留结论：不显示类型/code/截断日志，人工条件收进详情弹窗。"""
    src = Path("src/app/ui/pages/dashboard_page.py").read_text(encoding="utf-8")
    assert "card.engine.upper()" not in src
    assert "ui.label(card.code)" not in src
    assert "card.last_message[:150]" not in src
    assert "ah-activity-manual" not in src
    assert "card.description" in src
    assert "card.one_time" in src
    assert "card.manual_notes" in src
    assert "ah-activity-card" in src


def test_dashboard_card_details_open_on_click() -> None:
    """点卡片标题/详情按钮打开共用的详情弹窗，完整信息只在弹窗里渲染。"""
    src = Path("src/app/ui/pages/dashboard_page.py").read_text(encoding="utf-8")
    assert "def open_detail(card: services.ActivityCard)" in src
    assert 'with ui.dialog() as detail_dialog' in src
    assert 'holder["detail_body"]' in src
    assert 'holder["detail_dialog"]' in src
    assert 'ui.element("div").classes("ah-activity-open")' in src
    assert 'on_click=lambda _, c=card: open_detail(c)' in src
    assert "dialog.open()" in src
    for text in ("需手动完成的前置条件", "不可用原因", "有效期与上次结果", "ah-detail-message"):
        assert text in src


def test_form_editor_exposes_card_metadata() -> None:
    """工作台标注的元数据也能在活动设置表单里编辑并随 JSON 一起保存。"""
    src = Path("src/app/ui/form_editor.py").read_text(encoding="utf-8")
    assert '"one_time"' in src
    assert '"manual_notes"' in src
    assert "一次完成" in src
    assert "需手动条件" in src


def test_theme_has_activity_card_styles() -> None:
    theme = Path("src/app/ui/theme.py").read_text(encoding="utf-8")
    for cls in (
        ".ah-activity-card",
        ".ah-activity-open",
        ".ah-activity-meta",
        ".ah-activity-actions",
        ".ah-badge-onetime",
        ".ah-detail-card",
        ".ah-detail-message",
    ):
        assert cls in theme
    assert "grid-auto-rows: minmax(150px, auto)" in theme


def test_theme_has_home_link_style() -> None:
    theme = Path("src/app/ui/theme.py").read_text(encoding="utf-8")
    assert ".ah-home-link" in theme
