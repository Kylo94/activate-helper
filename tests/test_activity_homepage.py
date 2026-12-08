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
    """有官方活动页的 Python 活动填写真实 URL；常驻入口留空。"""
    by_code = {cls.code: cls.homepage for cls in all_activities()}
    assert by_code["dnf_cover_challenge"] == "https://dnf.qq.com/cp/a20261126covers/index.html"
    assert by_code["dnf_wegame_carnival"] == "https://dnf.qq.com/cp/a20261102wegame/index.html"
    assert by_code["kazan_milestone"] == "https://kazan.qq.com/act/a20251210milestone/"
    assert by_code["dnf_miracle_gift"].startswith("https://act.gbot.qq.com/")
    assert by_code["dnf_column_subscribe"].startswith("https://dzhu.qq.com/")
    assert by_code["wechat_circle_signin"] == "https://dnf.qq.com/act/a20250116index/"
    assert by_code["djc_balance"] == ""
    assert by_code["djc_daily_sign"] == ""


def test_activity_cards_homepage_from_python_and_json() -> None:
    """卡片 homepage：Python 活动取类属性，JSON 活动回退配置顶层 url。"""
    settings = SimpleNamespace(timezone="Asia/Shanghai", secret_key="x")  # type: ignore[arg-type]
    cards = {c.code: c for c in services.activity_cards(None, settings)}  # type: ignore[arg-type]

    # Python 活动：类属性 homepage
    assert cards["dnf_cover_challenge"].homepage == (
        "https://dnf.qq.com/cp/a20261126covers/index.html"
    )
    # JSON 活动：类 homepage 为空，回退 config['url']
    assert cards["dnf_bind_phone"].homepage == "https://dnf.qq.com/cp/a20230817info/"
    assert cards["dnf_lucky_coin"].homepage.startswith("https://dzhu.qq.com/")
    # 常驻活动：无 homepage 也无 config url
    assert cards["djc_balance"].homepage == ""


def test_dashboard_renders_external_link() -> None:
    """看板卡片用真实 <a target=_blank> 外链，homepage 为空时不渲染。"""
    src = Path("src/app/ui/pages/dashboard_page.py").read_text(encoding="utf-8")
    assert "if card.homepage:" in src
    assert "target=card.homepage" in src
    assert "new_tab=True" in src
    assert 'ui.icon("open_in_new")' in src


def test_theme_has_home_link_style() -> None:
    theme = Path("src/app/ui/theme.py").read_text(encoding="utf-8")
    assert ".ah-home-link" in theme
