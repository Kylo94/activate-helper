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
    assert by_code["djc_daily_sign"].homepage.startswith("https://daoju.qq.com/")


def test_activity_cards_homepage_from_python_and_json() -> None:
    """卡片 homepage：Python 活动取类属性，JSON 活动回退配置顶层 url。"""
    settings = SimpleNamespace(timezone="Asia/Shanghai", secret_key="x")  # type: ignore[arg-type]
    cards = {c.code: c for c in services.activity_cards(None, settings)}  # type: ignore[arg-type]

    # JSON 活动：从配置顶层 url 回退为活动主页
    assert cards["dnf_column_subscribe"].homepage.startswith("https://dzhu.qq.com/")
    assert cards["dnf_bind_phone"].homepage == "https://dnf.qq.com/cp/a20230817info/"
    assert cards["dnf_recall_guide"].homepage.startswith("https://dnf.qq.com/")
    assert cards["djc_daily_sign"].homepage.startswith("https://daoju.qq.com/")


def test_dashboard_renders_external_link() -> None:
    """看板卡片用带文字的 <a target=_blank> 外链，homepage 为空时不渲染。"""
    src = Path("src/app/ui/pages/dashboard_page.py").read_text(encoding="utf-8")
    assert "if card.homepage:" in src
    assert "target=card.homepage" in src
    assert "new_tab=True" in src
    assert '"活动地址", target=card.homepage' in src
    assert 'ui.icon("open_in_new")' not in src
    # 链接文字只有「活动地址」四个字，不再把原地址展示出来
    assert "ui.link(\n                        card.homepage" not in src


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
    # 卡片不再打「一次完成」标签；改用登录态标签与需手动标记
    assert "一次完成" not in src
    assert "card.session_label" in src
    assert "card.requires_manual" in src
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
    for text in ("活动日期", "活动奖励", "活动地址"):
        assert text in src
    for removed in ("补充说明与前置条件", "有效期与上次结果", "上次运行", "ah-detail-message"):
        assert removed not in src
    assert "需手动完成的前置条件" not in src


def test_form_editor_exposes_card_metadata() -> None:
    """工作台标注的元数据也能在活动设置表单里编辑并随 JSON 一起保存。"""
    src = Path("src/app/ui/form_editor.py").read_text(encoding="utf-8")
    assert '"one_time"' in src
    assert '"manual_notes"' in src
    assert '"manual_required"' in src
    assert "一次完成" in src
    assert "需手动条件" in src


def test_theme_has_activity_card_styles() -> None:
    theme = Path("src/app/ui/theme.py").read_text(encoding="utf-8")
    for cls in (
        ".ah-activity-card",
        ".ah-activity-open",
        ".ah-activity-meta",
        ".ah-activity-actions",
        ".ah-activity-settings",
        ".ah-badge-session",
        ".ah-result-stats",
        ".ah-detail-card",
    ):
        assert cls in theme
    assert "grid-auto-rows: minmax(150px, auto)" in theme


def test_theme_has_home_link_style() -> None:
    theme = Path("src/app/ui/theme.py").read_text(encoding="utf-8")
    assert ".ah-home-link" in theme


def test_activity_cards_session_and_manual_badges() -> None:
    """每张卡片标明所需登录态；只有真正需用户动手的活动才标「需手动」。"""
    settings = SimpleNamespace(timezone="Asia/Shanghai", secret_key="x")  # type: ignore[arg-type]
    cards = {c.code: c for c in services.activity_cards(None, settings)}  # type: ignore[arg-type]
    for code, card in cards.items():
        assert card.session_label, code

    # 标签使用中文登录态简称，不暴露 skey / QC 等技术代号
    for code, card in cards.items():
        assert "skey" not in card.session_label.lower(), code
        assert "QC" not in card.session_label, code
    assert cards["xiaojiangyou"].session_label == "必须QQ主态"
    assert cards["xiaojiangyou"].session_critical is True
    assert cards["dnf_bind_phone"].session_label == "QQ主态/道聚城态"
    assert cards["dnf_bind_phone"].session_critical is False
    assert cards["dnf_bbs_signin"].session_label == "论坛登录态"
    assert cards["start_dnf_cloud_welfare"].session_label == "START登录态"
    assert cards["djc_daily_sign"].session_label == "道聚城态"
    assert cards["dnf_chronicle"].session_label == "助手态+道聚城态"
    assert cards["xinyue_battle_ground"].session_label == "心悦态+道聚城态"
    assert cards["xinyue_escort"].session_label == "心悦态+道聚城态"
    # 旧版卡片把所有 manual_notes 都当「需手动」；现在仅真正手动前提才标
    assert cards["dnf_bind_phone"].requires_manual is True
    for code in (
        "djc_daily_sign",
        "dnf_chronicle",
        "dnf_bbs_signin",
        "xiaojiangyou",
        "xinyue_battle_ground",
        "xinyue_escort",
        "start_dnf_cloud_welfare",
    ):
        assert cards[code].manual_notes, code
        assert cards[code].requires_manual is False, code


def test_settings_badge_removed_and_settings_button_recolored() -> None:
    """设置不再用卡片标签提示；运行=主色渐变实心，设置=中性描边，不再误用警告橙。"""
    src = Path("src/app/ui/pages/dashboard_page.py").read_text(encoding="utf-8")
    theme = Path("src/app/ui/theme.py").read_text(encoding="utf-8")
    assert "setting_badge_text" not in src
    assert "ah-badge-settings" not in src
    assert "ah-badge-settings" not in theme
    assert not hasattr(services, "setting_badge_text")
    settings_start = theme.index(".ah-activity-settings {")
    settings_end = theme.index(".ah-activity-settings:hover")
    settings_block = theme[settings_start:settings_end]
    assert "--ah-warning" not in settings_block
    assert "--ah-surface" in settings_block
    run_block = theme[theme.index(".ah-activity-run {"): theme.index(".ah-activity-run:hover")]
    assert "linear-gradient" in run_block

def test_activity_cards_have_concise_summary_and_date_range() -> None:
    """详情弹窗只给：日期范围、领什么、活动地址。"""
    settings = SimpleNamespace(timezone="Asia/Shanghai", secret_key="x")  # type: ignore[arg-type]
    cards = {c.code: c for c in services.activity_cards(None, settings)}  # type: ignore[arg-type]
    bind = cards["dnf_bind_phone"]
    assert bind.date_range == "2025-07-01 ~ 2029-03-31"
    assert "AI 生成" not in bind.description
    assert "需" not in bind.description
    assert cards["dnf_chronicle"].date_range == "长期有效"
    assert "AI 生成" not in cards["dnf_chronicle"].description
    assert "助手三件套" not in cards["dnf_chronicle"].description


def test_settings_dialog_supports_batch_accounts() -> None:
    """设置弹窗的账号下拉含「全部」选项，选全部时同一份设置写入所有账号。"""
    src = Path("src/app/ui/activity_settings_dialog.py").read_text(encoding="utf-8")
    assert '"__all__": "全部"' in src
    assert "apply_all" in src
    assert "target_ids" in src
    assert "batch_select" in src
    assert "multiple=True" not in src.split("batch_select")[1][:400]


def test_activity_scripts_page_scrolls_left_and_right_separately() -> None:
    """活动脚本页：左右各自滚动，不再由整页滚动包住左侧滚动。"""
    page = Path("src/app/ui/pages/activities_page.py").read_text(encoding="utf-8")
    css = Path("src/app/ui/theme.py").read_text(encoding="utf-8")
    assert "ah-scripts-page" in page
    assert "ah-scripts-body" in page
    assert "ah-scripts-main" in page
    assert "ah-scripts-page" in css
    assert ".ah-scripts-main" in css
    # 右栏详情卡片不参与 flex 收缩，内容不会被压扁成上下两截
    assert ".ah-scripts-main > *" in css
    # 流程节点逐个可折叠
    assert "ui.expansion(" in page
    assert "title_el.set_text" in page
    # 列表副标题只显示一次文件名，不再「code · filename」重复
    assert 'ui.label(f"{item.code} · {suffix}")' not in page
    assert "ui.label(suffix)" in page


def test_header_shows_beijing_clock_and_night_toggle() -> None:
    src = Path("src/app/ui/app.py").read_text(encoding="utf-8")
    assert "def beijing_time_text() -> str:" in src
    assert 'strftime("%H:%M:%S")' in src
    assert "北京时间 %H:%M:%S" not in src
    assert "ui.switch(" in src
    assert "账号健康" not in src
    assert 'f"🌏 {settings.timezone}"' not in src


def test_accounts_page_removes_login_settings_and_duplicate_copy() -> None:
    src = Path("src/app/ui/pages/accounts_page.py").read_text(encoding="utf-8")
    assert "open_login_dialog" not in src
    assert "登录设置" not in src
    assert "登录优先级：先扫" not in src
    theme = Path("src/app/ui/theme.py").read_text(encoding="utf-8")
    block = theme[theme.index(".ah-account-panel {"):]
    assert "margin-top: -1rem" in block
    assert "padding-top: 18px" in block

